"""Separate the things a single stress figure mixes: cost, order eligibility, fill probability, gap risk.

Pure functions over trade records and engine results. They read no market data and
place no order. Every figure stays a simulated development result.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime

import numpy as np

BOOTSTRAP_SEED = 20261102


def time_in_trade_minutes(trade):
    return (datetime.fromisoformat(trade["exit_time"]) - datetime.fromisoformat(trade["entry_time"])).total_seconds() / 60


def same_fill_cost(trades, extra_ticks_per_side, tick, point):
    """Cost alone: the identical fills, each paying more per side. Fill counts cannot change here."""
    extra = 2 * extra_ticks_per_side * tick * point
    return {"extra_ticks_per_side": extra_ticks_per_side, "fills": len(trades), "net_usd": float(sum(t["net_pnl"] - extra * t["quantity"] for t in trades))}


def same_fill_bps(trades, bps_per_side, point):
    """Same idea for equities, where friction scales with price."""
    cost = sum((t["entry"] + t["exit"]) * bps_per_side / 10000 * point * t["quantity"] for t in trades)
    return {"extra_bps_per_side": bps_per_side, "fills": len(trades), "net_usd": float(sum(t["net_pnl"] for t in trades) - cost), "added_cost_usd": float(cost)}


def eligibility_row(name, trades, decisions):
    """Which signals this order rule let trade. A change here is selection, not cost."""
    outcomes = Counter(str(d.get("disposition")) for d in decisions)
    return {"order_rule": name, "signals": len(decisions), "fills": len(trades), "fill_rate": len(trades) / len(decisions) if decisions else None,
            "net_usd": float(sum(t["net_pnl"] for t in trades)), "fills_on_sessions": sorted({t["session"] for t in trades}), "outcomes": dict(outcomes)}


def gap_risk(trades):
    """Planned risk and realised loss, side by side. The cap governs the first only."""
    rows = []
    for t in trades:
        loss = max(0.0, -t["net_pnl"])
        rows.append({"session": t["session"], "planned_usd": t["initial_risk_usd"], "realised_loss_usd": loss, "exit_reason": t["exit_reason"],
                     "over_plan_usd": max(0.0, loss - t["initial_risk_usd"])})
    over = [r for r in rows if r["over_plan_usd"] > 0.005]
    losses = [r["realised_loss_usd"] for r in rows if r["realised_loss_usd"] > 0]
    return {"trades": len(rows), "largest_planned_usd": max((r["planned_usd"] for r in rows), default=0.0), "largest_realised_loss_usd": max(losses, default=0.0),
            "mean_planned_usd": float(np.mean([r["planned_usd"] for r in rows])) if rows else None, "trades_over_plan": len(over),
            "total_over_plan_usd": float(sum(r["over_plan_usd"] for r in over)), "gap_exits": sum("GAP" in r["exit_reason"] for r in rows), "over_plan": over}


def max_drawdown(values):
    if not len(values):
        return 0.0
    curve = np.r_[0, np.cumsum(values)]
    return float(np.max(np.maximum.accumulate(curve) - curve))


def daily_net_interval(session_nets, draws=4000):
    """Bootstrap 95% interval on mean daily net, fixed seed. Does not correct for selection across trials."""
    daily = np.asarray(session_nets, dtype=float)
    if not len(daily) or not daily.any():
        return None
    samples = np.random.default_rng(BOOTSTRAP_SEED).choice(daily, size=(draws, len(daily)), replace=True).mean(axis=1)
    return [float(np.quantile(samples, .025)), float(np.quantile(samples, .975))]


def sign_flip_p(session_nets, draws=20000):
    """Two-sided sign-flip test of mean daily net against zero, fixed seed. Uncorrected for repeated trials."""
    daily = np.asarray(session_nets, dtype=float)
    active = daily[daily != 0]
    if not len(active):
        return None
    observed = abs(active.mean())
    flips = np.random.default_rng(BOOTSTRAP_SEED).choice([-1.0, 1.0], size=(draws, len(active)))
    return float((np.abs((flips * active).mean(axis=1)) >= observed - 1e-12).mean())


def trade_statistics(trades, sessions):
    """Every per-configuration figure the matrix reports, with costs split by source."""
    nets = [t["net_pnl"] for t in trades]
    wins = [n for n in nets if n > 0]
    losses = [n for n in nets if n <= 0]
    gross_loss = -sum(losses)
    best = max(nets) if nets else 0.0
    return {"trades": len(trades), "distinct_sessions": len({t["session"] for t in trades}), "evaluated_sessions": len(sessions),
            "gross_usd": float(sum(t["gross_pnl"] for t in trades)), "commission_usd": float(sum(t["fees"] for t in trades)),
            "slippage_usd": float(sum(t.get("entry_slippage_usd", 0) + t.get("exit_slippage_usd", 0) for t in trades)), "net_usd": float(sum(nets)),
            "win_rate": len(wins) / len(trades) if trades else None, "average_win_usd": float(np.mean(wins)) if wins else None, "average_loss_usd": float(np.mean(losses)) if losses else None,
            "profit_factor": float(sum(wins) / gross_loss) if gross_loss > 0 else None, "expectancy_usd": float(np.mean(nets)) if nets else None,
            "expectancy_r": float(np.mean([t["net_r"] for t in trades])) if trades else None, "max_drawdown_closed_usd": max_drawdown(nets),
            "mean_planned_risk_usd": float(np.mean([t["initial_risk_usd"] for t in trades])) if trades else None,
            "mean_minutes_in_trade": float(np.mean([time_in_trade_minutes(t) for t in trades])) if trades else None, "net_without_best_trade_usd": float(sum(nets) - best) if nets else 0.0,
            "long": {"trades": sum(t["direction"] == 1 for t in trades), "net_usd": float(sum(t["net_pnl"] for t in trades if t["direction"] == 1))},
            "short": {"trades": sum(t["direction"] == -1 for t in trades), "net_usd": float(sum(t["net_pnl"] for t in trades if t["direction"] == -1))},
            "exit_reasons": dict(Counter(t["exit_reason"] for t in trades)), "mean_daily_net_ci_95_usd": daily_net_interval([s["net_pnl"] for s in sessions]),
            "sign_flip_p_uncorrected": sign_flip_p([s["net_pnl"] for s in sessions])}
