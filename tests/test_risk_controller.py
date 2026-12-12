"""M4 risk controller: each kill switch triggers and latches, including across a restart. Synthetic bars only."""
from dataclasses import replace
from datetime import date, datetime

import pytest

from src.paper_execution import ledger
from src.paper_execution import topstep_rules as tr
from src.paper_execution.controller import AccountController, Signal
from src.paper_execution.fake_adapter import Bar, FakeVenue
from src.paper_execution.journal import Journal

CT = tr.CT
CAL = tr.Calendar("synthetic test calendar")
CPI = datetime(2026, 11, 12, 7, 30, tzinfo=CT)


def at(d, hh, mm):
    return int(datetime(2026, 11, d, hh, mm, tzinfo=CT).timestamp() * 1000)


def bar(d, hh, mm, o, h, low, c):
    return Bar(at(d, hh, mm), o, h, low, c)


def signal(i="s1", side=1, limit=40000, stop=39990, symbol="MGC"):
    return Signal(i, symbol, side, limit, stop, 2)


@pytest.fixture
def rig(tmp_path):
    def build(acct=None, tag="", **kw):
        journal, venue = Journal(tmp_path / f"paper{tag}.jsonl"), FakeVenue(slip_ticks=1)
        ctl = AccountController("c50", acct or tr.account("COMBINE", "50K"), journal, venue, CAL, [CPI],
                                kill_path=tmp_path / "KILL", **kw)
        return ctl, venue, journal
    build.kill = tmp_path / "KILL"
    return build


def step(ctl, venue, b):
    venue.on_bar(b)
    return ctl.after_bar(b, "MGC")


def position(journal, name="c50"):
    return ledger.position(journal.state(), name, "MGC")


def open_long(ctl, venue, journal, d=2, hh=10, mm=0):
    verdict = ctl.propose(signal(f"s{d}{hh}{mm}"), at_ms=at(d, hh, mm))
    assert verdict.accepted, verdict.reasons
    step(ctl, venue, bar(d, hh, mm + 1, 40000, 40002, 39999, 40001))     # open at the limit: fills 40000
    assert position(journal) == verdict.quantity
    return verdict


def test_sizes_inside_the_binding_limit_and_one_bracket_at_a_time(rig):
    ctl, venue, journal = rig()
    verdict = open_long(ctl, venue, journal)
    assert verdict.quantity == 7                       # (10 + 2 slip + 20 gap) x $1 + $1.92 = $33.92; $250 budget
    again = ctl.propose(signal("s2"), at_ms=at(2, 10, 2))
    assert not again.accepted and "ACTIVE_BRACKET" in again.reasons


def test_news_window_gap_reserve_and_caps(rig):
    ctl, venue, journal = rig()
    # inside a Tier 1 window the gap reserve is 150 ticks: (10 + 2 + 150) x $1 + $1.92 = $163.92 a contract -> 1
    assert ctl.propose(signal(), at_ms=at(12, 7, 30)).quantity == 1
    big, _, _ = rig(tag="-big", budget_cents=100_000)
    assert big.propose(signal("b"), at_ms=at(12, 7, 30)).quantity == 3     # sizing allows 6; the window caps MGC at 3
    gc_ctl, _, _ = rig(tag="-gc")
    verdict = gc_ctl.propose(signal("g1", symbol="GC"), at_ms=at(12, 7, 31))
    assert not verdict.accepted and verdict.reasons == ("GC openings blocked in a Tier 1 window",
                                                        "quantity 1 exceeds remaining limit 0")


def test_flatten_by_deadline_then_cutoff(rig):
    ctl, venue, journal = rig()
    open_long(ctl, venue, journal, hh=14, mm=58)
    for mm in range(0, 7):
        assert "FLATTEN_DEADLINE" not in step(ctl, venue, bar(2, 15, mm, 40001, 40003, 40000, 40002))
    assert "FLATTEN_DEADLINE" in step(ctl, venue, bar(2, 15, 7, 40001, 40003, 40000, 40002))
    step(ctl, venue, bar(2, 15, 8, 40002, 40003, 40001, 40002))         # forced flat at the 15:08 open
    assert position(journal) == 0
    late = ctl.propose(signal("late"), at_ms=at(2, 15, 8))
    assert not late.accepted and any("cutoff" in r for r in late.reasons)
    ctl.close_day(date(2026, 11, 2), at_ms=at(2, 15, 11))


def test_global_kill_halts_flattens_and_latches_across_restart(rig):
    ctl, venue, journal = rig()
    open_long(ctl, venue, journal)
    rig.kill.touch()
    assert "GLOBAL_KILL" in step(ctl, venue, bar(2, 10, 2, 40001, 40003, 40000, 40002))
    step(ctl, venue, bar(2, 10, 3, 40002, 40003, 40001, 40002))
    assert position(journal) == 0 and journal.state()["accounts"]["c50"]["halted"]
    rig.kill.unlink()                                                  # removing the file does not un-halt
    assert not ctl.propose(signal("after"), at_ms=at(2, 10, 5)).accepted
    restarted = AccountController("c50", tr.account("COMBINE", "50K"), journal, venue, CAL, [CPI], kill_path=rig.kill)
    verdict = restarted.propose(signal("after2"), at_ms=at(2, 10, 6))
    assert not verdict.accepted and "HALTED: GLOBAL_KILL" in verdict.reasons


