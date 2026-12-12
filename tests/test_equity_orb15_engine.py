import pandas as pd

from src.backtest.equity_orb15_engine import (
    break_retest_orders, close_breakout_orders, false_or_reclaim_orders,
    management_bars,
    orb_fvg_orders, prior_polarity_orders, prior_sweep_orders,
    signal_bars, simulate_order, trigger_breakout_orders,
)


def bars(rows):
    frame = pd.DataFrame(rows)
    frame["timestamp_et"] = pd.to_datetime(frame.pop("timestamp"), utc=False).dt.tz_localize("America/New_York")
    return frame


def base_session(extra):
    rows = []
    for minute in range(30, 45):
        rows.append({"timestamp": f"2025-06-02 09:{minute}", "open": 99.5, "high": 100,
                     "low": 99, "close": 99.5, "volume": 10000})
    rows.extend(extra)
    rows.append({"timestamp": "2025-06-02 15:55", "open": 101, "high": 101, "low": 101,
                 "close": 101, "volume": 10000})
    return bars(rows)


def test_signal_bars_anchor_at_0945_and_complete_at_0948():
    frame = base_session([
        {"timestamp": f"2025-06-02 09:{minute}", "open": 100, "high": 101, "low": 99.5,
         "close": 100.5, "volume": 1000} for minute in range(45, 48)
    ])
    result = signal_bars(frame, 3)
    assert result.index[0].strftime("%H:%M") == "09:45"
    assert result.iloc[0].available_at.strftime("%H:%M") == "09:48"


def test_close_breakout_is_known_at_close_and_market_fills_later():
    frame = base_session([
        {"timestamp": "2025-06-02 09:45", "open": 99.5, "high": 100.2, "low": 99.4, "close": 100.1, "volume": 10000},
        {"timestamp": "2025-06-02 09:46", "open": 100.2, "high": 101, "low": 100.1, "close": 100.8, "volume": 10000},
        {"timestamp": "2025-06-02 09:47", "open": 100.8, "high": 101, "low": 100.5, "close": 100.7, "volume": 10000},
    ])
    order = close_breakout_orders(frame, "TEST", "2025-06-02", 1)[0]
    assert order.available_at.strftime("%H:%M") == "09:46"
    trade, status = simulate_order(frame, order, quantity=10, exit_policy="FIXED_2R")
    assert trade is not None
    assert trade.entry_time.endswith("09:47:00-04:00")


def test_breakout_bar_cannot_be_its_own_retest():
    frame = base_session([
        {"timestamp": "2025-06-02 09:45", "open": 99.5, "high": 100.4, "low": 99.5, "close": 100.2, "volume": 1000},
        {"timestamp": "2025-06-02 09:46", "open": 100.2, "high": 100.3, "low": 99.9, "close": 100.1, "volume": 1000},
    ])
    orders = break_retest_orders(frame, "TEST", "2025-06-02", 1)
    assert len(orders) == 1
    assert orders[0].available_at.strftime("%H:%M") == "09:47"


def test_fvg_limit_activates_only_after_third_bar_close():
    frame = base_session([
        {"timestamp": "2025-06-02 09:45", "open": 100.1, "high": 100.2, "low": 100.0, "close": 100.1, "volume": 1000},
        {"timestamp": "2025-06-02 09:46", "open": 100.2, "high": 100.8, "low": 100.2, "close": 100.7, "volume": 1000},
        {"timestamp": "2025-06-02 09:47", "open": 100.8, "high": 101.0, "low": 100.4, "close": 100.9, "volume": 1000},
    ])
    order = orb_fvg_orders(frame, "TEST", "2025-06-02", 1)[0]
    assert order.available_at.strftime("%H:%M") == "09:48"
    assert order.limit_price == 100.3


def test_trigger_benchmark_has_one_directional_order():
    frame = base_session([{"timestamp": "2025-06-02 09:45", "open": 100, "high": 100, "low": 100, "close": 100, "volume": 1000}])
    # OR open 99.5 and close 99.5 is a doji in the base fixture.
    assert trigger_breakout_orders(frame, "TEST", "2025-06-02") == []


def test_false_reclaim_needs_only_same_boundary_reclaim():
    frame = base_session([
        {"timestamp": f"2025-06-02 09:{minute}", "open": 100.2, "high": 100.5, "low": 100.1,
         "close": 100.2, "volume": 1000} for minute in range(45, 50)
    ] + [
        {"timestamp": f"2025-06-02 09:{minute}", "open": 99.8, "high": 100.1, "low": 99.7,
         "close": 99.9, "volume": 1000} for minute in range(50, 55)
    ])
    orders = false_or_reclaim_orders(frame, "TEST", "2025-06-02")
    assert orders and orders[0].direction == "short"


def test_prior_sweep_rejects_after_earlier_close_beyond_level():
    frame = base_session([
        {"timestamp": f"2025-06-02 09:{minute}", "open": 98.8, "high": 99.0, "low": 98.5,
         "close": 98.8, "volume": 1000} for minute in range(45, 50)
    ] + [
        {"timestamp": f"2025-06-02 09:{minute}", "open": 98.9, "high": 99.3, "low": 98.7,
         "close": 99.2, "volume": 1000} for minute in range(50, 55)
    ])
    assert not [o for o in prior_sweep_orders(frame, "TEST", "2025-06-02", 101, 99) if o.direction == "long"]


def test_prior_polarity_retest_is_later_than_break():
    frame = base_session([
        {"timestamp": f"2025-06-02 09:{minute}", "open": 100.8, "high": 101.3, "low": 100.7,
         "close": 101.2, "volume": 1000} for minute in range(45, 50)
    ] + [
        {"timestamp": f"2025-06-02 09:{minute}", "open": 101.1, "high": 101.3, "low": 100.9,
         "close": 101.1, "volume": 1000} for minute in range(50, 55)
    ])
    orders = prior_polarity_orders(frame, "TEST", "2025-06-02", 101, 98)
    assert orders and orders[0].available_at.strftime("%H:%M") == "09:55"


def test_management_atr_carries_across_sessions_and_has_causal_availability():
    rows = []
    for day, base in (("2025-05-30", 98), ("2025-06-02", 100)):
        for offset in range(75):
            stamp = pd.Timestamp(f"{day} 09:30", tz="America/New_York") + pd.Timedelta(minutes=offset)
            rows.append({"timestamp_et": stamp, "open": base, "high": base + 1,
                         "low": base - 1, "close": base + 0.5, "volume": 100})
    result = management_bars(pd.DataFrame(rows))
    assert result["atr14"].notna().any()
    assert (result["available_at"] == result.index + pd.Timedelta(minutes=5)).all()
    second_day = result[result["session"].eq("2025-06-02")]
    assert pd.notna(second_day.iloc[0]["atr14"])
