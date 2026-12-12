"""Classification, D1 exposure and ledger arithmetic for the families batch, checked by hand."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import run_cross_market_families as f  # noqa: E402


def stats(trades=100, net=1000.0, without_best=500.0):
    return {"trades": trades, "net_usd": net, "net_without_best_trade_usd": without_best}


@pytest.mark.parametrize("s,same,months,expected", [
    (stats(), 100.0, 5, "FURTHER_TESTING_JUSTIFIED"),
    (stats(trades=50), 100.0, 3, "FURTHER_TESTING_JUSTIFIED"),
    (stats(trades=49), 100.0, 5, "EXPLORATORY_CANDIDATE"),
    (stats(), -1.0, 5, "EXPLORATORY_CANDIDATE"),
    (stats(), 100.0, 2, "EXPLORATORY_CANDIDATE"),
    (stats(net=-1.0), 100.0, 5, "FAILED_ECONOMIC_HYPOTHESIS"),
    (stats(without_best=-1.0), 100.0, 5, "FAILED_ECONOMIC_HYPOTHESIS"),
    (stats(trades=29, net=9999.0), 9999.0, 9, "INSUFFICIENT_SAMPLE"),
])
def test_categories_are_fixed_and_cannot_be_reached_by_one_figure(s, same, months, expected):
    assert f.classify(s, {"net_usd": same}, months) == expected


def trade(direction=1, entry=100.0, target=102.0, stop=99.0, exit_=98.99, qty=100, ambiguous=1, exit_time="t"):
    gross = direction * (exit_ - entry) * qty
    return {"session": "2025-05-01", "direction": direction, "entry": entry, "target": target, "initial_stop": stop, "exit": exit_, "quantity": qty, "fees": qty * .01, "gross_pnl": gross, "net_pnl": gross - qty * .01, "ambiguous_stop_target": ambiguous, "exit_time": exit_time}


def test_d1_is_only_a_minute_that_opened_through_the_target():
    # Booked: long 100 at 100.00, out at 98.99. Gross -$101, fees $1, net -$102. If the target came first: +$200 - $1 = +$199. Gain $301.
    bars = {"a": {"open": 102.01}, "b": {"open": 101.0}}
    d1 = f.d1_exposure([trade(exit_time="a")], bars, .01)
    assert d1["d1_trades"] == 1 and d1["unresolved_trades"] == 0
    assert d1["net_booked_usd"] == pytest.approx(-102.0) and d1["net_with_d1_corrected_usd"] == pytest.approx(199.0)
    # Opened inside the bracket: bars cannot settle it, so it is not corrected, only bounded.
    other = f.d1_exposure([trade(exit_time="b")], bars, .01)
    assert other["d1_trades"] == 0 and other["unresolved_trades"] == 1
    assert other["net_with_d1_corrected_usd"] == pytest.approx(-102.0) and other["net_if_all_ambiguous_favour_target_usd"] == pytest.approx(199.0)
    # Open exactly at the target has not traded through it.
    assert f.d1_exposure([trade(exit_time="c")], {"c": {"open": 102.0}}, .01)["d1_trades"] == 0


def test_ledger_arithmetic_catches_each_error():
    good = {**trade(ambiguous=0), "session": "2025-05-01", "entry_time": "e", "signal_time": "e", "entry": 100.01, "exit": 99.0}
    good["gross_pnl"] = (99.0 - 100.01) * 100
    good["net_pnl"] = good["gross_pnl"] - 1.0
    bars = {"e": {"open": 100.0}}
    assert f.ledger_problems([good], bars, {"e": 100.5}, .01, 200) == []
    assert "not the open" in f.ledger_problems([{**good, "entry": 100.5}], bars, {"e": 101.0}, .01, 200)[0]
    assert "beyond the limit" in f.ledger_problems([good], bars, {"e": 100.0}, .01, 200)[0]
    assert "outside the cap" in f.ledger_problems([good], bars, {"e": 100.5}, .01, 50)[0]
    assert "arithmetic" in f.ledger_problems([{**good, "net_pnl": 0.0}], bars, {"e": 100.5}, .01, 200)[0]
    assert "window" in f.ledger_problems([{**good, "session": "2026-02-01"}], bars, {"e": 100.5}, .01, 200)[0]


def test_budget_is_exactly_fifteen_new_and_three_reused():
    rows = f.configurations(list(f.MARKETS))
    assert len(rows) == 15 and not [r for r in rows if r["setup"] == "C1" and r["ticker"] in f.REUSED]
    assert len([r for r in rows if r["setup"] == "C1"]) == 3 and len(f.REUSED) == 3
