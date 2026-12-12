"""Chronological evidence checks for a fixed, costed pattern policy."""
from __future__ import annotations

import math
from dataclasses import asdict

import numpy as np
import pandas as pd

from src.backtest.execution import METHOD_VERSION, data_fingerprint, net_pnl


def trade_metrics(trades):
    if not trades:
        return {"sample_size": 0, "win_rate": None, "expectancy_r": None,
                "profit_factor": None, "net_return_pct": None, "closed_trade_drawdown_pct": None,
                "expectancy_ci95": None}
    rr = np.array([t.rr_realized for t in trades], dtype=float)
    returns = np.array([t.return_pct for t in trades], dtype=float)
    equity = np.r_[1.0, np.cumprod(1 + returns / 100)]
    peaks = np.maximum.accumulate(equity)
    loss = abs(float(rr[rr < 0].sum()))
    # Moving blocks preserve some serial dependence; seed makes replay reproducible.
    ci = None
    if len(rr) >= 5:
        rng = np.random.default_rng(42)
        block = max(2, int(math.sqrt(len(rr))))
        draws = []
        for _ in range(1000):
            starts = rng.integers(0, len(rr), math.ceil(len(rr) / block))
            ids = np.concatenate([(s + np.arange(block)) % len(rr) for s in starts])[:len(rr)]
            draws.append(float(rr[ids].mean()))
        ci = [round(float(x), 4) for x in np.percentile(draws, [2.5, 97.5])]
    return {"sample_size": len(trades), "win_rate": round(float((rr > 0).mean()), 4),
            "expectancy_r": round(float(rr.mean()), 4),
            "profit_factor": round(float(rr[rr > 0].sum()) / loss, 4) if loss else None,
            "profit_factor_status": "defined" if loss else "no_losing_trades",
            "net_return_pct": round(float((equity[-1]-1)*100), 4),
            "closed_trade_drawdown_pct": round(float((equity/peaks-1).min()*100), 4),
            "expectancy_ci95": ci, "ci_method": "circular_moving_block_bootstrap_seed42_1000",
            "drawdown_basis": "closed trades only; not intratrade equity"}


def validate_pattern_evidence(trades, frame, config):
    valid = [t for t in trades if t.valid_for_summary]
    start = max(config.lookback_bars, 30)
    n = len(frame) - start
    if n < 90:
        return {"methodology_version": METHOD_VERSION, "validation_status": "insufficient_history",
                "promotion_eligible": False, "dependability_label": "INSUFFICIENT",
                "windows": {}, "sample_size": len(valid), "overall": trade_metrics(valid)}
    b1, b2 = start + int(n*.4), start + int(n*.7)
    embargo = config.max_hold_bars
    bounds = {"development": (start, b1-embargo-1), "validation": (b1, b2-embargo-1),
              "holdout": (b2, len(frame)-1)}
    windows = {}
    selected = {}
    for name, (lo, hi) in bounds.items():
        first, last = pd.to_datetime(frame.index[lo], utc=True), pd.to_datetime(frame.index[hi], utc=True)
        rows = [t for t in valid if pd.to_datetime(t.entry_date, utc=True) >= first
                and pd.to_datetime(t.exit_date, utc=True) <= last]
        selected[name] = rows
        windows[name] = {"start": first.isoformat(), "end": last.isoformat(), **trade_metrics(rows)}
    holdout = windows["holdout"]
    stress = []
    for bps in (0.0, config.cost_bps_per_side, max(25.0, config.cost_bps_per_side*2)):
        rr = [net_pnl(t.entry_price, t.exit_price, t.direction, bps)[0] / abs(t.entry_price-t.stop_price)
              for t in selected["holdout"]]
        stress.append({"cost_bps_per_side": bps, "expectancy_r": round(float(np.mean(rr)), 4) if rr else None})
    checks = {"next_open_entry": config.entry_rule == "next_open",
              "nonoverlapping_positions": not config.allow_overlapping_trades,
              "total_sample": len(valid) >= 30, "holdout_sample": holdout["sample_size"] >= 15,
              "positive_holdout_expectancy": (holdout["expectancy_r"] or 0) > 0,
              "holdout_ci_above_zero": bool(holdout["expectancy_ci95"] and holdout["expectancy_ci95"][0] > 0),
              "cost_stress_positive": stress[-1]["expectancy_r"] is not None and stress[-1]["expectancy_r"] > 0,
              "validation_positive": (windows["validation"]["expectancy_r"] or 0) > 0,
              "short_costs_complete": not any(t.direction == "bearish" for t in selected["holdout"])}
    eligible = all(checks.values())
    label = "DEVELOPING" if eligible else "INSUFFICIENT" if not checks["total_sample"] or not checks["holdout_sample"] else "WEAK"
    return {"methodology_version": METHOD_VERSION, "validation_status": "passed" if eligible else "needs_more_evidence",
            "promotion_eligible": eligible, "dependability_label": label, "checks": checks,
            "windows": windows, "overall": trade_metrics(valid), "sample_size": len(valid),
            "purge_bars": embargo, "cost_sensitivity": stress,
            "data_hash": data_fingerprint(frame), "configuration": asdict(config),
            "benchmark_buy_hold_pct": round((float(frame.Close.iloc[-1])/float(frame.Close.iloc[b2])-1)*100, 4),
            "benchmark_scope": "Holdout underlying buy-and-hold; strategy closed-trade returns may have different exposure.",
            "limitations": ["Fixed-policy chronological replay; no model fitting or independent prospective validation.",
                            "Costs are assumptions, not observed historical spreads or fills.",
                            "Short borrow, dividends and locating are not modeled; short evidence cannot pass promotion.",
                            "Underlying stocks/ETFs only; no historical option-contract performance.",
                            "Selected watchlist has survivorship/selection bias; no full delisted-universe correction.",
                            "Daily OHLC cannot establish intraday order; ambiguous bars use stop first."]}
