"""M3 fake venue: agreement with the independent fill oracle, OCO, expiry, flatten, latency, disconnects, journal."""
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "reference"))
import fill_reference as ref  # noqa: E402  independent oracle, imports nothing from Arca

from src.paper_execution import ledger  # noqa: E402
from src.paper_execution.fake_adapter import Bar, Bracket, Disconnected, FakeVenue, JournalingClient  # noqa: E402
from src.paper_execution.journal import Journal  # noqa: E402

MIN = 60_000


def bracket(cid="b1", side=1, limit=40000, stop=39990, target=40020, qty=2, **kw):
    args = dict(client_id=cid, account="acct", symbol="MGC", side=side, quantity=qty, stop_ticks=stop,
                tick_value_cents=100, round_trip_fee_cents=192, limit_ticks=limit, target_ticks=target)
    args.update(kw)
    return Bracket(**args)


def outcome(venue, cid):
    fills = [e for _, e in venue.events if e["type"] == "FILL" and e["order_id"].startswith(cid + ":")]
    assert len(fills) <= 1, "OCO violated: more than one exit fill"
    if not fills:
        return ref.CONTINUE, None
    return (ref.STOP if fills[0]["order_id"].endswith(":stop") else ref.TARGET), fills[0]["price_ticks"]


def entry_fill(venue, cid):
    fills = [e for _, e in venue.events if e["type"] == "FILL" and e["order_id"] == cid]
    return fills[0]["price_ticks"] if fills else None


def random_bar(rng, centre, t):
    o, c = centre + rng.randint(-7, 7), centre + rng.randint(-9, 9)
    return Bar(t, o, max(o, c) + rng.randint(0, 9), min(o, c) - rng.randint(0, 9), c)


def test_agrees_with_the_independent_oracle_on_random_minutes():
    rng, seen = random.Random(20261109), set()
    for case in range(4000):
        side, slip = rng.choice((1, -1)), rng.choice((1, 3))
        limit = 40000
        stop, target = limit - side * rng.randint(2, 12), limit + side * rng.randint(2, 20)
        venue = FakeVenue(slip_ticks=slip)
        venue.submit(bracket(side=side, limit=limit, stop=stop, target=target), at_ms=0)
        bar1, bar2 = random_bar(rng, limit, MIN), random_bar(rng, limit, 2 * MIN)
        venue.on_bar(bar1)
        price, kind = ref.resting_entry(ref.Bar(bar1.open, bar1.high, bar1.low, bar1.close), side, limit, slip)
        assert entry_fill(venue, "b1") == price, (case, bar1)
        if price is None:
            continue
        rbar1 = ref.Bar(bar1.open, bar1.high, bar1.low, bar1.close)
        expected = ref.worst(ref.bracket_outcomes(rbar1, side, stop, target) if kind == "AT_OPEN"
                             else ref.resting_fill_minute_outcomes(rbar1, side, limit, stop, target))
        got, exit_price = outcome(venue, "b1")
        assert got == expected, (case, kind, bar1, stop, target)
        seen.add((kind, got))
        rbar = rbar1
        if got == ref.CONTINUE:
            venue.on_bar(bar2)
            rbar = ref.Bar(bar2.open, bar2.high, bar2.low, bar2.close)
            got, exit_price = outcome(venue, "b1")
            assert got == ref.worst(ref.bracket_outcomes(rbar, side, stop, target)), (case, bar2)
            seen.add(("LATER", got))
        if got == ref.STOP:
            assert exit_price == ref.stop_exit(rbar, side, stop, slip)
        elif got == ref.TARGET:
            assert exit_price == target
    assert {("AT_OPEN", ref.STOP), ("THROUGH", ref.STOP), ("THROUGH", ref.CONTINUE), ("LATER", ref.TARGET),
            ("LATER", ref.STOP), ("LATER", ref.CONTINUE)} <= seen


def test_reward_target_is_measured_from_the_actual_fill():
    venue = FakeVenue(slip_ticks=1)
    venue.submit(bracket(target=None, reward_r=2), at_ms=0)
    venue.on_bar(Bar(MIN, 39998, 40001, 39997, 39999))                  # marketable: fill 39999, risk 9 ticks
    target = [e for _, e in venue.events if e.get("order_id") == "b1:target" and e["type"] == "ORDER_SUBMITTED"][0]
    assert entry_fill(venue, "b1") == 39999 and target["price_ticks"] == 39999 + 2 * 9


def test_touch_does_not_fill_and_the_entry_expires():
    venue = FakeVenue()
    venue.submit(bracket(eligible_bars=2), at_ms=0)
    venue.on_bar(Bar(MIN, 40005, 40008, 40000, 40004))                   # low touches the limit exactly
    venue.on_bar(Bar(2 * MIN, 40006, 40009, 40003, 40007))
    venue.on_bar(Bar(3 * MIN, 39990, 39995, 39985, 39990))               # would fill, but the window has closed
    assert entry_fill(venue, "b1") is None
    assert venue.events[-1][1] == {"type": "ORDER_CANCELLED", "order_id": "b1", "reason": "LIMIT_EXPIRED"}


def test_latency_delays_eligibility():
    venue = FakeVenue(latency_bars=1)
    venue.submit(bracket(eligible_bars=1), at_ms=0)
    venue.on_bar(Bar(MIN, 39995, 39996, 39994, 39995))                  # marketable, but not yet live
    assert entry_fill(venue, "b1") is None
    venue.on_bar(Bar(2 * MIN, 39995, 39996, 39994, 39995))
    assert entry_fill(venue, "b1") == 39996


