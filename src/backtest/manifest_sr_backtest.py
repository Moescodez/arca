"""Manifest Support & Resistance strategy backtest — research-only."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.data_fetchers.yahoo_fetcher import YahooDataFetcher
from src.research.ticker_orchestrator import (
    _support_resistance_levels,
    compute_volume_delta_proxy,
)

BARS = 250
SUPPORT_TOLERANCE_PCT = 1.5
MIN_BUYER_RATIO_PCT = 55.0
TRAILING_STOP_PCT = 10.0
SR_LOOKBACK_DAILY = 50
SR_LOOKBACK_WEEKLY = 52


@dataclass
class ManifestSrTrade:
    entry_date: str
    entry_price: float
    exit_date: str
    exit_price: float
    exit_reason: str
    pnl_pct: float
    signal_date: str = ""
    cost_pct: float = 0.0


def _nearest_support(levels: List[float], close: float) -> Optional[float]:
    below = [float(l) for l in levels if l is not None and float(l) <= close * (1 + SUPPORT_TOLERANCE_PCT / 100)]
    if not below:
        return None
    return max(below)


def _nearest_resistance(levels: List[float], close: float) -> Optional[float]:
    above = [float(l) for l in levels if l is not None and float(l) >= close]
    return min(above) if above else None


def _within_support_tolerance(close: float, support: float) -> bool:
    if support <= 0:
        return False
    return abs(close - support) / support * 100.0 <= SUPPORT_TOLERANCE_PCT


def _rolling_sr(
    high: np.ndarray, low: np.ndarray, end_idx: int, lookback: int
) -> Tuple[List[float], List[float]]:
    start = max(0, end_idx - lookback + 1)
    return _support_resistance_levels(high[start : end_idx + 1], low[start : end_idx + 1], lookback)


def _weekly_levels_at_date(weekly_df: pd.DataFrame, as_of: pd.Timestamp) -> Tuple[List[float], List[float]]:
    if weekly_df.empty:
        return [], []
    # Monday-labelled vendor bars are only knowable after that week's close.
    completion = pd.DatetimeIndex([d + pd.Timedelta(days=4-d.weekday()) if d.weekday() == 0 else d
                                   for d in weekly_df.index])
    subset = weekly_df[completion <= as_of]
    if len(subset) < 5:
        return [], []
    high = subset["High"].astype(float).values
    low = subset["Low"].astype(float).values
    lb = min(SR_LOOKBACK_WEEKLY, len(subset))
    return _support_resistance_levels(high, low, lb)


def _simulate_manifest_sr(
    daily_df: pd.DataFrame, weekly_df: Optional[pd.DataFrame] = None,
    *, cost_bps_per_side: float = 10.0,
) -> Tuple[List[ManifestSrTrade], Dict[str, Any]]:
    from src.backtest.execution import validate_ohlcv, net_pnl, data_fingerprint

    try:
        df = validate_ohlcv(daily_df)
    except ValueError as exc:
        return [], {"error": str(exc), "bars": 0}
    if len(df) < 201:
        return [], {"error": "insufficient_bars_for_sma200", "bars": len(df)}
    # Provider weekly bars may be stamped at Monday while containing Friday data.
    # Build our own Friday-labelled bars and only read completed periods.
    weekly = df.resample("W-FRI", label="right", closed="right").agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    ).dropna()
    high, low, close = (df[c].to_numpy(float) for c in ("High", "Low", "Close"))
    sma50 = df.Close.rolling(50).mean()
    sma200 = df.Close.rolling(200).mean()
    trades, curve = [], []
    pending = position = None
    equity = peak = 1.0
    max_dd = 0.0
    skipped = 0
    fee = cost_bps_per_side / 10000
    start = max(200, len(df)-BARS)
    for i in range(start, len(df)):
        bar = df.iloc[i]
        stamp = str(df.index[i])
        if pending:
            entry = float(bar.Open)
            stop, target = pending["stop"], pending["target"]
            if stop < entry < target and (target-entry)/(entry-stop) >= 2.0:
                position = {"entry": entry, "stop": stop, "target": target,
                            "entry_idx": i, "signal_idx": pending["signal_idx"], "peak": entry}
            else:
                skipped += 1
            pending = None
        if position:
            op, hi, lo = float(bar.Open), float(bar.High), float(bar.Low)
            stop, target = position["stop"], position["target"]
            exit_price = reason = None
            if op <= stop:
                exit_price, reason = op, "gap_stop"
            elif op >= target:
                exit_price, reason = target, "target_conservative_gap"
            elif lo <= stop:
                exit_price, reason = stop, "stop_or_trailing_stop"
            elif hi >= target:
                exit_price, reason = target, "resistance_target"
            elif i == len(df)-1:
                exit_price, reason = float(bar.Close), "end_of_data"
            if exit_price is not None:
                net, gross, cost = net_pnl(position["entry"], exit_price, "bullish", cost_bps_per_side)
                ret = net / (position["entry"]*(1+fee))
                trades.append(ManifestSrTrade(
                    entry_date=str(df.index[position["entry_idx"]]), entry_price=position["entry"],
                    exit_date=stamp, exit_price=float(exit_price), exit_reason=reason, pnl_pct=ret*100,
                    signal_date=str(df.index[position["signal_idx"]]), cost_pct=cost/position["entry"]*100))
                equity *= 1+ret
                position = None
            else:
                # Today's high becomes a trailing input for TOMORROW, never before today's low.
                position["peak"] = max(position["peak"], hi)
                if position["peak"] >= position["entry"]*1.10:
                    position["stop"] = max(stop, position["entry"]*(1+fee)/(1-fee),
                                           position["peak"]*(1-TRAILING_STOP_PCT/100))
        marked = equity if position is None else equity*float(bar.Close)*(1-fee)/(position["entry"]*(1+fee))
        peak = max(peak, marked)
        max_dd = min(max_dd, marked/peak-1)
        curve.append({"date": stamp, "equity": marked})
        if position or i == len(df)-1:
            continue
        if not (float(sma50.iloc[i]) > float(sma200.iloc[i]) and float(bar.Close) > float(sma200.iloc[i])):
            continue
        volume = compute_volume_delta_proxy(float(bar.High), float(bar.Low), float(bar.Close), float(bar.Volume))
        avg_vol = float(df.Volume.iloc[i-20:i].mean())
        if float(volume.get("buyer_ratio_pct") or 0) <= MIN_BUYER_RATIO_PCT or not avg_vol or float(bar.Volume)/avg_vol < 1.05:
            continue
        daily_sup, daily_res = _rolling_sr(high, low, i, SR_LOOKBACK_DAILY)
        w_sup, w_res = _weekly_levels_at_date(weekly, df.index[i])
        supports = [v for v in daily_sup+w_sup if v <= float(bar.Close) and _within_support_tolerance(float(bar.Close), v)]
        if not supports:
            continue
        stop = min(max(supports)*.995, float(bar.Close)*.995)
        target = _nearest_resistance(sorted(set(daily_res+w_res)), float(bar.Close))
        if target is not None and (target-float(bar.Close))/(float(bar.Close)-stop) >= 2.0:
            pending = {"signal_idx": i, "stop": stop, "target": target}
    return trades, {"bars": len(df)-start, "warmup_bars": start, "equity_curve": curve,
                    "max_drawdown_pct": abs(max_dd)*100, "data_hash": data_fingerprint(df),
                    "entry_gaps_rejected": skipped, "weekly_source": "derived_completed_daily_periods",
                    "benchmark_return_pct": (float(df.Close.iloc[-1])/float(df.Open.iloc[start])-1)*100}


def _compute_metrics(trades: List[ManifestSrTrade]) -> Dict[str, Any]:
    if not trades:
        return {
            "total_trades": 0,
            "win_rate": None,
            "max_drawdown_pct": 0.0,
            "profit_factor": None,
            "profit_factor_status": "no_trades",
            "drawdown_basis": "closed_trades_only",
        }

    wins = [t for t in trades if t.pnl_pct > 0]
    losses = [t for t in trades if t.pnl_pct < 0]
    gross_profit = sum(t.pnl_pct for t in wins)
    gross_loss = abs(sum(t.pnl_pct for t in losses))

    equity = 100.0
    peak = 100.0
    max_dd = 0.0
    for t in trades:
        equity *= 1 + t.pnl_pct / 100.0
        peak = max(peak, equity)
        dd = (peak - equity) / peak * 100.0 if peak > 0 else 0.0
        max_dd = max(max_dd, dd)

    return {
        "total_trades": len(trades),
        "win_rate": round(100.0 * len(wins) / len(trades), 2),
        "max_drawdown_pct": round(max_dd, 2),
        "profit_factor": round(gross_profit / gross_loss, 2) if gross_loss > 0 else None,
        "profit_factor_status": "defined" if gross_loss > 0 else "no_losing_trades",
        "drawdown_basis": "closed_trades_only",
    }


def run_manifest_sr_backtest(
    ticker: str,
    *,
    daily_df: Optional[pd.DataFrame] = None,
    weekly_df: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    """Run manifest S/R backtest on last 250 daily bars (mock-safe when dfs provided)."""
    sym = str(ticker or "").strip().upper()
    if daily_df is None:
        fetcher = YahooDataFetcher(cache_ttl=60)
        meta = fetcher.get_data_with_meta(sym, period="2y", interval="1d")
        daily_df = meta.dataframe
    trades, meta = _simulate_manifest_sr(daily_df, weekly_df)
    if meta.get("error"):
        return {
            "ticker": sym,
            "strategy": "manifest-s-r",
            "status": "error",
            "message": meta.get("error"),
            "metrics": _compute_metrics([]),
            "trades": [],
        }

    metrics = _compute_metrics(trades)
    metrics["closed_trade_drawdown_pct"] = metrics["max_drawdown_pct"]
    metrics["max_drawdown_pct"] = round(meta["max_drawdown_pct"], 4)
    metrics["drawdown_basis"] = "daily_close_mark_to_market"
    metrics["benchmark_return_pct"] = meta["benchmark_return_pct"]
    return {
        "ticker": sym,
        "strategy": "manifest-s-r",
        "status": "ok",
        "metrics": metrics,
        "trades": [t.__dict__ for t in trades],
        "bars_analyzed": meta.get("bars"),
        "validation_status": "causal_costed_research_replay_not_independent_validation",
        "execution_contract": {"entry": "next_open", "same_bar_conflict": "stop_first",
                               "cost_bps_per_side": 10.0, "trailing_activation_pct": 10.0,
                               "trend": "SMA50 > SMA200 and close > SMA200", "minimum_rr": 2.0},
        "data_hash": meta["data_hash"], "equity_curve": meta["equity_curve"],
        "weekly_source": meta["weekly_source"], "warmup_bars": meta["warmup_bars"],
        "limitations": [
            "Daily OHLC cannot resolve intrabar ordering; stop first is conservative.",
            "Weekly levels derive from completed daily periods, not provider Monday-labelled bars.",
            "Costs/slippage are assumed at 10 bps per side; no observed historical fills or option chains.",
            "SMA alignment and minimum R/R are enforced; the 250-bar evaluation may have a small sample.",
            "Not approved for customer-facing performance claims.",
        ],
    }


def format_manifest_sr_console(payload: Dict[str, Any]) -> str:
    sym = payload.get("ticker") or "TICKER"
    metrics = payload.get("metrics") or {}
    if payload.get("status") == "error":
        return f"❌ Manifest S/R backtest — {sym}: {payload.get('message')}"

    pf = metrics.get("profit_factor")
    pf_text = str(pf) if pf is not None else f"N/A ({metrics.get('profit_factor_status', 'undefined')})"
    win_rate = metrics.get("win_rate")
    win_text = f"{win_rate}%" if win_rate is not None else "N/A (no trades)"
    lines = [
        f"📊 Manifest S/R Backtest — {sym}",
        f"   Total Trades:    {metrics.get('total_trades', 0)}",
        f"   Win Rate:        {win_text}",
        f"   Max Drawdown:    {metrics.get('max_drawdown_pct', 0)}% ({metrics.get('drawdown_basis', 'unspecified').replace('_', ' ')})",
        f"   Profit Factor:   {pf_text}",
        "   ⚠️ Unvalidated research prototype — not for performance marketing.",
    ]
    return "\n".join(lines)
