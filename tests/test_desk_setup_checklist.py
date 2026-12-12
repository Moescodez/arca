from datetime import datetime, timedelta, timezone

import pytest

from src.desk import setup_checklist as S

NOW = datetime(2026, 11, 24, 16, 0, tzinfo=timezone.utc)   # 11:00 ET, Tuesday


def obs(minutes_ago=2, **values):
    t = (NOW - timedelta(minutes=minutes_ago)).isoformat()
    return {k: {"value": v, "observed_at": t, "source": "MANUAL_OBSERVATION"} for k, v in values.items()}


BULL = dict(qqq_last=510.0, qqq_prior_high=505.0, qqq_prior_low=495.0, qqq_vwap=507.0, qqq_or_high=508.0,
            qqq_or_low=503.0, qqq_rvol=1.8, trend="uptrend", event_within_block="no")


def test_exposure_mapping():
    assert S.exposure("TQQQ", "long_call") == "bullish" and S.exposure("SQQQ", "long_put") == "bullish"
    assert S.exposure("TQQQ", "long_put") == "bearish" and S.exposure("SQQQ", "long_call") == "bearish"
    assert S.exposure("QQQ", "long_call") is None


def test_complete_and_aligned_without_any_go_verdict():
    out = S.evaluate(underlying="TQQQ", structure="long_call", observations=obs(**BULL), now=NOW)
    assert out["verdict"] == "CHECKLIST_COMPLETE" and out["summary"]["aligned"] == 4 and out["summary"]["against"] == 0
    assert "not probabilities" in out["label"] and out["verdict"] not in ("GO", "BUY", "TRADE")
    assert next(i for i in out["items"] if i["id"] == "RVOL")["reading"] == "elevated"


def test_against_plan_is_counted_not_blocked():
    out = S.evaluate(underlying="SQQQ", structure="long_call", observations=obs(**BULL), now=NOW)   # bearish exposure
    assert out["verdict"] == "CHECKLIST_COMPLETE" and out["summary"]["against"] == 4


def test_missing_and_stale_observations_make_it_incomplete():
    partial = {k: v for k, v in BULL.items() if k != "qqq_vwap"}
    assert S.evaluate(underlying="TQQQ", structure="long_call", observations=obs(**partial), now=NOW)["verdict"] == "INCOMPLETE"
    stale = S.evaluate(underlying="TQQQ", structure="long_call", observations=obs(minutes_ago=30, **BULL), now=NOW)
    assert stale["verdict"] == "INCOMPLETE" and {i["status"] for i in stale["items"]} == {"STALE"}


@pytest.mark.parametrize("bad", [{"qqq_last": {"value": 510, "observed_at": NOW.isoformat(), "source": "tradingview_mcp"}},
                                 {"qqq_last": {"value": -1, "observed_at": NOW.isoformat(), "source": "MANUAL_OBSERVATION"}},
                                 {"trend": {"value": "sideways", "observed_at": NOW.isoformat(), "source": "MANUAL_OBSERVATION"}},
                                 {"qqq_last": {"value": 510, "observed_at": "2026-11-24T11:00:00", "source": "MANUAL_OBSERVATION"}}])
def test_invalid_observations_never_count(bad):
    out = S.evaluate(underlying="TQQQ", structure="long_call", observations=bad, now=NOW)
    assert next(iter(out["observations"].values()))["status"] == "INVALID" and out["verdict"] == "INCOMPLETE"


def test_hard_blocks():
    early = datetime(2026, 11, 24, 14, 40, tzinfo=timezone.utc)     # 09:40 ET
    out = S.evaluate(underlying="TQQQ", structure="long_call", observations=obs(**BULL), now=early)
    assert out["verdict"] == "BLOCKED" and "desk window" in out["blocks"][0]
    assert next(i for i in out["items"] if i["id"] == "OPENING_RANGE")["status"] == "NOT_YET_FORMED"
    saturday = datetime(2026, 11, 28, 16, 0, tzinfo=timezone.utc)
    assert S.evaluate(underlying="TQQQ", structure="long_call", observations={}, now=saturday)["verdict"] == "BLOCKED"
    event = S.evaluate(underlying="TQQQ", structure="long_call", observations=obs(**{**BULL, "event_within_block": "yes"}), now=NOW)
    assert event["verdict"] == "BLOCKED" and "event" in event["blocks"][0]
    risk = S.evaluate(underlying="TQQQ", structure="long_call", observations=obs(**BULL), now=NOW,
                      risk_result={"verdict": "REJECTED_OVER_BUDGET", "reason": "over $5"})
    assert risk["verdict"] == "BLOCKED"
    quote = S.evaluate(underlying="TQQQ", structure="long_call", observations=obs(**BULL), now=NOW,
                       quote_result={"status": "REJECTED", "reasons": ["crossed quote"]})
    assert quote["verdict"] == "BLOCKED" and "crossed" in quote["blocks"][0]
    assert S.evaluate(underlying="TQQQ", structure="short_put", observations=obs(**BULL), now=NOW)["verdict"] == "BLOCKED"
    daily = S.evaluate(underlying="TQQQ", structure="long_call", observations=obs(**BULL), now=NOW,
                       daily_result={"verdict": "STOP_FOR_THE_DAY", "notes": ["realised loss $50.00 reached the $50.00 daily cap"]})
    assert daily["verdict"] == "BLOCKED" and "daily cap" in daily["blocks"][0]
