"""Validation step 6: causal direction-only baselines."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
from src.research import direction_baseline as DB  # noqa: E402

T = {"d": 1, "sig": "20200103", "en": "20200106", "entry": 100.0, "stop": 98.0, "n": 2, "R": 0.5}


def test_causal_drift_uses_only_earlier_years():
    years = [{"y": "2018", "o": 100, "c": 110, "b": 250}, {"y": "2019", "o": 110, "c": 121, "b": 250}, {"y": "2020", "o": 121, "c": 60, "b": 250}]
    a = DB.causal_drift_r(T, DB.yearly_log_drift(years))
    years[2]["c"] = 500                                    # the trade's own year and later must not matter
    assert DB.causal_drift_r(T, DB.yearly_log_drift(years)) == a
    assert DB.causal_drift_r({**T, "en": "20180105"}, DB.yearly_log_drift(years)) is None   # no earlier year -> missing, not guessed
    assert DB.causal_drift_r(T, DB.yearly_log_drift(years), last_years=1) == pytest.approx(100 * ((1.1 ** (1 / 250)) ** 2 - 1) / 2)


def test_path_direction_arithmetic_and_no_drop():
    dates = ["20200102", "20200103", "20200106", "20200107", "20200108"]
    closes = [99.0, 100.0, 101.0, 103.0, 90.0]
    assert DB.path_direction_r(T, dates, closes) == pytest.approx((103 - 100) / 2)
    assert DB.path_direction_r({**T, "d": -1}, dates, closes, hold=3) == pytest.approx(-(90 - 100) / 2)
    vals = [DB.path_direction_r(T, dates, closes), DB.path_direction_r({**T, "sig": "20200104"}, dates, closes)]
    s = DB.summarise([T, T], vals)
    assert s["n"] == 1 and s["missing"] == 1                     # a missing close is counted, never silently dropped


def test_original_lookahead_figure_reproduces_exactly():
    rep = ROOT / "reports/research/direction_baseline_v1/direction_baseline.json"
    if not rep.exists():
        pytest.skip("report not generated on this machine")
    for k, r in json.loads(rep.read_text())["rows"].items():
        assert r["reproduced_lookahead"]["mean_r"] == pytest.approx(r["original_direction_only_lookahead"]["mean_r"], abs=1e-12), k


def test_closes_inside_a_protected_window_are_refused(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts/research"))
    import direction_baseline_report as rep
    from src.data_acquisition.protected import ProtectedWindow
    p = tmp_path / "nq.csv"
    p.write_text("time,close\n2022-10-27,100\n2022-10-28,101\n2022-11-01,102\n")
    with pytest.raises(ProtectedWindow):
        rep.load_closes(p, "NQ", ("20130102", "20221028"))
