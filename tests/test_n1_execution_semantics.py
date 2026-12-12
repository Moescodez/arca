"""N1, specified by hand: a 2R target reached inside the entry minute.

The frozen engine works stop and target from the entry minute, after its fill at the open. The native Pine
port works the target only from the next minute. These synthetic minutes are written from that rule, not
taken from either simulator's output.
"""
import importlib.util
from pathlib import Path

import pandas as pd
import pytest

from src.research.native_execution_model import pine_port_exit

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("frozen_engine_for_n1", ROOT / "reports/futures/trade_first/v1/engine.py")
needs_engine = pytest.mark.skipif(not (ROOT / "reports/futures/trade_first/v1/engine.py").exists(), reason="frozen engine not present")


def engine():
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.PRODUCTS.update({"MNQ": {"tick": .25, "point": 2., "fee": 1.22, "max_qty": 10}})
    return module


def minutes(rows, day="2025-09-12", start="10:00"):
    first = pd.Timestamp(f"{day} {start}", tz="America/New_York")
    return pd.DataFrame([{"bar_start_et": first + pd.Timedelta(minutes=i), "open": o, "high": h, "low": l, "close": c, "volume": 1000}
                         for i, (o, h, l, c) in enumerate(rows)])


# Short at the 10:00 open 100.00 (one tick of slippage gives 99.75), stop 102.00, so risk 2.25 and target 95.25.
SIGNAL = {"session": "2025-09-12", "contract": "MNQU5", "signal_time": "2025-09-12T10:00:00-04:00", "direction": -1, "signal_close": 100.0,
          "atr": 8.0, "stop": 102.0, "limit": 98.0, "prior5_volume": 1e6, "volatility_regime": "NORMAL"}
TARGET_IN_ENTRY_MINUTE_THEN_REVERSAL = [(100.0, 101.0, 94.5, 99.0), (99.0, 101.5, 98.0, 101.0), (101.0, 102.5, 100.5, 102.0)]


@needs_engine
def test_engine_fills_the_target_inside_the_entry_minute():
    trade, reason = engine().execute("MNQ", {"id": "C1", "exit": "2R"}, SIGNAL, minutes(TARGET_IN_ENTRY_MINUTE_THEN_REVERSAL), 1, 1, 0.0, -2000.0, -500.0)
    assert reason == "FILLED" and trade["entry"] == 99.75 and trade["target"] == 95.25
    assert trade["exit_reason"] == "TARGET_2R" and trade["exit_time"].endswith("10:00:00-04:00") and trade["exit"] == 95.25


@needs_engine
def test_engine_puts_the_stop_first_when_both_fall_in_the_entry_minute():
    both = [(100.0, 102.5, 94.5, 99.0)] + TARGET_IN_ENTRY_MINUTE_THEN_REVERSAL[1:]
    trade, _ = engine().execute("MNQ", {"id": "C1", "exit": "2R"}, SIGNAL, minutes(both), 1, 1, 0.0, -2000.0, -500.0)
    assert trade["exit_reason"] == "STOP" and trade["ambiguous_stop_target"] == 1


def bars(rows, start="10:00"):
    first = pd.Timestamp(f"2025-09-12 {start}")
    return [{"time": (first + pd.Timedelta(minutes=i)).strftime("%H:%M"), "open": o, "high": h, "low": l} for i, (o, h, l, _) in enumerate(rows)]


def test_port_misses_the_entry_minute_target_and_can_then_stop_out():
    exit_ = pine_port_exit(bars(TARGET_IN_ENTRY_MINUTE_THEN_REVERSAL), -1, 102.0, 95.25, 1)
    assert exit_ == {"time": "10:02", "price": 102.25, "reason": "STOP", "ambiguous": False}


def test_port_takes_the_target_next_minute_at_the_target_or_a_better_open():
    later = [(100.0, 101.0, 94.5, 96.0), (96.0, 96.5, 93.0, 94.0)]
    assert pine_port_exit(bars(later), -1, 102.0, 95.25, 1) == {"time": "10:01", "price": 95.25, "reason": "TARGET_2R"}
    gapped = [(100.0, 101.0, 94.5, 95.0), (95.0, 95.5, 93.0, 94.0)]
    assert pine_port_exit(bars(gapped), -1, 102.0, 95.25, 1) == {"time": "10:01", "price": 95.0, "reason": "TARGET_2R"}


def test_port_stop_works_inside_the_entry_minute():
    assert pine_port_exit(bars([(100.0, 102.5, 99.0, 102.0)]), -1, 102.0, 95.25, 1)["reason"] == "STOP"