def test_forced_flat_comes_first_and_cancels_both_children():
    venue = FakeVenue(slip_ticks=1)
    venue.submit(bracket(), at_ms=0)
    venue.on_bar(Bar(MIN, 40000, 40002, 39999, 40001))
    venue.request_flatten("b1")
    venue.on_bar(Bar(2 * MIN, 40030, 40040, 39980, 40000))               # target and stop both in range
    tail = [e for _, e in venue.events][-4:]
    assert [e["type"] for e in tail] == ["ORDER_CANCELLED", "ORDER_CANCELLED", "ORDER_SUBMITTED", "FILL"]
    assert tail[-1]["price_ticks"] == 40029 and tail[-1]["tag"] == "FORCED_FLAT"
    with pytest.raises(ValueError):
        venue.request_flatten("b1")                                       # nothing open any more


def test_venue_clock_cannot_run_backwards():
    venue = FakeVenue()
    venue.on_bar(Bar(5 * MIN, 40000, 40001, 39999, 40000))
    with pytest.raises(ValueError, match="clock"):
        venue.submit(bracket(), at_ms=MIN)
    assert venue.brackets == {}


def test_disconnects_lost_ack_and_reconciliation_through_the_journal(tmp_path):
    journal = Journal(tmp_path / "paper.jsonl")
    journal.append("open", {"type": "ACCOUNT_OPENED", "account": "acct", "starting_balance_cents": 5_000_000}, at_ms=0)
    venue = FakeVenue(slip_ticks=1)
    client = JournalingClient(venue, journal)
    venue.disconnect()
    with pytest.raises(Disconnected):
        client.submit(bracket(), at_ms=10)
    assert venue.brackets == {}                                           # never sent
    venue.reconnect()
    venue.lose_next_ack()
    with pytest.raises(Disconnected):
        client.submit(bracket(), at_ms=10)                                # accepted, acknowledgement lost
    assert client.submit(bracket(), at_ms=10) == "b1" and len(venue.brackets) == 1   # retry: same order, no duplicate
    with pytest.raises(ValueError, match="reused"):
        client.submit(bracket(qty=3), at_ms=10)
    venue.disconnect()
    venue.on_bar(Bar(MIN, 40000, 40002, 39999, 40001))                    # the venue keeps trading while we are blind
    venue.on_bar(Bar(2 * MIN, 40015, 40025, 40010, 40022))                # target traded through
    with pytest.raises(Disconnected):
        client.sync()
    venue.reconnect()
    assert client.sync() > 0
    assert client.sync() == 0                                             # nothing redelivered
    ok, detail = client.reconcile()
    assert ok, detail
    state = journal.state()
    acct = state["accounts"]["acct"]
    assert ledger.position(state, "acct", "MGC") == 0
    assert acct["realized_cents"] == (40020 - 40000) * 100 * 2 and acct["fees_cents"] == 192 * 2   # open at the limit: capped fill 40000
    assert journal.state() == Journal(journal.path).state()               # recovery is a replay


def test_reconciliation_detects_a_missing_event(tmp_path):
    journal = Journal(tmp_path / "paper.jsonl")
    journal.append("open", {"type": "ACCOUNT_OPENED", "account": "acct", "starting_balance_cents": 0}, at_ms=0)
    venue = FakeVenue()
    client = JournalingClient(venue, journal)
    client.submit(bracket(), at_ms=10)
    client.sync()
    venue.on_bar(Bar(MIN, 40000, 40002, 39999, 40001))                    # fills; not yet journalled
    ok, _ = client.reconcile()
    assert not ok                                                         # M4 must halt on this


def test_oco_never_double_fills_over_long_random_paths(tmp_path):
    rng = random.Random(7)
    journal = Journal(tmp_path / "paper.jsonl")
    journal.append("open", {"type": "ACCOUNT_OPENED", "account": "acct", "starting_balance_cents": 0}, at_ms=0)
    venue = FakeVenue(slip_ticks=rng.choice((1, 3)))
    client = JournalingClient(venue, journal)
    t, price = MIN, 40000
    for i in range(150):
        side = rng.choice((1, -1))
        cid = f"b{i}"
        client.submit(bracket(cid=cid, side=side, limit=price, stop=price - side * 8, target=price + side * 12,
                              eligible_bars=3), at_ms=t)
        for _ in range(rng.randint(1, 8)):
            bar = random_bar(rng, price, t)
            venue.on_bar(bar)
            price, t = bar.close, t + MIN
            if venue.brackets[cid]["state"] in ("CLOSED", "EXPIRED"):
                break
        if venue.brackets[cid]["state"] == "PENDING":
            venue.cancel(cid, at_ms=t)                                     # one active bracket per account/symbol
        if venue.brackets[cid]["state"] == "OPEN":
            venue.request_flatten(cid)
            venue.on_bar(random_bar(rng, price, t))
            t += MIN
        outcome(venue, cid)                                               # asserts at most one exit fill
        client.sync()
    assert client.reconcile()[0]
    state = journal.state()
    assert ledger.position(state, "acct", "MGC") == 0 and ledger.open_orders(state, "acct") == []


def test_one_active_bracket_per_account_and_symbol():
    venue = FakeVenue()
    venue.submit(bracket(cid="b1"), at_ms=0)
    with pytest.raises(ValueError, match="still active"):
        venue.submit(bracket(cid="b2", side=-1, stop=40010, target=39980), at_ms=0)
    venue.cancel("b1", at_ms=0)
    assert venue.submit(bracket(cid="b2", side=-1, stop=40010, target=39980), at_ms=0) == "b2"
