"""Mini sparklines for screener rows — SVG from cached OHLCV (no fabricated bars)."""

from __future__ import annotations

import html
from typing import Any, List, Optional

import pandas as pd

DEFAULT_POINTS = 30
SPARKLINE_WIDTH = 88
SPARKLINE_HEIGHT = 28


def load_sparkline_closes(ticker: str, *, points: int = DEFAULT_POINTS) -> Optional[List[float]]:
    """Last N daily closes from OHLCV disk cache; None if unavailable."""
    sym = (ticker or "").strip().upper()
    if sym.startswith("$"):
        sym = sym[1:]
    if not sym:
        return None
    try:
        from src.data_fetchers.ohlcv_cache import read_cache

        for period in ("6mo", "1y", "2y"):
            df, _meta = read_cache(sym, period, "1d")
            if df is not None and not df.empty and "Close" in df.columns:
                closes = [float(x) for x in df["Close"].dropna().tail(points).tolist()]
                return closes if len(closes) >= 2 else None
    except Exception:
        return None
    return None


def _normalize_closes(closes: List[float]) -> List[float]:
    lo = min(closes)
    hi = max(closes)
    span = hi - lo
    if span <= 0:
        return [0.5] * len(closes)
    return [(c - lo) / span for c in closes]


def sparkline_color(closes: List[float], daily_change_pct: Optional[float] = None) -> str:
    if daily_change_pct is not None:
        try:
            chg = float(daily_change_pct)
            if chg > 0.001:
                return "#089981"
            if chg < -0.001:
                return "#f23645"
        except (TypeError, ValueError):
            pass
    if len(closes) >= 2 and closes[-1] >= closes[0]:
        return "#089981"
    return "#f23645"


def sparkline_svg(
    closes: List[float],
    *,
    width: int = SPARKLINE_WIDTH,
    height: int = SPARKLINE_HEIGHT,
    color: Optional[str] = None,
    fill: bool = True,
) -> str:
    """TradingView-style area sparkline as inline SVG."""
    if not closes or len(closes) < 2:
        return (
            f'<svg class="sparkline sparkline-empty" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" aria-hidden="true">'
            f'<line x1="4" y1="{height // 2}" x2="{width - 4}" y2="{height // 2}" '
            f'stroke="#e0e3eb" stroke-width="1"/></svg>'
        )
    norm = _normalize_closes(closes)
    pad_x, pad_y = 2, 2
    inner_w = max(1, width - pad_x * 2)
    inner_h = max(1, height - pad_y * 2)
    stroke = color or sparkline_color(closes)
    pts: List[str] = []
    for i, y in enumerate(norm):
        x = pad_x + (i / (len(norm) - 1)) * inner_w
        py = pad_y + (1 - y) * inner_h
        pts.append(f"{x:.1f},{py:.1f}")
    polyline = " ".join(pts)
    area = f"{pad_x},{height - pad_y} " + polyline + f" {pad_x + inner_w},{height - pad_y}"
    fill_opacity = "0.18" if fill else "0"
    return (
        f'<svg class="sparkline" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" aria-hidden="true">'
        f'<polygon points="{area}" fill="{stroke}" fill-opacity="{fill_opacity}"/>'
        f'<polyline points="{polyline}" fill="none" stroke="{stroke}" '
        f'stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"/></svg>'
    )


def sparkline_html(
    ticker: str,
    *,
    closes: Optional[List[float]] = None,
    daily_change_pct: Optional[float] = None,
) -> str:
    series = closes if closes is not None else load_sparkline_closes(ticker)
    if not series:
        return sparkline_svg([])
    color = sparkline_color(series, daily_change_pct)
    return sparkline_svg(series, color=color)


def sparkline_api_payload(ticker: str) -> dict[str, Any]:
    closes = load_sparkline_closes(ticker)
    return {
        "ticker": (ticker or "").upper().strip(),
        "closes": closes or [],
        "available": bool(closes and len(closes) >= 2),
    }
