"""Calendar, protected-window guard and batch verdict for the C1 earlier-window study, checked by hand."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import run_c1_earlier_window as e  # noqa: E402


def test_calendar_is_nyse_and_stays_clear_of_protected_dates():
    cal = e.calendar()
    # 95 weekdays from 2024-11-04 to 2025-03-14, 6 closures, 2 early closes.
    assert len(cal["scheduled"]) == 89 and len(cal["full"]) == 87
    assert len(cal["warmup"]) == 20 and len(cal["evaluation"]) == 67
    assert cal["warmup"][0] == "2024-11-04" and cal["evaluation"][-1] == "2025-03-14"
    assert "2025-01-09" not in cal["scheduled"] and "2024-11-29" in cal["scheduled"] and "2024-11-29" not in cal["full"]
    assert cal["full"][0] > e.RESERVED_MNQ_C1[1] and cal["full"][-1] < "2025-03-17"


def test_window_guard_flags_a_trade_outside_the_window():
    trade = {"session": "2025-03-17", "direction": 1, "entry_time": "x", "signal_time": "x", "entry": 100.01, "exit": 100.01, "quantity": 1, "gross_pnl": 0.0, "fees": .01, "net_pnl": -.01}
    found = e.window_problems([trade], {"x": {"open": 100.0}}, {"x": 101.0}, 10)
    assert found == ["2025-03-17: outside 2024-11-04 to 2025-03-14"]
    assert e.window_problems([{**trade, "session": "2025-01-02"}], {"x": {"open": 100.0}}, {"x": 101.0}, 10) == []


def card(market, net, plus2):
    return {"market": market, "statistics": {"net_usd": net}, "same_fill_cost": {"2": {"net_usd": plus2}}}


def test_batch_verdict_follows_the_fixed_rule():
    # Pooled net 4 x 100 - 2 x 50 = 300. Pooled at +2 bps 4 x 10 - 2 x 80 = -120, so not HOLDS.
    four_up = [card(m, 100.0, 10.0) for m in ("SPY", "QQQ", "IWM", "NVDA")] + [card("SMH", -50.0, -80.0), card("JPM", -50.0, -80.0)]
    v = e.batch_verdict(four_up)
    assert v["verdict"] == "MIXED" and v["pooled_net_usd"] == 300.0 and v["markets_positive"] == 4
    assert v["nvda_c1_category_after"] == "FURTHER_TESTING_JUSTIFIED"
    # +2 bps pooled 4 x 50 - 2 x 80 = 40.
    assert e.batch_verdict([card(m, 100.0, 50.0) for m in ("SPY", "QQQ", "IWM", "NVDA")] + [card("SMH", -50.0, -80.0), card("JPM", -50.0, -80.0)])["verdict"] == "HOLDS"
    # Three positive markets: pooled 3 x 100 - 3 x 10 = 270, but fewer than 4, so MIXED.
    three = [card(m, 100.0, 90.0) for m in ("SPY", "QQQ", "IWM")] + [card(m, -10.0, -20.0) for m in ("SMH", "NVDA", "JPM")]
    assert e.batch_verdict(three)["verdict"] == "MIXED" and e.batch_verdict(three)["nvda_c1_category_after"] == "EXPLORATORY_CANDIDATE"
    # Pooled exactly zero does not hold.
    assert e.batch_verdict([card("SPY", 50.0, 40.0), card("NVDA", -50.0, -60.0)])["verdict"] == "DOES_NOT_HOLD"
