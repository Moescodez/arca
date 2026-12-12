"""Topstep rule model v1 (M1): boundaries, clock changes, sessions, news windows, loss limits. Synthetic times only."""
from dataclasses import replace
from datetime import date, datetime, time, timezone

import pytest

from src.paper_execution import topstep_rules as tr
from src.paper_execution.kernel import Intent, PaperKernel

CT = tr.CT
CAL = tr.Calendar("synthetic test calendar", closed=frozenset({date(2026, 11, 26)}),
                  early_close={date(2026, 11, 27): time(12, 15)})
C50 = tr.account("COMBINE", "50K")
CPI = datetime(2026, 11, 12, 7, 30, tzinfo=CT)


def at(y, m, d, hh, mm, ss=0, tz=CT):
    return datetime(y, m, d, hh, mm, ss, tzinfo=tz)


@pytest.mark.parametrize("moment, state, day", [
    (at(2026, 11, 2, 10, 0), "OPEN", date(2026, 11, 2)),
    (at(2026, 11, 2, 15, 9, 59), "OPEN", date(2026, 11, 2)),
    (at(2026, 11, 2, 15, 10), "CLOSED", None),                      # flat by 3:10 PM CT
    (at(2026, 11, 2, 16, 59, 59), "CLOSED", None),
    (at(2026, 11, 2, 17, 0), "OPEN", date(2026, 11, 3)),             # the evening belongs to the next trade date
    (at(2026, 11, 6, 15, 10), "CLOSED", None),                      # Friday close ...
    (at(2026, 11, 7, 12, 0), "CLOSED", None),                       # ... Saturday ...
    (at(2026, 11, 8, 16, 59), "CLOSED", None),                      # ... until Sunday 5:00 PM CT
    (at(2026, 11, 8, 17, 0), "OPEN", date(2026, 11, 9)),
    (at(2026, 11, 25, 17, 0), "CLOSED_HOLIDAY", date(2026, 11, 26)),
    (at(2026, 11, 26, 10, 0), "CLOSED_HOLIDAY", date(2026, 11, 26)),
    (at(2026, 11, 27, 12, 15), "CLOSED", date(2026, 11, 27)),        # early close
])
def test_session_state(moment, state, day):
    assert tr.session_state(moment, CAL) == (state, day)


@pytest.mark.parametrize("utc_moment, state", [
    (at(2026, 11, 1, 22, 59, tz=timezone.utc), "CLOSED"),           # DST ended 1 Nov: 16:59 CST
    (at(2026, 11, 1, 23, 0, tz=timezone.utc), "OPEN"),              # 17:00 CST
    (at(2026, 3, 8, 21, 59, tz=timezone.utc), "CLOSED"),            # DST began 8 Mar: 16:59 CDT
    (at(2026, 3, 8, 22, 0, tz=timezone.utc), "OPEN"),               # 17:00 CDT
])
def test_clock_changes(utc_moment, state):
    assert tr.session_state(utc_moment, CAL)[0] == state


def test_naive_times_and_missing_calendar_fail_closed():
    with pytest.raises(ValueError):
        tr.trade_date(datetime(2026, 11, 2, 10, 0))
    decision = tr.check_open(C50, "MGC", at(2026, 11, 2, 10, 0), 1, 0, None, [])
    assert not decision.allowed and "CALENDAR_MISSING" in decision.reasons[0]


def test_opening_cutoff_two_minutes_before_close_including_early_close():
    assert tr.check_open(C50, "MGC", at(2026, 11, 2, 15, 7, 59), 1, 0, CAL, []).allowed
    assert not tr.check_open(C50, "MGC", at(2026, 11, 2, 15, 8), 1, 0, CAL, []).allowed
    assert tr.check_open(C50, "MGC", at(2026, 11, 27, 12, 12), 1, 0, CAL, []).allowed
    assert not tr.check_open(C50, "MGC", at(2026, 11, 27, 12, 13), 1, 0, CAL, []).allowed


def test_news_window_is_inclusive_and_caps_openings():
    mgc = lambda moment, qty, held=0: tr.check_open(C50, "MGC", moment, qty, held, CAL, [CPI])  # noqa: E731
    assert mgc(at(2026, 11, 12, 7, 24, 59), 30).allowed                 # standard MGC limit 30 for a 50K Combine
    assert mgc(at(2026, 11, 12, 7, 25), 3).allowed                      # window: 3 micros for a 50K Combine
    assert not mgc(at(2026, 11, 12, 7, 25), 4).allowed
    assert mgc(at(2026, 11, 12, 7, 30), 2, held=2).max_new_contracts == 1
    assert not mgc(at(2026, 11, 12, 7, 35), 4).allowed                  # 7:35 is still inside
    assert mgc(at(2026, 11, 12, 7, 35, 1), 4).allowed
    gc = tr.check_open(C50, "GC", at(2026, 11, 12, 7, 30), 1, 0, CAL, [CPI])
    assert not gc.allowed and "blocked" in " ".join(gc.reasons)


