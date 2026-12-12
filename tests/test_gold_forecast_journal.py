"""Journal tests on synthetic data and a temporary journal file."""

from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from src.backtest.gold import f1_eval, f1_features as ff, forecast_journal as fj, session_engine as se
from tests.test_gold_f1 import DAYS, market


def setup(tmp_path):
    m = market()
    rows, _ = ff.dataset(m, DAYS, set(DAYS), set())
    coef = f1_eval.fit(rows[:-1] * 30)  # enough rows for the fit; synthetic only
    frozen = {"spec_sha256": "s", "coefficients_sha256": "c"}
    return m, rows[-1], coef, frozen, tmp_path / "j.jsonl"


def at_time(s, hhmm):
    return datetime.fromtimestamp(se.at(s, hhmm, "America/New_York") / 1e9, tz=timezone.utc)


def test_forecast_then_outcome_and_chain(tmp_path):
    m, row, coef, frozen, path = setup(tmp_path)
    s = row["session"]
    f = fj.make_forecast(m, s, row, coef, frozen, "DIRECTION_SKILL_NOT_DEMONSTRATED", 0.3, 0.004, "snap", now=at_time(s, "08:25"))
    assert f["action"] == "WAIT" and f["mode"] == "PROSPECTIVE" and "not validated" in f["strategist_note"].lower()
    fr = fj.append_forecast(f, path)
    with pytest.raises(RuntimeError, match="horizon not over"):
        fj.append_outcome(m, fr, path, now=at_time(s, "12:00"))
    o = fj.append_outcome(m, fr, path, now=at_time(s, "14:00"))
    assert o["status"] == "SCORED" and len(fj.read(path)) == 2
    with pytest.raises(RuntimeError, match="duplicate"):
        fj.append_forecast(f, path)


def test_refuses_late_forecasts_and_tampering(tmp_path):
    m, row, coef, frozen, path = setup(tmp_path)
    s = row["session"]
    with pytest.raises(RuntimeError, match="too late"):
        fj.make_forecast(m, s, row, coef, frozen, "x", 0.3, 0.004, "snap", now=at_time(s, "13:31"))
    fj.append_forecast(fj.make_forecast(m, s, row, coef, frozen, "x", 0.3, 0.004, "snap", now=at_time(s, "08:21")), path)
    text = path.read_text().replace('"WAIT"', '"LONG"')
    path.write_text(text)
    with pytest.raises(RuntimeError, match="chain is broken"):
        fj.read(path)


def test_scorecard_states_no_claim_on_small_samples(tmp_path):
    assert "no claim" in fj.scorecard([])["statement"]
