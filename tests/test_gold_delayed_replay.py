"""Delayed-replay tests on synthetic data."""

import pandas as pd
import pytest

from src.backtest.gold import delayed_replay as dr, f1_eval, f1_features as ff, session_engine as se
from tests.test_gold_f1 import DAYS, market


def frame_and_table():
    m = market()
    rows = []
    for s in m.order:
        d = m.data[s]
        rows.append(pd.DataFrame({"ts_ns": d["ts_ns"], "session": s, "contract": d["contract"], "open": d["open"], "high": d["high"],
                                  "low": d["low"], "close": d["close"], "volume": d["volume"]}))
    f = pd.concat(rows, ignore_index=True)
    dev, _ = ff.dataset(m, DAYS, set(DAYS), set())
    return f, pd.DataFrame({"session": DAYS}), f1_eval.fit(dev * 30)


def test_forecast_inputs_stop_at_cutoff_and_outcome_follows():
    f, t, coef = frame_and_table()
    s = DAYS[-1]
    rec, why = dr.forecast_record(f, t, s, coef, {"spec_sha256": "s", "coefficients_sha256": "c"}, {"mag_resid_sd": 0.3, "dev_atr_ratio_median": 0.004}, "NOT")
    assert why is None and rec["label"] == dr.LABEL and rec["action"] == "WAIT"
    assert pd.Timestamp(rec["inputs"]["max_input_minute"]) < pd.Timestamp(rec["simulated_decision_time"])
    assert rec["generated_after_horizon_end"] is True  # synthetic dates are in the past: the record says so
    out = dr.outcome_record(f, t, rec)
    assert out["status"] == "SCORED" and out["forecast_event_id"] == rec["event_id"]


def test_forecast_identical_whatever_the_horizon_holds():
    f, t, coef = frame_and_table()
    s = DAYS[-1]
    T = se.at(s, "08:20", "America/New_York")
    g = f.copy()
    sel = (g.session == s) & (g.ts_ns >= T)
    g.loc[sel, ["open", "high", "low", "close"]] *= 1.1
    a, _ = dr.forecast_record(f, t, s, coef, {"spec_sha256": "s", "coefficients_sha256": "c"}, {"mag_resid_sd": 0.3, "dev_atr_ratio_median": 0.004}, "NOT")
    b, _ = dr.forecast_record(g, t, s, coef, {"spec_sha256": "s", "coefficients_sha256": "c"}, {"mag_resid_sd": 0.3, "dev_atr_ratio_median": 0.004}, "NOT")
    assert a["inputs"]["truncated_frame_sha256"] == b["inputs"]["truncated_frame_sha256"] and a["magnitude"] == b["magnitude"]


def test_outcome_refuses_changed_pre_cutoff_data():
    f, t, coef = frame_and_table()
    s = DAYS[-1]
    rec, _ = dr.forecast_record(f, t, s, coef, {"spec_sha256": "s", "coefficients_sha256": "c"}, {"mag_resid_sd": 0.3, "dev_atr_ratio_median": 0.004}, "NOT")
    g = f.copy()
    g.loc[(g.session == s) & (g.ts_ns < se.at(s, "08:00", "America/New_York")), "close"] += 0.1
    with pytest.raises(RuntimeError, match="pre-cutoff data differs"):
        dr.outcome_record(g, t, rec)


def test_scorecard_is_descriptive_before_the_test_point():
    assert dr.scorecard([], 100)["statement"].startswith("No forward")
