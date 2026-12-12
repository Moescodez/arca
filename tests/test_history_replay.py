"""Historical replay for the Trading Desk (src/arca_intelligence/history.py) and the capability guard
(src/data_acquisition/capabilities.py). Synthetic files only: no admitted market data is read."""
import csv
import gzip
import hashlib
import io
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from src.arca_intelligence import history
from src.data_acquisition import capabilities as caps

ET = ZoneInfo("America/New_York")


def gz_csv(path, rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(buf.getvalue().encode(), mtime=0))
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def fake(tmp_path, monkeypatch):
    start = int(datetime(2025, 3, 3, 18, 0, tzinfo=ET).timestamp() * 1000)
    rows = [{"session": "2025-03-04", "ts_ms": start + i * 60_000, "open": 2900 + i, "high": 2901 + i, "low": 2899 + i,
             "close": 2900.5 + i, "quote_count_n": 3} for i in range(10) if i != 4]                 # minute 4 missing
    derived = tmp_path / "fx/derived/XAUUSD_1m.csv.gz"
    digest = gz_csv(derived, rows)
    (tmp_path / "fx/ADMISSION.json").write_text(json.dumps({"id": "DATA-TEST-v1", "derived": {"derived/XAUUSD_1m.csv.gz": {"sha256": digest}}}))
    (tmp_path / "fx/VALIDATION.json").write_text(json.dumps({"sessions": {"2025-03-04": {
        "bars": 9, "possible": 10, "longest_gap_min": 2, "first_et": "2025-03-03 18:00", "last_et": "18:09"}}}))
    knows = lambda d: datetime(2025, 3, d, 9, 0, tzinfo=ET).isoformat()
    ctx = {"cot": [{"as_of": "2025-02-25", "available_conservative_et": knows(3), "open_interest_all": "500000",
                    "noncomm_positions_long_all": "300000", "noncomm_positions_short_all": "50000"},
                   {"as_of": "2025-03-04", "available_conservative_et": knows(10), "open_interest_all": "1",
                    "noncomm_positions_long_all": "1", "noncomm_positions_short_all": "1"}],
           "ust10": [{"date": "2025-03-03", "available_conservative_et": knows(4), "BC_10YEAR": "4.2"}],
           "real10": [{"date": "2025-03-03", "available_conservative_et": knows(4), "TC_10YEAR": "1.9"}]}
    paths = {}
    for k, v in ctx.items():
        paths[k] = tmp_path / f"ctx/{k}.csv.gz"
        gz_csv(paths[k], v)
    spec = {**history.DATASETS["XAUUSD-MASSIVE-FX"], "derived": derived, "validation": tmp_path / "fx/VALIDATION.json"}
    monkeypatch.setitem(history.DATASETS, "XAUUSD-MASSIVE-FX", spec)
    monkeypatch.setattr(history, "CONTEXT", paths)
    monkeypatch.setattr(history, "_admission", lambda name: {"raw_receipts_digest": "d" * 64})
    for f in (history._fx_rows, history._sessions_table, history._context_rows):
        f.cache_clear()
    yield start
    for f in (history._fx_rows, history._sessions_table, history._context_rows):
        f.cache_clear()


def test_frames_are_causal_and_flag_gaps(fake):
    start = fake
    f0 = history.frame("XAUUSD-MASSIVE-FX", "2025-03-04")
    assert f0["bars"] == [] and f0["progress"] == {"minute": 0, "total": 9}
    mid = history.frame("XAUUSD-MASSIVE-FX", "2025-03-04", start + 6 * 60_000 + 30_000)   # minute 6 still open
    assert [b["open"] for b in mid["bars"]] == [2900, 2901, 2902, 2903, 2905]
    assert mid["gaps"] == [{"after_wall": mid["bars"][3]["time"], "missing_minutes": 1}]
    assert all(b["volume"] == 0 for b in mid["bars"]) and not mid["volume"]["available"] and not mid["spread"]["available"]
    assert mid["banner"].startswith("EXPLORATORY HISTORY")


def test_context_is_only_what_was_public_at_the_clock(fake):
    start = fake
    early = history.frame("XAUUSD-MASSIVE-FX", "2025-03-04", start + 5 * 60_000)            # 18:05 ET on 3 March
    got = {c["source"]: c for c in early["context"]}
    assert got["CFTC COT, COMEX gold (legacy)"]["values"] == {"open_interest": 500000, "non_commercial_net": 250000}
    assert not any("Treasury" in s for s in got)                                       # the 3 March curve is public on the 4th
    later = history.context_at(int(datetime(2025, 3, 4, 9, 1, tzinfo=ET).timestamp() * 1000))
    assert {c["source"] for c in later} == {"CFTC COT, COMEX gold (legacy)", "US Treasury 10-year nominal par yield",
                                            "US Treasury 10-year real par yield"}
    assert next(c for c in later if "COT" in c["source"])["as_of"] == "2025-02-25"          # the 4 March report is not out


def test_protected_quarantined_and_unknown_requests_are_refused(fake, tmp_path, monkeypatch):
    with pytest.raises(history.HistoryRefused, match="protected"):
        history.frame("XAUUSD-MASSIVE-FX", "2026-08-03")
    with pytest.raises(history.HistoryRefused, match="unknown dataset"):
        history.frame("NOPE", "2025-03-04")
    spec = {**history.DATASETS["XAUUSD-MASSIVE-FX"], "derived": tmp_path / "_quarantine/x.csv.gz"}
    monkeypatch.setitem(history.DATASETS, "XAUUSD-MASSIVE-FX", spec)
    from src.data_acquisition import core
    with pytest.raises(core.Refused, match="quarantine"):
        history.frame("XAUUSD-MASSIVE-FX", "2025-03-04")
    assert not (tmp_path / "_quarantine").exists()


def test_a_derived_table_that_changed_after_admission_is_refused(fake, tmp_path):
    spec = history.DATASETS["XAUUSD-MASSIVE-FX"]
    spec["derived"].write_bytes(spec["derived"].read_bytes() + b"x")
    history._fx_rows.cache_clear()
    with pytest.raises(history.HistoryRefused, match="does not match its admission"):
        history.frame("XAUUSD-MASSIVE-FX", "2025-03-04")


def test_execution_models_cannot_assume_fields_a_source_lacks():
    spot, fut = caps.SPOT_INDICATIVE, caps.FUTURES_TRADE_BARS
    caps.require(spot, "bar_replay")
    for use in ("exchange_volume_filter", "futures_fill_simulation", "spread_cost", "bid_ask_fill_simulation", "queue_position_fill"):
        with pytest.raises(caps.Unsupported):
            caps.require(spot, use)
    caps.require(fut, "futures_fill_simulation")
    caps.require(fut, "exchange_volume_filter")
    for use in ("spread_cost", "bid_ask_fill_simulation", "queue_position_fill"):
        with pytest.raises(caps.Unsupported, match="quotes"):
            caps.require(fut, use)
    assert caps.supported_uses(spot) == {"bar_replay": True, "exchange_volume_filter": False, "futures_fill_simulation": False,
                                         "spread_cost": False, "bid_ask_fill_simulation": False, "queue_position_fill": False}
