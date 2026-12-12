"""GOLD-MGC-HIST-PARTITION-PLAN-v1 guards and Databento request construction. No network."""

import importlib.util
import sys
from pathlib import Path

import pytest

from src.backtest.gold import hist_specs as hs

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("databento_mgc", ROOT / "scripts/gold/databento_mgc.py")
db = importlib.util.module_from_spec(spec)
sys.modules["databento_mgc"] = db
spec.loader.exec_module(db)


def test_contracts_are_liquid_months_q8_to_z4():
    c = hs.HISTORY_CONTRACTS
    assert c[0] == "MGCQ8" and c[-1] == "MGCZ4" and len(c) == 32
    assert all(x[3] in "GJMQZ" for x in c)


def test_history_is_refused_until_the_confirmatory_spec_is_registered():
    def missing():
        raise RuntimeError("not registered")
    with pytest.raises(hs.HistPartitionError, match="must be registered"):
        hs.assert_request_allowed("2019-01-02", "2019-12-31", "history", registered=missing)
    hs.assert_request_allowed("2019-01-02", "2019-12-31", "history", registered=lambda: True)


@pytest.mark.parametrize("a,b,purpose", [("2024-10-01", "2024-11-01", "history"), ("2018-06-29", "2018-07-03", "history"),
                                         ("2025-03-17", "2025-05-01", "reconciliation"), ("2026-07-01", "2026-07-02", "reconciliation"),
                                         ("2025-03-17", "2025-03-18", "anything")])
def test_requests_outside_their_partition_are_refused(a, b, purpose):
    with pytest.raises(hs.HistPartitionError):
        hs.assert_request_allowed(a, b, purpose, registered=lambda: True)


def test_reconciliation_window_is_allowed_without_the_spec():
    hs.assert_request_allowed("2025-03-17", "2025-04-30", "reconciliation")


def test_windows_bound_sessions_exactly_and_chunks_are_contiguous():
    assert db.window_utc("2019-01-02", "2019-01-02") == ("2019-01-01T22:00:00Z", "2019-01-02T22:00:00Z")
    pieces = db.chunks()
    assert pieces[0][0] == "2018-07-02" and pieces[-1][1] == "2024-10-31"
    for (_, hi, _), (lo, _, _) in zip(pieces, pieces[1:]):
        assert db.window_utc(lo, lo)[0] == db.window_utc(hi, hi)[1]       # no gap, no overlap
    for lo, hi, syms in pieces:
        hs.assert_request_allowed(lo, hi, "history", registered=lambda: True)
        assert syms and all(db.delivery(s) >= (int(lo[:4]), int(lo[5:7])) for s in syms)


def test_no_request_reaches_seen_or_protected_dates():
    for q in db.requests_plan():
        assert q["end"] <= "2024-10-31T22:00:00Z" or q["purpose"] == "reconciliation"
        assert not q["start"].startswith("2026") and not q["end"].startswith("2026")


# --- G3-QUIET statistics, verdict and calendar (fixed before the run) ---------------------------------------------------
import numpy as np  # noqa: E402

from src.backtest.gold import g3q_analysis as qa, hist_calendar as hc  # noqa: E402


def test_verdict_rules():
    assert qa.verdict(299, 0.001, 0.001, 0.2, True) == "INCONCLUSIVE_SAMPLE"
    assert qa.verdict(300, 0.01, 0.02, 0.1, True) == "EDGE_CONFIRMED"
    assert qa.verdict(300, 0.01, 0.02, 0.1, False) == "EDGE_SUPPORTED_ACCOUNT_RISK"
    assert qa.verdict(300, 0.01, 0.20, 0.1, True) == "NOT_CONFIRMED"
    assert qa.verdict(300, 0.01, 0.02, -0.1, True) == "NOT_CONFIRMED"


def test_benchmarks_behave():
    rng = np.random.default_rng(1)
    allr = rng.normal(0, 1, 1000)
    good = allr[:300] + 0.5
    assert qa.random_day_p(good, np.concatenate([good, allr[300:]]), draws=500) < 0.01
    assert qa.random_day_p(allr[:300], allr, draws=500) > 0.05
    assert qa.separation_p(good, allr[300:], draws=500) < 0.01
    assert qa.separation_p(allr[:300], allr[300:], draws=500) > 0.05


def test_describe_on_a_tiny_ledger():
    t = [{"session": "2019-01-02", "net_r": 1.0, "net_pnl": 100.0, "quantity": 1, "initial_risk_usd": 100.0, "entry_time": "2019-01-02T09:00:00-05:00",
          "exit_time": "2019-01-02T10:00:00-05:00", "direction": 1, "entry": 1.0, "exit": 2.0, "replay_mfe_points": 2.0, "exit_reason": "TARGET"},
         {"session": "2020-01-02", "net_r": -1.0, "net_pnl": -100.0, "quantity": 1, "initial_risk_usd": 100.0, "entry_time": "2020-01-02T09:00:00-05:00",
          "exit_time": "2020-01-02T09:30:00-05:00", "direction": 1, "entry": 2.0, "exit": 1.0, "replay_mfe_points": 0.5, "exit_reason": "STOP"}]
    d = qa.describe(t, 0.0)
    assert d["n"] == 2 and d["profit_factor"] == 1.0 and d["median_minutes_held"] == 45 and d["median_profit_capture_winners"] == 0.5
    assert set(d["by_year_stress"]) == {"2019", "2020"}


def test_holiday_rule_and_release_calendar():
    ex = hc.excluded_sessions("2019-01-01", "2019-12-31")
    assert ex["2019-04-19"] == "Good Friday" and ex["2019-11-29"] == "day after Thanksgiving" and ex["2019-12-24"] == "24 December"
    assert "2019-12-28" not in ex                                    # weekends are not sessions
    days = hc.announcement_days()
    assert min(days) == "2018-07-06" and max(days) == "2024-10-10" and len(days) == 152
    assert all(pd_weekday(d) < 5 for d in days)


def pd_weekday(d):
    import pandas as pd
    return pd.Timestamp(d).dayofweek


def test_session_of_assigns_the_evening_to_the_next_day():
    import pandas as pd
    spec_ = importlib.util.spec_from_file_location("admit_db", ROOT / "scripts/gold/admit_databento_mgc.py")
    ad = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(ad)
    ts = pd.Series([pd.Timestamp("2019-03-11 18:00", tz="America/New_York").value, pd.Timestamp("2019-03-12 16:59", tz="America/New_York").value])
    assert list(ad.session_of(ts)) == ["2019-03-12", "2019-03-12"]
