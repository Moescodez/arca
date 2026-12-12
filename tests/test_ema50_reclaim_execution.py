"""Bounded adapter checks using synthetic bars and the reviewed calendar only."""
import importlib.util
import json
import gzip
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "reports/futures/ema50_failed_breakout_reclaim/v1/study.py"
if not PATH.exists():
    # reports/ is gitignored, so clean checkouts (CI) do not have the frozen study.
    pytest.skip("frozen ema50 study not present (reports/ is gitignored)", allow_module_level=True)
spec = importlib.util.spec_from_file_location("ema50_study", PATH)
study = importlib.util.module_from_spec(spec)
spec.loader.exec_module(study)
CAL = json.loads((PATH.parent / "acquisition/calendar.json").read_text())


@pytest.mark.parametrize("day,utc", [("2024-11-01", "13:30"), ("2024-11-04", "14:30"),
                                    ("2025-03-07", "14:30"), ("2025-03-10", "13:30")])
def test_dst_and_full_rth(day, utc):
    grid = study.expected_grid(day, CAL)
    assert len(grid) == 390
    assert grid[0].strftime("%H:%M") == utc
    assert grid[-1] - grid[0] == pd.Timedelta(minutes=389)


@pytest.mark.parametrize("day", ["2024-11-28", "2024-11-29", "2024-12-24", "2024-12-25",
                                 "2025-01-01", "2025-01-09", "2025-01-20", "2025-02-17", "2025-03-08"])
def test_irregular_days_never_admitted_as_full_sessions(day):
    assert len(study.expected_grid(day, CAL)) == 0


def test_empty_market_keeps_multiplicity_slot(monkeypatch, tmp_path):
    monkeypatch.setattr(study, "RESULTS", tmp_path)
    monkeypatch.setattr(study.nq, "detect_level_events", lambda *args: ([], []))
    frame = pd.DataFrame({"roll_event": [False], "session_end_date": ["2024-12-04"]})
    result = study.execute_market("ES", frame, ["2024-12-04"])
    assert result["complete_pairs"] == 0
    assert result["bootstrap_sign_p"] == 1
    assert result["difference"] is None
    assert result["cluster_bootstrap_ci95"] == [None, None]
    assert not result["minimum_sample_met"]


@pytest.mark.parametrize("case", ["conflicting_timestamp", "off_tick", "wrong_contract"])
def test_acquisition_quarantine_preserves_validation(monkeypatch, tmp_path, case):
    acquisition_path = PATH.parent / "acquisition/acquire.py"
    module_spec = importlib.util.spec_from_file_location("ema50_acquire", acquisition_path)
    acquire = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(acquire)
    for name, value in [("ROOT", tmp_path), ("RAW_ROOT", tmp_path / "raw"),
                        ("NORMALIZED_ROOT", tmp_path / "normalized")]:
        monkeypatch.setattr(acquire.a, name, value)
    monkeypatch.setattr(acquire, "OUT", tmp_path)
    rows = []
    for day in ["2024-11-04", "2024-11-05", "2024-11-06"]:
        rows.append({"ticker": "ESZ4", "window_start": pd.Timestamp(day+'T15:00:00Z').value,
                     "session_end_date": day, "open": 100., "high": 101., "low": 99.,
                     "close": 100., "volume": 10})
    if case == "conflicting_timestamp":
        rows[1]["window_start"] = rows[0]["window_start"]
        rows[1]["close"] = 100.25
    elif case == "off_tick":
        rows[0]["close"] = 100.13
    else:
        rows[0]["ticker"] = "NQZ4"
    page = tmp_path / "raw/ESZ4/page_0001.json.gz"
    page.parent.mkdir(parents=True)
    with gzip.open(page, "wt") as handle:
        json.dump({"results": rows}, handle)
    original = page.read_bytes()
    from datetime import date
    window = acquire.a.ContractWindow("ESZ4", "ES", date(2024,12,20), date(2024,11,1), date(2024,12,20))
    if case != "conflicting_timestamp":
        with pytest.raises(AssertionError):
            acquire.normalize_with_session_quarantine(window)
        assert not (tmp_path / "normalized/ESZ4_1min.csv.gz").exists()
    else:
        receipt = acquire.normalize_with_session_quarantine(window)
        assert receipt["quarantined_sessions"] == ["2024-11-04", "2024-11-05"]
        result = pd.read_csv(tmp_path / receipt["path"])
        assert result.session_end_date.tolist() == ["2024-11-06"]
    assert page.read_bytes() == original
