"""Research risk scenario v1: sizing, re-sizing and account fit on synthetic trades."""
from __future__ import annotations

from src.research import risk_scenarios as rs

P = rs.load_policy()
MNQ, MGC = P["products"]["MNQ"], P["products"]["MGC"]


def test_policy_keeps_the_frozen_rules_out_of_scope():
    assert P["primary_usd"] == 400 and P["scenarios_usd"] == [250, 400, 500, 1000] and P["id"].endswith("v3")
    assert "MNQ-C1's frozen $250" in P["not_changed"] and P["products"]["MNQ"]["mini_round_trip_fee"] is None


def test_sizing_uses_planned_risk_and_never_exceeds_the_budget():
    z = rs.size(80, MNQ, 1000, 2)                        # 20-point stop: (80 + 2) x $0.50 + $1.22 = $42.22 a micro
    assert z["micro_equivalent"] == 23 and z["planned_risk"] <= 1000 and z["minis"] == 0
    assert rs.size(2000, MNQ, 250, 2)["micro_equivalent"] == 0          # a 500-point stop is not executable at $250
    g = rs.size(20, MGC, 1000, 2)                        # 2-point gold stop: $23.92 a micro; GC fees free budget
    assert g["minis"] >= 4 and g["planned_risk"] <= 1000 and g["micro_equivalent"] >= rs.size(20, {**MGC, "mini_round_trip_fee": None}, 1000, 2)["micro_equivalent"]


def test_resize_and_summary_report_streaks_drawdown_and_fit():
    trades = [{"session": f"2021-01-{d:02d}", "entry_ms": d, "dir": 1, "entry_px": 100.0, "stop_px": 90.0,
               "exit_px": x, "prior5": 5000} for d, x in zip(range(4, 14), [110, 90, 90, 90, 115, 90, 120, 95, 100, 105])]
    rows = rs.resize(trades, MNQ, 1000)
    q = rows[0]["contracts"]                             # 10-point stop: (40 + 2) x 0.5 + 1.22 = $22.22 -> 45
    assert q == 45 and all(r["contracts"] == q for r in rows)
    assert abs(rows[1]["net"] - (-10 * 2 * q - 1.22 * q)) < 1e-9
    m = rs.summarize(rows, 1000, years=1.0, symbol="MNQ")
    assert m["worst_losing_streak_trades"] == 3 and m["max_drawdown_usd"] > 2000
    assert not m["funded_account_fit"]["50K"]["fits"] and "drawdown >= MLL" in m["funded_account_fit"]["50K"]["reasons"]
    assert m["stress_net_usd"] < m["net_usd"] < m["gross_usd"] and m["liquidity_breaches"] == (0, 10)
