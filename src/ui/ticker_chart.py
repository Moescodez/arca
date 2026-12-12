"""TERMINAL-2 — Plotly chart panel for ticker research pages."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import pandas as pd

# Marker for tests — TradingView dark chart theme
PLOTLY_LIGHT_MARKER = "thesisiq-tv-chart"

_TV_FONT = dict(
    family="-apple-system, BlinkMacSystemFont, 'Segoe UI', system-ui, sans-serif",
    size=12,
    color="#787b86",
)
_TV_AXIS = dict(gridcolor="#363a45", linecolor="#363a45", zeroline=False)
_TV_LAYOUT = dict(
    template="plotly_dark",
    paper_bgcolor="rgba(0,0,0,0)",
    plot_bgcolor="#131722",
    font=_TV_FONT,
    margin=dict(l=48, r=72, t=12, b=28),
    xaxis_rangeslider_visible=False,
    showlegend=True,
    legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, font=dict(size=11, color="#787b86")),
)
_PLOTLY_CONFIG = {"displayModeBar": False, "responsive": True, "scrollZoom": False}


def plotly_light_layout(**overrides: Any) -> Dict[str, Any]:
    """Shared TradingView-dark chart layout tokens for tests and chart renderers."""
    layout = dict(_TV_LAYOUT)
    layout.update(overrides)
    return layout


def build_ticker_chart(
    ticker: str,
    *,
    timeframe: str = "1D",
    df: Optional[pd.DataFrame] = None,
    levels: Optional[Dict[str, Any]] = None,
    patterns: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build local source-aware chart HTML or fallback message."""
    sym = ticker.upper().strip()
    tf = timeframe.upper().strip() or "1D"
    levels = levels or {}
    patterns = patterns or []

    if df is None or df.empty:
        try:
            from src.data_fetchers.ohlcv_cache import fetch_with_cache

            interval = "1d" if tf in ("1D", "1W") else "45m"
            period = "6mo" if interval == "1d" else "60d"
            df, fetch_info = fetch_with_cache(sym, period, interval, prefer_cache=True)
            source = fetch_info.get("source") or "cache"
        except Exception as exc:
            return _fallback(sym, f"OHLCV fetch failed: {exc}", tf)
    else:
        source = "provided"

    if df is None or df.empty:
        return _fallback(sym, "Insufficient OHLCV rows for this timeframe", tf)

    try:
        html = _plotly_chart(sym, df, levels, patterns, tf)
        return {
            "ticker": sym,
            "timeframe": tf,
            "status": "ok",
            "chart_html": html,
            "source": source,
            "research_only": True,
            "note": "Local OHLCV chart — not TradingView",
            "refresh_command": f"python main.py chart-refresh --ticker {sym} --timeframe {tf}",
            "freshness_label": "Local cache",
        }
    except Exception as exc:
        return _fallback(sym, f"Chart render failed: {exc}", tf)


def _fallback(ticker: str, reason: str, timeframe: str = "1D") -> Dict[str, Any]:
    tf = timeframe.upper().strip() or "1D"
    cmd = f"python main.py chart-refresh --ticker {ticker} --timeframe {tf}"
    return {
        "ticker": ticker,
        "timeframe": tf,
        "status": "missing",
        "message": "Chart data not loaded",
        "reason": reason,
        "refresh_command": cmd,
        "research_only": True,
        "manual_refresh_required": True,
        "note": "Does not fabricate chart output",
    }


def _plotly_chart(
    ticker: str,
    df: pd.DataFrame,
    levels: Dict[str, Any],
    patterns: List[Dict[str, Any]],
    timeframe: str,
) -> str:
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    plot_df = df.tail(120).copy()
    plot_df.index = pd.to_datetime(plot_df.index)

    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.75, 0.25], vertical_spacing=0.04)

    fig.add_trace(
        go.Candlestick(
            x=plot_df.index,
            open=plot_df["Open"],
            high=plot_df["High"],
            low=plot_df["Low"],
            close=plot_df["Close"],
            name="OHLC",
            increasing_line_color="#089981",
            increasing_fillcolor="#089981",
            decreasing_line_color="#f23645",
            decreasing_fillcolor="#f23645",
        ),
        row=1,
        col=1,
    )

    if "Volume" in plot_df.columns:
        colors = ["#089981" if c >= o else "#f23645" for c, o in zip(plot_df["Close"], plot_df["Open"])]
        fig.add_trace(
            go.Bar(
                x=plot_df.index,
                y=plot_df["Volume"],
                marker_color=colors,
                name="Volume",
                opacity=0.35,
            ),
            row=2,
            col=1,
        )

    close = plot_df["Close"]
    for span, color in ((9, "#2962ff"), (20, "#5b9cf5"), (50, "#787b86")):
        if len(close) >= span:
            ema = close.ewm(span=span, adjust=False).mean()
            fig.add_trace(
                go.Scatter(x=plot_df.index, y=ema, name=f"EMA{span}", line=dict(width=1.2, color=color)),
                row=1,
                col=1,
            )

    shapes = []
    annotations = []

    def _hline(price: Optional[float], color: str, label: str):
        if price is None:
            return
        try:
            y = float(price)
        except (TypeError, ValueError):
            return
        shapes.append(
            dict(
                type="line",
                xref="paper",
                x0=0,
                x1=1,
                yref="y",
                y0=y,
                y1=y,
                line=dict(color=color, width=1, dash="dash"),
            )
        )
        annotations.append(
            dict(
                x=1,
                xref="paper",
                y=y,
                text=label,
                showarrow=False,
                xanchor="left",
                font=dict(size=10, color=color),
            )
        )

    _hline(levels.get("target"), "#089981", "Target")
    _hline(levels.get("invalidation"), "#f23645", "Invalidation")
    for s in levels.get("support") or []:
        _hline(s, "#2962ff", "Support")
    for r in levels.get("resistance") or []:
        _hline(r, "#ff9800", "Resistance")

    for p in patterns[:5]:
        inv = p.get("invalidation_level") or p.get("invalidation_candidate")
        conf = p.get("confirmation_level")
        tgt = p.get("measured_move_target") or p.get("target_candidate")
        pname = p.get("pattern_name") or p.get("pattern_type") or "pattern"
        if inv:
            _hline(inv, "#ff6961", f"{pname} inv")
        if conf:
            _hline(conf, "#30d158", f"{pname} conf")
        if tgt:
            _hline(tgt, "#64d2ff", f"{pname} tgt")

    fig.update_layout(
        **plotly_light_layout(
            height=420,
            shapes=shapes,
            annotations=annotations,
        )
    )
    fig.update_xaxes(**_TV_AXIS, showgrid=False, row=1, col=1)
    fig.update_xaxes(**_TV_AXIS, showgrid=True, row=2, col=1)
    fig.update_yaxes(**_TV_AXIS, showgrid=True, row=1, col=1)
    fig.update_yaxes(**_TV_AXIS, showgrid=False, row=2, col=1)

    html = fig.to_html(full_html=False, include_plotlyjs="cdn", config=_PLOTLY_CONFIG)
    return f'<!-- {PLOTLY_LIGHT_MARKER} -->\n{html}'
