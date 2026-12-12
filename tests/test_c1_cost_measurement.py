"""C1 cost measurement, on invented quotes with the arithmetic written out. No market data."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import measure_c1_costs as m  # noqa: E402


def trade(direction=1, reason="STOP", entry=100.25, stop=90.0, target=120.75, exit_=89.75, limit=101.0, quantity=2, net=-44.44):
    return {"session": "2025-05-01", "contract": "MNQM5", "direction": direction, "signal_time": "s", "entry_time": "2025-05-01T10:00:00-04:00", "exit_time": "2025-05-01T10:30:00-04:00", "entry": entry, "stop": stop, "target": target, "exit": exit_, "exit_reason": reason, "quantity": quantity, "net_pnl": net, "limit": limit}


def quote(bid, ask, bid_size=50, ask_size=50):
    return {"bid_price": bid, "ask_price": ask, "bid_size": bid_size, "ask_size": ask_size}


def test_stop_fills_at_the_bid_when_a_trade_first_reaches_it():
    # Long 2 at the ask 100.25, spread 1 tick. First trade at the stop is at time 2, where the bid is 89.50: 2 ticks past the stop.
    # Gross (89.50 - 100.25) x $2 x 2 = -$43.00. Fees $2.44. Net -$45.44. Model net -$44.44.
    prices = [{"price": 91.0, "timestamp": 1}, {"price": 90.0, "timestamp": 2}, {"price": 95.0, "timestamp": 3}]
    seen = []
    def at(stamp):
        seen.append(stamp)
        return quote(89.5, 89.75)
    r = m.measure_trade(trade(), quote(100.0, 100.25), prices, at)
    assert seen == [2] and r["status"] == "MEASURED" and r["exit_kind"] == "STOP"
    assert r["entry_measured"] == 100.25 and r["entry_cost_ticks_vs_model"] == 0 and r["entry_spread_ticks"] == 1
    assert r["exit_measured"] == 89.5 and r["exit_slippage_ticks_past_stop"] == 2
    assert r["gross_usd"] == -43.0 and r["net_usd"] == pytest.approx(-45.44) and not r["flags"]


def test_target_needs_a_trade_one_tick_through_and_fills_at_the_target():
    # Touching 120.75 does nothing. 121.00 is one tick through. Gross (120.75 - 100.25) x $2 x 2 = $82.00. Fees $2.44. Net $79.56.
    prices = [{"price": 120.75, "timestamp": 1}, {"price": 121.0, "timestamp": 2}]
    r = m.measure_trade(trade(reason="TARGET_2R", exit_=120.75, net=79.56), quote(100.0, 100.25), prices, lambda s: pytest.fail("A target fill needs no quote"))
    assert r["exit_kind"] == "TARGET" and r["exit_measured"] == 120.75 and r["net_usd"] == pytest.approx(79.56) and not r["flags"]


def test_trades_settle_a_same_minute_conflict_and_flag_the_change():
    # The model said stop. The tape shows the target traded through first, so the measured exit is the target.
    prices = [{"price": 121.0, "timestamp": 1}, {"price": 89.0, "timestamp": 2}]
    r = m.measure_trade(trade(), quote(100.0, 100.25), prices, lambda s: None)
    assert r["exit_kind"] == "TARGET" and "SEQUENCE_DIFFERS_FROM_MODEL" in r["flags"]
    # And the reverse: the model said target, the tape shows the stop first.
    prices = [{"price": 89.0, "timestamp": 1}, {"price": 121.0, "timestamp": 2}]
    r = m.measure_trade(trade(reason="TARGET_2R", exit_=120.75), quote(100.0, 100.25), prices, lambda s: quote(88.75, 89.0))
    assert r["exit_kind"] == "STOP" and "SEQUENCE_DIFFERS_FROM_MODEL" in r["flags"]


def test_forced_flat_pays_the_opposing_quote_at_the_saved_minute():
    r = m.measure_trade(trade(reason="FORCED_FLAT_1555", exit_=110.0), quote(100.0, 100.25), [], lambda s: quote(110.0, 110.5))
    assert r["exit_kind"] == "FLAT" and r["exit_measured"] == 110.0 and r["exit_slippage_ticks_past_stop"] is None


def test_short_side_mirrors():
    # Short at the bid 100.00. Stop 110. Trade at 110 with the ask at 110.25: one tick past. Gross (100 - 110.25) x $2 x 2 = -$41.00.
    prices = [{"price": 110.0, "timestamp": 5}]
    r = m.measure_trade(trade(direction=-1, stop=110.0, target=80.0, entry=100.0, limit=99.0), quote(100.0, 100.25), prices, lambda s: quote(110.0, 110.25))
    assert r["entry_measured"] == 100.0 and r["exit_measured"] == 110.25 and r["exit_slippage_ticks_past_stop"] == 1 and r["gross_usd"] == -41.0


def test_an_entry_quoted_beyond_the_limit_is_cancelled_not_filled():
    r = m.measure_trade(trade(limit=100.0), quote(100.0, 100.25), [], lambda s: None)
    assert r["status"] == m.ENTRY_CANCELLED and "net_usd" not in r


def test_thin_quote_and_missing_data_are_reported_not_invented():
    r = m.measure_trade(trade(), quote(100.0, 100.25, ask_size=1), [{"price": 90.0, "timestamp": 1}], lambda s: quote(89.75, 90.0))
    assert "QUOTE_SIZE_BELOW_ORDER" in r["flags"]
    assert m.measure_trade(trade(), None, [], lambda s: None)["status"] == "UNMEASURED"
    assert m.measure_trade(trade(), quote(100.5, 100.25), [], lambda s: None)["status"] == "UNMEASURED"
    assert m.measure_trade(trade(), quote(100.0, 100.25), [{"price": 95.0, "timestamp": 1}], lambda s: None)["status"] == "UNMEASURED"


def done(net, quantity=2):
    return {"status": "MEASURED", "net_usd": net, "quantity": quantity, "session": "2025-05-01", "net_model_usd": net, "flags": [], "entry_cost_ticks_vs_model": 0, "entry_spread_ticks": 1, "exit_slippage_ticks_past_stop": None}


@pytest.mark.parametrize("nets,verdict", [([-1.0] * 100, "DROP_RECOMMENDED"), ([0.0] * 100, "DROP_RECOMMENDED"), ([1.0] * 100, "FRAGILE"), ([3.0] * 100, "SURVIVES_COST_CHECK")])
def test_the_fixed_verdicts(nets, verdict):
    # One more tick per side costs 2 x $0.50 x 2 contracts = $2.00 a trade. So $1.00 a trade is fragile, and $3.00 survives.
    assert m.summarise([{"session": "2025-05-01", "net_pnl": 0.0}], [done(n) for n in nets])["verdict"] == verdict


def test_too_few_measured_is_inconclusive_whatever_the_result():
    missing = [{"status": "UNMEASURED", "reason": "x", "flags": []}] * 16
    assert m.summarise([{"session": "2025-05-01", "net_pnl": 0.0}], [done(5.0)] * 99 + missing)["verdict"] == "INCONCLUSIVE"


def test_requests_stay_inside_one_minute_and_times_become_utc():
    calls = []
    class Fake:
        def get(self, path, params):
            calls.append((path, params))
            return {"results": []}
    m.minute_trades(Fake(), "MNQM5", "2025-05-01T10:30:00-04:00")
    assert calls[0][1]["timestamp.gte"] == "2025-05-01T14:30:00Z" and calls[0][1]["timestamp.lt"] == "2025-05-01T14:31:00Z"
    m.quote_at_time(Fake(), "MNQM5", "2025-05-01T10:30:00-04:00")
    assert calls[1][1]["timestamp.lte"] == "2025-05-01T14:30:00Z" and calls[1][1]["limit"] == 1


def test_price_units_are_checked_against_the_saved_bar():
    bar = {"high": 100.0, "low": 90.0}
    assert m.outside_bar([90.0, 95.0, 100.25, 89.75], bar) == 0
    assert m.outside_bar([190.0, 100.5, 89.5], bar) == 3
    # 2 of 100 prices outside the bar is over the 1% limit, so a good-looking result still reads as inconclusive.
    rows = [done(3.0)] * 100
    sessions = [{"session": "2025-05-01", "net_pnl": 0.0}]
    assert m.summarise(sessions, rows, {"prices_checked": 100, "outside_bar": 1})["verdict"] == "SURVIVES_COST_CHECK"
    assert m.summarise(sessions, rows, {"prices_checked": 100, "outside_bar": 2})["verdict"] == "INCONCLUSIVE"


def test_quote_age_uses_exchange_nanoseconds():
    stamp = "2025-05-01T10:00:00-04:00"
    from datetime import datetime
    seconds = datetime.fromisoformat(stamp).timestamp()
    assert m.quote_age_seconds({"timestamp": int((seconds - 7) * 1e9)}, stamp) == pytest.approx(7, abs=1e-3)
