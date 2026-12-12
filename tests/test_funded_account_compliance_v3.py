"""Compliance v3 (AUD-01, AUD-04): fail-closed evidence checks, identical to v2 on valid evidence. Synthetic only."""
import hashlib
import random
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from src.backtest.funded_account_compliance import EquityRange, replay_account_risk
from src.backtest.funded_account_compliance_v3 import (
    INVALID_EVIDENCE, MODEL_VERSION, NO_EXPOSURE, NOT_ESTABLISHED, ComplianceTrackerV3, InvalidEvidence,
    replay_account_risk_v3)

NAN, INF = float("nan"), float("inf")
V2_SHA = "9755e6d0d3ff"          # v2 must stay byte-identical: saved cards are re-verified against it


def row(time="2026-01-01T10:00:00+00:00", session="s1", lo=-10.0, hi=10.0, **extra):
    return {"time": time, "session": session, "minimum": lo, "maximum": hi, **extra}


def test_v2_module_is_unchanged():
    source = Path(__file__).resolve().parents[1] / "src/backtest/funded_account_compliance.py"
    assert hashlib.sha256(source.read_bytes()).hexdigest().startswith(V2_SHA)


@pytest.mark.parametrize("bad", [
    row(lo=NAN, hi=NAN), row(hi=NAN), row(lo=-INF), row(lo="-5"), row(lo=True),
    row(exit_minute=True, close_equity=NAN), row(session=""), row(time="2026-01-01T10:00:00"), row(time="not-a-time"),
])
def test_invalid_evidence_never_certifies_survival(bad):
    result = replay_account_risk_v3([bad])
    assert result["status"] == INVALID_EVIDENCE and result["model_version"] == MODEL_VERSION


def test_nan_realised_equity_no_longer_hides_a_daily_breach():
    # v2 (AUD-01): a NaN close sets the session start to NaN, so a $1,500 session loss returned SURVIVED.
    tracker = ComplianceTrackerV3()
    with pytest.raises(InvalidEvidence):
        tracker.close_trade(NAN)
    path = [row(time="2026-01-01T10:00:00+00:00", exit_minute=True, close_equity=NAN),
            row(time="2026-01-02T10:00:00+00:00", session="s2", lo=-1500.0, hi=-1000.0)]
    assert replay_account_risk_v3(path)["status"] == INVALID_EVIDENCE


def test_backwards_time_is_invalid_but_offsets_compare_as_instants():
    backwards = [row(time="2026-01-01T10:01:00+00:00"), row(time="2026-01-01T10:00:00+00:00")]
    assert replay_account_risk_v3(backwards)["status"] == INVALID_EVIDENCE
    same_instant_later_label = [row(time="2026-03-08T01:59:00-05:00"), row(time="2026-03-08T03:00:00-04:00")]
    assert replay_account_risk_v3(same_instant_later_label)["status"] == "SURVIVED"


def test_coverage_statuses():
    assert replay_account_risk_v3(None)["status"] == NOT_ESTABLISHED
    assert replay_account_risk_v3([])["status"] == NOT_ESTABLISHED                    # v2 (AUD-04) said SURVIVED
    assert replay_account_risk_v3([], trade_count=3)["status"] == NOT_ESTABLISHED
    assert replay_account_risk_v3([], trade_count=0)["status"] == NO_EXPOSURE


@pytest.mark.parametrize("kwargs", [{"max_daily_loss": NAN}, {"max_daily_loss": 0}, {"max_trailing_drawdown": -1},
                                    {"max_trailing_drawdown": INF}])
def test_thresholds_must_be_positive_and_finite(kwargs):
    with pytest.raises(InvalidEvidence):
        ComplianceTrackerV3(**kwargs)


def synthetic_path(rng):
    rows, equity = [], 0.0
    t = datetime(2025, 3, 3, 9, 30, tzinfo=ZoneInfo("America/New_York"))
    for day in range(rng.randint(1, 8)):
        session = (t + timedelta(days=day)).date().isoformat()
        clock = t + timedelta(days=day)
        for _ in range(rng.randint(0, 3)):
            minutes, drift = rng.randint(1, 6), rng.uniform(-700, 700)
            for i in range(minutes):
                lo = equity + rng.uniform(-1300, 100)
                hi = max(lo, equity + rng.uniform(-100, 1300))
                r = {"time": clock.isoformat(), "session": session, "minimum": lo, "maximum": hi}
                if rng.random() < 0.3:
                    r["possible_minimum"], r["possible_maximum"] = lo - rng.uniform(0, 80), hi + rng.uniform(0, 80)
                if i == minutes - 1:
                    equity += drift
                    r["exit_minute"], r["close_equity"] = True, equity
                rows.append(r)
                clock += timedelta(minutes=1)
    sessions = [{"net_pnl": rng.uniform(-900, 900)} for _ in range(rng.randint(0, 4))]
    return rows, sessions


def test_v3_equals_v2_on_valid_evidence():
    rng, outcomes = random.Random(20261109), Counter()
    for _ in range(3000):
        rows, sessions = synthetic_path(rng)
        if not rows:
            continue                                   # empty paths are the AUD-04 case, tested above
        metrics = {"intrabar_max_drawdown_upper_bound": 1.0, "topstep_mll_status": "x"}
        v2, v3 = replay_account_risk(rows, sessions, metrics), replay_account_risk_v3(rows, sessions, metrics)
        assert {k: v for k, v in v2.items() if k != "model_version"} == {k: v for k, v in v3.items() if k != "model_version"}
        outcomes[v3["status"]] += 1
    assert {"SURVIVED", "BREACHED", "UNKNOWN"} <= set(outcomes)
