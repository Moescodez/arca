"""Tradeify account simulator on hand-built trades: exact integer-cent outcomes for every rule it models."""
from pathlib import Path

import pytest

from src.paper_execution import account_sim as sim

ROOT = Path(__file__).resolve().parents[1]
RULES = sim.load_rules(ROOT / "configs/tradeify/select_rules_2026-11-10.json")
P = RULES["profiles"]
MNQ = 182


def unit(gross_ticks, adverse=0, qty=1, stop=8, session="d1", sid="s", cap=None):
    return sim.TradeUnit(signal_id=sid, session=session, side=1, stop_ticks=stop, gross_ticks=gross_ticks,
                         adverse_ticks=adverse, quantity=qty, liquidity_cap=cap, tick_value_cents=50)


def day(account, session, *trades):
    account.open_session(session)
    out = [account.trade(t, q) for t, q in trades]
    return out, account.close_session()


def test_costs_are_exact_integer_cents():
    a = sim.Account(P["SELECT_50K_EVAL"], commission_cents=MNQ, extra_slip_ticks=1)
    (r,), _ = day(a, "d1", (unit(20, qty=3), 3))
    assert r["net_cents"] == (20 - 2) * 50 * 3 - 182 * 3 == 2154 and a.balance == 5_000_000 + 2154


def test_floor_trails_at_end_of_day_and_is_enforced_intraday():
    a = sim.Account(P["SELECT_50K_EVAL"], commission_cents=MNQ)
    assert a.floor == 4_800_000
    # Day 1: $1,509.10 down intraday (300 ticks x 10 micros + half the commission), closes +$1.80: no breach.
    (r,), _ = day(a, "d1", (unit(4, adverse=300, qty=10), 10))
    assert r == {"taken": True, "net_cents": 180, "event": None} and a.status == "ACTIVE"
    a2 = sim.Account(P["SELECT_50K_EVAL"], commission_cents=MNQ)
    day(a2, "d1", (unit(110, qty=10), 10))                            # +$550 - $18.20
    assert a2.floor == a2.balance - 200_000                            # trailed to the new end-of-day high
    (r,), _ = day(a2, "d2", (unit(-10, adverse=400, qty=10), 10))     # worst equity $2,009.10 below the high
    assert r["event"] == "BREACH" and a2.status == "FAILED" and a2.balance == a2.floor


def test_funded_floor_locks_at_start_plus_100_and_never_moves():
    a = sim.Account(P["SELECT_50K_FLEX"], commission_cents=0)
    day(a, "d1", (unit(4200, qty=1), 1))                               # +$2,100 -> balance $52,100 = the trigger
    assert a.locked and a.floor == 5_010_000
    day(a, "d2", (unit(1000, qty=1), 1))
    assert a.floor == 5_010_000


def test_flex_payout_every_five_winning_days_locks_and_reduces_equity():
    a = sim.Account(P["SELECT_50K_FLEX"], commission_cents=0)
    events = []
    for i in range(5):                                                 # five days of +$500 (threshold $150)
        _, ev = day(a, f"d{i}", (unit(1000, qty=1), 1))
        events += ev
    (payout,) = [e for e in events if e["event"] == "PAYOUT"]
    assert payout["withdrawn_cents"] == 125_000 and payout["trader_cents"] == 112_500   # 50% of $2,500, 90% split
    assert a.balance == 5_125_000 and a.locked and a.floor == 5_010_000
    _, ev = day(a, "d5", (unit(-200, qty=1), 1))                       # a losing day after the payout: no new cycle
    assert not ev and a.winning_days == 0


def test_daily_payouts_respect_buffer_multiple_cap_and_minimum():
    a = sim.Account(P["SELECT_50K_DAILY"], commission_cents=0)
    _, ev = day(a, "d1", (unit(4000, qty=1), 1))                       # +$2,000: still below the $2,100 buffer
    assert ev == []
    _, ev = day(a, "d2", (unit(1000, qty=1), 1))                       # balance $52,500: room $400, 2x cycle huge
    assert ev[0]["withdrawn_cents"] == 40_000 and a.balance == 5_210_000
    _, ev = day(a, "d3", (unit(200, qty=1), 1))                        # +$100 cycle: 2x = $200 < $250 minimum
    assert ev == []
    _, ev = day(a, "d4", (unit(4000, qty=1), 1))                       # cycle $2,100: 2x $4,200 -> cap $1,250
    assert ev[0]["withdrawn_cents"] == 125_000


def test_soft_daily_loss_limit_liquidates_at_the_limit_and_pauses_the_day():
    a = sim.Account(P["SELECT_50K_DAILY"], commission_cents=0)
    (r1, r2), _ = day(a, "d1", (unit(-100, adverse=2100, qty=1, sid="a"), 1), (unit(50, sid="b"), 1))
    assert r1["event"] == "DAILY_LOSS_LIMIT" and a.balance == 5_000_000 - 100_000 and a.status == "ACTIVE"
    assert r2 == {"taken": False, "reason": "DAILY_LOSS_LIMIT_PAUSE"}
    (r3,), _ = day(a, "d2", (unit(50, sid="c"), 1))                    # next session: trading resumes
    assert r3["taken"]