def test_dll_breach_flattens_and_locks_only_the_day(rig):
    ctl, venue, journal = rig()
    open_long(ctl, venue, journal)
    fired = step(ctl, venue, bar(2, 10, 2, 39850, 39860, 39840, 39855))  # gaps 140 ticks through the stop
    assert "DLL_BREACH" in fired and position(journal) == 0
    same_day = ctl.propose(signal("again"), at_ms=at(2, 10, 5))
    assert not same_day.accepted and "DLL_BREACH" in same_day.reasons
    ctl.close_day(date(2026, 11, 2), at_ms=at(2, 15, 11))
    assert ctl.propose(signal("next"), at_ms=at(3, 9, 0)).accepted         # a new trade date


def test_soft_daily_stop_blocks_new_entries_for_the_day(rig):
    ctl, venue, journal = rig()
    open_long(ctl, venue, journal)
    fired = step(ctl, venue, bar(2, 10, 2, 39930, 39935, 39925, 39930))   # gap loss about $510: past $500, short of $1,000
    assert fired == ["SOFT_DAILY_STOP"]
    verdict = ctl.propose(signal("again"), at_ms=at(2, 10, 5))
    assert not verdict.accepted and "SOFT_DAILY_STOP" in verdict.reasons
    ctl.close_day(date(2026, 11, 2), at_ms=at(2, 15, 11))
    assert ctl.propose(signal("next"), at_ms=at(3, 9, 0)).accepted


def test_mll_breach_is_permanent(rig):
    no_dll = replace(tr.account("COMBINE", "50K"), dll_cents=None)
    ctl, venue, journal = rig(no_dll, soft_stop_cents=10**9)
    open_long(ctl, venue, journal)
    assert "MLL" in step(ctl, venue, bar(2, 10, 2, 39700, 39710, 39690, 39700))   # ~$2,107 loss through the stop
    ctl.close_day(date(2026, 11, 2), at_ms=at(2, 15, 11))
    verdict = ctl.propose(signal("next"), at_ms=at(3, 9, 0))
    assert not verdict.accepted and "HALTED: MLL" in verdict.reasons


def test_reconciliation_mismatch_halts(rig):
    ctl, venue, journal = rig()
    journal.append("ghost", {"type": "ORDER_SUBMITTED", "account": "c50", "order_id": "ghost", "symbol": "MGC",
                             "side": 1, "quantity": 1, "kind": "MARKET", "price_ticks": None, "reduce_only": False,
                             "tick_value_cents": 100}, at_ms=at(2, 9, 59))
    assert "RECONCILIATION_MISMATCH" in step(ctl, venue, bar(2, 10, 0, 40000, 40001, 39999, 40000))
    assert journal.state()["accounts"]["c50"]["halt_reason"] == "RECONCILIATION_MISMATCH"


def test_a_venue_event_the_ledger_rejects_halts(rig):
    ctl, venue, journal = rig()
    venue.events.append((at(2, 10, 0), {"type": "FILL", "order_id": "nope", "fill_id": "x", "quantity": 1,
                                        "price_ticks": 40000, "fee_cents": 96}))
    assert "JOURNAL_REJECTED_VENUE_EVENT" in ctl.after_bar(bar(2, 10, 0, 40000, 40001, 39999, 40000), "MGC")
    assert journal.state()["accounts"]["c50"]["halted"]


def test_unreachable_venue_refuses_without_halting(rig):
    ctl, venue, journal = rig()
    venue.disconnect()
    verdict = ctl.propose(signal(), at_ms=at(2, 10, 0))
    assert not verdict.accepted and "VENUE_UNREACHABLE" in verdict.reasons
    assert not journal.state()["accounts"]["c50"]["halted"]
    venue.reconnect()
    assert ctl.propose(signal(), at_ms=at(2, 10, 1)).accepted


def test_restart_rebuilds_the_trailing_limit_from_the_journal(rig):
    ctl, venue, journal = rig()
    open_long(ctl, venue, journal)
    step(ctl, venue, bar(2, 10, 2, 40015, 40030, 40014, 40025))           # target 40020 traded through: +$140
    assert position(journal) == 0
    ctl.close_day(date(2026, 11, 2), at_ms=at(2, 15, 11))
    balance = ledger.cash_cents(journal.state(), "c50")
    restarted = AccountController("c50", tr.account("COMBINE", "50K"), journal, venue, CAL, [CPI], kill_path=rig.kill)
    assert restarted.limits.floor == ctl.limits.floor == max(4_800_000, min(5_000_000, balance - 200_000))
    assert restarted.limits.session_start == balance
    receipt = ctl.compliance_receipt()
    assert receipt["status"] == "SURVIVED" and receipt["model_version"].startswith("funded_account_compliance_v3")
