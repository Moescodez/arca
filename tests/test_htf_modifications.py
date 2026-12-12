"""Modified fills and signals must follow the protocol. Synthetic bars only."""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_htf_modifications as mods  # noqa: E402
from src.backtest import research_execution as execution  # noqa: E402
from src.backtest import research_signals  # noqa: E402

START = pd.Timestamp("2025-05-09 10:00", tz="America/New_York")


def minutes(count=30, base=100.0, overrides=None):
    rows = []
    for n in range(count):
        when = START + pd.Timedelta(minutes=n)
        row = {"bar_start_et": when, "open": base, "high": base + .5, "low": base - .5, "close": base}
        row.update((overrides or {}).get(n, {}))
        rows.append(row)
    return pd.DataFrame(rows)


def signal(direction=1, limit=100.25):
    return {"signal_time": START.isoformat(), "direction": direction, "limit": limit, "session": "2025-05-09"}


def test_marketable_open_fills_in_the_first_minute():
    assert mods.resting_fill(signal(), minutes(), 15, .25) == START


def test_limit_waits_for_one_tick_of_trade_through():
    frame = minutes(overrides={n: {"open": 101.0, "high": 101.5, "low": 100.25} for n in range(5)} | {5: {"open": 101.0, "high": 101.5, "low": 100.0}})
    assert mods.resting_fill(signal(), frame, 15, .25) == START + pd.Timedelta(minutes=5)


def test_touching_the_limit_without_trading_through_does_not_fill():
    frame = minutes(overrides={n: {"open": 101.0, "high": 101.5, "low": 100.25} for n in range(30)})
    assert mods.resting_fill(signal(), frame, 15, .25) is None


def test_order_expires_after_one_entry_bar():
    frame = minutes(overrides={n: {"open": 101.0, "high": 101.5, "low": 100.5} for n in range(15)})
    assert mods.resting_fill(signal(), frame, 15, .25) is None


def test_short_limit_is_the_mirror():
    frame = minutes(overrides={n: {"open": 99.0, "high": 99.75, "low": 98.5} for n in range(3)} | {3: {"open": 99.0, "high": 100.0, "low": 98.5}})
    assert mods.resting_fill(signal(-1, 99.75), frame, 15, .25) == START + pd.Timedelta(minutes=3)


def test_stress_slippage_cannot_cancel_a_resting_fill(monkeypatch):
    captured = {}

    def frozen(product, config, sig, frame, qty, slip, pnl, floor, daily):
        captured["open"] = float(frame[frame.bar_start_et == START].iloc[0].open)
        return None, "stub"

    monkeypatch.setattr(execution, "execute", frozen)
    frame = minutes()
    frame.index = range(len(frame))
    with mods.resting_engine(.25):
        execution.execute("MNQ", {}, signal(limit=100.25), frame, 1, 3, 0, 0, 0)
    assert captured["open"] + .25 * 3 == pytest.approx(100.25)
    assert frame.iloc[0].open == 100.0
    with mods.resting_engine(.25):
        execution.execute("MNQ", {}, signal(limit=100.25), frame, 1, 1, 0, 0, 0)
    assert captured["open"] == 100.0


def test_engine_is_restored_after_the_resting_context():
    original = execution.execute
    with mods.resting_engine(.25):
        assert execution.execute is not original
    assert execution.execute is original


def test_scaled_signals_keep_m2k_prices_on_its_tick():
    day = "2025-05-09"
    bar = {"session_end_date": day, "selected_contract": "M2KM5", "bar_end_et": pd.Timestamp(f"{day} 10:00", tz="America/New_York"), "open": 2000.1, "high": 2000.6,
           "low": 1999.4, "close": 2000.4, "ema20": 1990.0, "support": 2000.0, "resistance": 2050.0, "structure_long": True, "structure_short": False, "trend": 1, "volume": 1000.}
    first = {**bar, "bar_end_et": pd.Timestamp(f"{day} 09:45", tz="America/New_York"), "low": 2001.0, "high": 2002.0, "open": 2001.5, "close": 2001.5}
    frame = pd.DataFrame([first, bar])
    opening = pd.DataFrame({"session_end_date": [day] * 15, "high": [2002.] * 15, "low": [1999.] * 15})
    config = {"id": "x", "family": "STRUCTURE_RECLAIM", "tf": 15, "exit": "2R", "reward_risk": 2, "htf": True}
    rows = mods.scaled_signals(config, opening, frame, {"evaluation_sessions": [day]}, .10)
    assert len(rows) == 1
    assert rows[0]["stop"] == pytest.approx(1999.3) and rows[0]["limit"] == pytest.approx(2000.5) and rows[0]["signal_close"] == pytest.approx(2000.4)
    assert research_signals.SIGNAL_VERSION == "signals_v2_window_only"


def test_holm_is_monotonic_and_capped():
    assert mods.holm([.01, .04, .03, .5]) == [.04, .09, .09, .5]
    assert mods.holm([.9, .9]) == [1.0, 1.0]


def test_paired_difference_flags_no_change():
    sessions = [{"session": f"d{n}", "net_pnl": 10.} for n in range(5)]
    assert mods.paired(sessions, sessions) == {"total_difference_usd": 0.0, "days_changed": 0, "sign_flip_p": 1.0, "bootstrap_95_total": [0.0, 0.0]}


def test_attribution_separates_selection_from_exits():
    before = [{"session": "a", "signal_time": "t1", "net_pnl": 10., "fees": 1.}, {"session": "b", "signal_time": "t2", "net_pnl": -5., "fees": 1.}]
    after = [{"session": "a", "signal_time": "t9", "signal_bar_end": "t1", "net_pnl": 25., "fees": 1.}, {"session": "c", "signal_time": "t3", "net_pnl": 7., "fees": 1.}]
    result = mods.attribute(before, after)
    assert result["shared_trades"] == 1 and result["exit_change_on_shared_usd"] == 15.0
    assert result["net_of_added_usd"] == 7.0 and result["net_of_removed_usd"] == -5.0


def test_every_comparison_has_a_registered_preset_and_the_count_is_bounded():
    planned = mods.planned_presets()
    assert len(planned) == 36 and len({c["id"] for c in planned}) == 36
    assert {c["market"] for c in planned if c["modification"].startswith("M3")} == {"M2K"}
    assert sum(c["modification"] != "BASELINE" for c in planned) == 30
