"""Trading Intelligence V1 orchestration (research-only)."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import pandas as pd

from configs.settings import SOXL_TOP_10
from src.data_fetchers.ohlcv_cache import fetch_with_cache
from src.research.ticker_data import load_artifact

from .grading_engine import grade_trade, quality_grade_from_non_risk_scores
from .journal import append_scan_rows
from .models import TradingIntelligenceScanRow
from .ohlcv_utils import last_scalar, normalize_ohlcv, ohlcv_series
from .relative_strength_engine import compute_weighted_return, evaluate_relative_strength
from .risk_engine import evaluate_risk_management
from .trend_engine import evaluate_trend
from .volume_engine import evaluate_volume


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _extract_risk_levels(ticker: str, df: pd.DataFrame) -> tuple[Optional[float], Optional[float], Optional[float]]:
    df = normalize_ohlcv(df)
    close = ohlcv_series(df, "Close")
    high = ohlcv_series(df, "High")
    low = ohlcv_series(df, "Low")
    entry = last_scalar(close) if not close.empty else None
    rp = load_artifact(ticker, "risk_plan.json") or {}
    target = rp.get("target_price")
    stop = rp.get("invalidation_price") or rp.get("invalidation_level")
    if target is None and len(high) >= 20:
        target = float(high.tail(20).max())
    if stop is None and len(low) >= 20:
        stop = float(low.tail(20).min())
    try:
        return (
            float(entry) if entry is not None else None,
            float(stop) if stop is not None else None,
            float(target) if target is not None else None,
        )
    except (TypeError, ValueError):
        return entry, None, None


def run_trading_intelligence_scan(
    tickers: Optional[List[str]] = None,
    *,
    safe: bool = True,
    notes: str = "",
) -> Dict[str, Any]:
    watchlist = [t.upper() for t in (tickers or list(SOXL_TOP_10))]
    frames: Dict[str, pd.DataFrame] = {}
    fetch_meta: Dict[str, Dict[str, Any]] = {}
    skipped: List[Dict[str, str]] = []

    for sym in watchlist:
        df, info = fetch_with_cache(sym, "12mo", "1d", prefer_cache=safe)
        fetch_meta[sym] = info
        if df is None or df.empty:
            skipped.append({"ticker": sym, "reason": info.get("reason") or "missing_ohlcv"})
            continue
        frames[sym] = normalize_ohlcv(df)

    weighted_returns: Dict[str, float] = {}
    detailed_returns: Dict[str, Dict[str, Optional[float]]] = {}
    failed_returns: Dict[str, List[str]] = {}
    for sym, df in frames.items():
        close = ohlcv_series(df, "Close")
        weighted, ret_map, failed = compute_weighted_return(close)
        weighted_returns[sym] = weighted
        detailed_returns[sym] = ret_map
        failed_returns[sym] = failed

    rows: List[TradingIntelligenceScanRow] = []
    for sym, df in frames.items():
        trend = evaluate_trend(df, sym)
        volume = evaluate_volume(df, sym)
        rs = evaluate_relative_strength(sym, weighted_returns, detailed_returns, failed_by_ticker=failed_returns)

        quality_grade = quality_grade_from_non_risk_scores(
            trend_score=trend.trend_score,
            rs_score=rs.relative_strength_score,
            volume_score=volume.volume_score,
        )
        entry, stop, target = _extract_risk_levels(sym, df)
        risk = evaluate_risk_management(
            sym,
            entry=entry,
            stop=stop,
            target=target,
            quality_grade=quality_grade,
        )
        grade = grade_trade(sym, trend, rs, volume, risk)

        row = TradingIntelligenceScanRow(
            ticker=sym,
            timestamp=_utc_now(),
            trend=trend,
            relative_strength=rs,
            volume=volume,
            risk=risk,
            grade=grade,
            approved=risk.approved and grade.final_grade in ("A", "B"),
            rejection_reasons=list(risk.rejection_reasons),
            notes=notes,
            research_only=True,
        )
        rows.append(row)

    journal_path = append_scan_rows(rows, notes=notes) if rows else ""
    payload_rows = []
    for row in sorted(rows, key=lambda r: r.grade.final_score, reverse=True):
        payload_rows.append(
            {
                "ticker": row.ticker,
                "timestamp": row.timestamp,
                "trend": asdict(row.trend),
                "relative_strength": asdict(row.relative_strength),
                "volume": asdict(row.volume),
                "risk": asdict(row.risk),
                "grade": asdict(row.grade),
                "approved": row.approved,
                "rejection_reasons": row.rejection_reasons,
                "notes": row.notes,
                "research_only": True,
            }
        )

    return {
        "title": "Trading Intelligence V1 Scan",
        "generated_at": _utc_now(),
        "tickers_requested": watchlist,
        "rows": payload_rows,
        "approved_count": sum(1 for r in payload_rows if r.get("approved")),
        "skipped": skipped,
        "journal_path": journal_path,
        "research_only": True,
    }


def format_trading_intelligence_console(payload: Dict[str, Any]) -> str:
    lines = [
        f"📈 {payload.get('title')}",
        f"Tickers: {len(payload.get('tickers_requested') or [])} | Approved: {payload.get('approved_count')}",
        "",
    ]
    for row in payload.get("rows") or []:
        risk = row.get("risk") or {}
        grade = row.get("grade") or {}
        lines.append(
            f"  · {row.get('ticker')}: {grade.get('final_grade')} ({grade.get('final_score')}) "
            f"| trend={row.get('trend', {}).get('trend_score')} rs={row.get('relative_strength', {}).get('relative_strength_score')} "
            f"vol={row.get('volume', {}).get('volume_score')} risk={risk.get('risk_score')} rr={risk.get('rr_ratio')}"
        )
        if row.get("rejection_reasons"):
            lines.append(f"    rejection: {', '.join(row.get('rejection_reasons'))}")
    if payload.get("skipped"):
        lines.append("")
        lines.append("Skipped:")
        for row in payload.get("skipped")[:10]:
            lines.append(f"  - {row.get('ticker')}: {row.get('reason')}")
    if payload.get("journal_path"):
        lines.append("")
        lines.append(f"Journal: {payload.get('journal_path')}")
    return "\n".join(lines)