@pytest.mark.parametrize("size, symbol, cap", [("50K", "MGC", 30), ("100K", "MGC", 60), ("150K", "MGC", 90),
                                               ("50K", "GC", 3), ("150K", "GC", 9)])
def test_standard_contract_limits(size, symbol, cap):
    acct = tr.account("COMBINE", size)
    assert tr.check_open(acct, symbol, at(2026, 11, 2, 10, 0), cap, 0, CAL, []).allowed
    assert not tr.check_open(acct, symbol, at(2026, 11, 2, 10, 0), cap + 1, 0, CAL, []).allowed
    assert not tr.check_open(acct, symbol, at(2026, 11, 2, 10, 0), 1.0, 0, CAL, []).allowed


def test_combine_mll_trails_end_of_day_never_down_and_locks():
    limits = tr.LossLimits(C50)
    assert limits.floor == 4_800_000
    assert limits.breach(4_800_000) == "MLL" and limits.breach(4_900_001) is None     # touch is a breach
    assert limits.breach(4_900_000) == "DLL"                                          # $1,000 DLL, touch
    limits.end_of_day(5_100_000)
    assert limits.floor == 4_900_000
    limits.end_of_day(5_050_000)
    assert limits.floor == 4_900_000                                                  # never moves down
    limits.end_of_day(5_250_000)
    assert limits.floor == 5_000_000                                                  # locks at the starting balance
    limits.end_of_day(5_400_000)
    assert limits.floor == 5_000_000
    assert limits.headroom_cents(5_400_000) == 5_400_000 - 5_300_000 - 1              # DLL binds first here


def test_express_mll_locks_at_zero_and_payout_resets():
    limits = tr.LossLimits(tr.account("EXPRESS", "50K"))
    assert limits.floor == -200_000
    limits.end_of_day(150_000)
    assert limits.floor == -50_000
    limits.end_of_day(250_000)
    assert limits.floor == 0
    limits.after_payout()
    assert limits.floor == 0
    with pytest.raises(ValueError):
        tr.LossLimits(C50).after_payout()


def test_fees_ticks_provenance_and_open_questions():
    assert (tr.PRODUCTS["MGC"].tick_value_cents, tr.PRODUCTS["MGC"].round_trip_fee_cents) == (100, 192)
    assert (tr.PRODUCTS["GC"].tick_value_cents, tr.PRODUCTS["GC"].round_trip_fee_cents) == (1000, 432)
    assert all(url.startswith("https://help.topstep.com/") and read == "2026-11-09" for url, read, _ in tr.SOURCES.values())
    assert "20261109" in tr.RULESET_VERSION and len(tr.OPEN_QUESTIONS) >= 3


@pytest.mark.parametrize("moment, regime", [(at(2026, 11, 2, 10, 0), "normal"), (at(2026, 11, 2, 17, 10), "reopen"),
                                            (at(2026, 11, 12, 8, 5), "news"), (at(2026, 11, 12, 8, 5, 1), "normal")])
def test_gap_regimes(moment, regime):
    assert tr.gap_regime(moment, [CPI]) == regime


def test_policy_from_rules_sizes_inside_loss_limits_in_the_kernel(tmp_path):
    now = at(2026, 11, 2, 10, 0)
    policy = tr.risk_policy(C50, "MGC", now, [], CAL, stop_slippage_ticks=2, budget_cents=25_000)
    assert (policy.max_adverse_gap_ticks, policy.max_contracts, policy.round_trip_fee_cents) == (20, 30, 192)
    limits = tr.LossLimits(C50)
    equity = 5_000_000
    kernel = PaperKernel(tmp_path / "paper.sqlite")
    kernel.add_account("combine-50k")
    assert kernel.reconcile("combine-50k", [])
    ms = int(now.timestamp() * 1000)
    intent = Intent("sig-1", "MGC", 1, 40000, 39990, 40020, ms - 10, ms - 5)
    floor = equity - limits.headroom_cents(equity) - 1                 # the binding limit (MLL or DLL)
    qty = kernel.reserve("combine-50k", intent, replace(policy, max_age_ms=1000), now_ms=ms, snapshot_ms=ms,
                         equity_cents=equity, floor_cents=floor)
    worst = qty * ((10 + 2 + 20) * 100 + 192)
    assert qty == 7 and limits.breach(equity - worst) is None           # survives stop + slippage + gap
    kernel.close()


def test_no_policy_for_a_forbidden_moment():
    with pytest.raises(ValueError, match="blocked"):
        tr.risk_policy(C50, "GC", at(2026, 11, 12, 7, 30), [CPI], CAL, stop_slippage_ticks=2, budget_cents=25_000)
    with pytest.raises(ValueError, match="cutoff"):
        tr.risk_policy(C50, "MGC", at(2026, 11, 2, 15, 9), [], CAL, stop_slippage_ticks=2, budget_cents=25_000)