def test_contract_scaling_is_cumulative_and_next_day():
    a = sim.Account(P["SELECT_50K_FLEX"], commission_cents=0)
    (r,), _ = day(a, "d1", (unit(10, qty=25), 25))
    assert r == {"taken": False, "reason": "CONTRACT_LIMIT_20"}
    day(a, "d2", (unit(3000, qty=1), 1))                               # +$1,500 at the close
    assert a.contract_limit() == 30
    day(a, "d3", (unit(-500, qty=1), 1))                               # a drop does not scale back down
    assert a.contract_limit() == 30


def test_evaluation_needs_the_target_and_the_40_percent_consistency():
    a = sim.Account(P["SELECT_50K_EVAL"], commission_cents=0)
    _, ev = day(a, "d1", (unit(6400, qty=1), 1))                       # +$3,200 in one day: target, but 100% of profit
    assert ev == [] and a.status == "ACTIVE"
    for i in range(5):                                                 # +$800 a day: $4,000 ... $7,200 total
        _, ev = day(a, f"d{i + 2}", (unit(1600, qty=1), 1))
        assert ev == []                                                # $3,200 is still above 40% of the total
    _, ev = day(a, "d7", (unit(1600, qty=1), 1))                       # $8,000 total: $3,200 is exactly 40%
    assert ev == [{"event": "PASSED", "session": "d7", "days": 7}] and a.status == "PASSED"


def test_identical_signals_fixed_versus_scaled_sizing():
    t = unit(10, stop=20, cap=50)
    a50, a300 = sim.Account(P["SELECT_50K_EVAL"], commission_cents=MNQ), sim.Account(P["SELECT_300K_EVAL"], commission_cents=MNQ)
    assert sim.size(t, a50, "fixed") == sim.size(t, a300, "fixed") == 1
    # Scaled: max drawdown / 8 over (20 + 3) x 50c + $1.82 = $13.32 a contract.
    assert sim.size(t, a50, "scaled") == 25_000 // 1332 == 18
    assert sim.size(t, a300, "scaled") == min(160, 100_000 // 1332, 50) == 50          # the 1% volume cap binds


def test_failed_attempts_are_charged_and_300k_cannot_reset():
    sessions = [f"d{i}" for i in range(4)]
    losing = [unit(-10, adverse=4000, qty=10, session=s, sid=s) for s in sessions]
    r50 = sim.lifecycle(sessions, losing, RULES, size_label="50K", policy="FLEX", mode="fixed")
    assert r50["evaluations_failed"] >= 1 and r50["cost_cents"] == 16_500 + 10_900 * r50["resets"]
    r300 = sim.lifecycle(sessions, losing, RULES, size_label="300K", policy="FLEX", mode="fixed")
    assert r300["resets"] == 0 and r300["cost_cents"] == 57_000 * r300["purchases"]


def test_a_bigger_account_does_not_win_by_size():
    # Ten sessions of +$400: a 50K Select passes ($3,000 target), a 300K ($14,000 target) cannot.
    sessions = [f"d{i:02d}" for i in range(10)]
    trades = [unit(800, qty=1, session=s, sid=s) for s in sessions]
    r50 = sim.lifecycle(sessions, trades, RULES, size_label="50K", policy="FLEX", mode="fixed")
    r300 = sim.lifecycle(sessions, trades, RULES, size_label="300K", policy="FLEX", mode="fixed")
    assert r50["evaluations_passed"] == 1 and r300["evaluations_passed"] == 0
    assert r300["cost_cents"] > r50["cost_cents"]


def test_resampling_is_reproducible_and_keeps_blocks_whole():
    sessions = [f"d{i:02d}" for i in range(20)]
    trades = [unit(i, session=s, sid=s) for i, s in enumerate(sessions)]
    a = list(sim.block_resample(sessions, trades, block=5, seed=1, draws=3))
    b = list(sim.block_resample(sessions, trades, block=5, seed=1, draws=3))
    assert a == b and all(len(s) == 20 for s, _ in a)
    for _, t in a:
        gross = [u.gross_ticks for u in t]
        for block_start in range(0, 20, 5):                            # each block is 5 consecutive source sessions
            block = gross[block_start:block_start + 5]
            assert block == list(range(block[0], block[0] + 5))


def test_excursion_uses_minute_extremes_and_stops_at_the_stop_fill():
    bars = {0: (110, 95), 60_000: (104, 80), 120_000: (130, 100)}
    long_stop = {"client_id": "a", "side": 1, "entry_fill": 100, "exit_fill": 89, "entry_at_ms": 0, "exit_at_ms": 60_000,
                 "exit_kind": "stop"}
    long_target = {"client_id": "b", "side": 1, "entry_fill": 100, "exit_fill": 130, "entry_at_ms": 0,
                   "exit_at_ms": 120_000, "exit_kind": "target"}
    assert sim.excursions([long_stop, long_target], bars) == {"a": 11, "b": 20}
