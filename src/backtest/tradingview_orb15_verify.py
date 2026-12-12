"""Independent arithmetic checks for native TradingView ORB15 trade exports."""

from __future__ import annotations

import csv
from pathlib import Path


def verify_export(path: str | Path) -> dict[str, float | int]:
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        rows = [row for row in csv.DictReader(handle) if row["Type"].startswith("Exit")]
    pnl = [float(row["Net PnL USD"]) for row in rows]
    gross_profit = sum(value for value in pnl if value > 0)
    gross_loss = -sum(value for value in pnl if value < 0)
    cumulative, peak, max_drawdown = 0.0, 0.0, 0.0
    loss_streak = max_loss_streak = 0
    for value in pnl:
        cumulative += value
        peak = max(peak, cumulative)
        max_drawdown = max(max_drawdown, peak - cumulative)
        loss_streak = loss_streak + 1 if value < 0 else 0
        max_loss_streak = max(max_loss_streak, loss_streak)
    return {
        "trades": len(rows),
        "winners": sum(value > 0 for value in pnl),
        "win_rate_pct": 100 * sum(value > 0 for value in pnl) / len(pnl) if pnl else 0.0,
        "net_pnl_usd": sum(pnl),
        "gross_profit_usd": gross_profit,
        "gross_loss_usd": gross_loss,
        "profit_factor": gross_profit / gross_loss if gross_loss else 0.0,
        "expectancy_usd": sum(pnl) / len(pnl) if pnl else 0.0,
        "max_closed_trade_drawdown_usd": max_drawdown,
        "largest_winner_usd": max(pnl, default=0.0),
        "largest_loser_usd": min(pnl, default=0.0),
        "max_consecutive_losses": max_loss_streak,
        "average_duration_bars": sum(int(row["Duration (bars)"]) for row in rows) / len(rows) if rows else 0.0,
        "commission_usd": sum(float(row["Commission USD"]) for row in rows),
    }


if __name__ == "__main__":
    import json
    import sys
    for source in sys.argv[1:]:
        print(json.dumps({"source": source, **verify_export(source)}, sort_keys=True))

