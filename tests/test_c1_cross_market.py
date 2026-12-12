"""C1 cross-market classification, checked by hand. The fixed rule cannot be passed by P&L alone."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import run_c1_cross_market as c1  # noqa: E402


def stats(trades=100, net=1000.0, without_best=500.0):
    return {"trades": trades, "net_usd": net, "net_without_best_trade_usd": without_best}


def test_every_clause_of_the_rule_is_required():
    good = {"net_usd": 200.0}
    assert c1.classify(stats(), good, 5) == "CARRIES"
    assert c1.classify(stats(trades=29), good, 5) == "INSUFFICIENT_SAMPLE"
    assert c1.classify(stats(net=-1.0), good, 5) == "DOES_NOT_CARRY"
    assert c1.classify(stats(), {"net_usd": -1.0}, 5) == "DOES_NOT_CARRY"
    assert c1.classify(stats(without_best=-1.0), good, 5) == "DOES_NOT_CARRY"
    assert c1.classify(stats(), good, 2) == "DOES_NOT_CARRY"


def test_thirds_split_sessions_in_time_order():
    sessions = [{"session": f"d{i}"} for i in range(6)]
    trades = [{"session": "d0", "net_pnl": 1.0}, {"session": "d3", "net_pnl": 2.0}, {"session": "d5", "net_pnl": 4.0}]
    assert c1.thirds(trades, sessions) == [1.0, 2.0, 4.0]


def test_the_window_stops_before_reserved_dates():
    assert c1.pilot.END == "2026-01-02" and c1.pilot.START == "2025-03-17"
