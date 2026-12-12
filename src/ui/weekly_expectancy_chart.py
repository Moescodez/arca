"""Weekly expectancy scenario chart — iOS light Plotly panel."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.ui.ticker_chart import PLOTLY_LIGHT_MARKER, plotly_light_layout

_IOS = {
    "hist": "#aeaeb2",
    "base": "#0071e3",
    "bull": "#34c759",
    "bear": "#ff3b30",
    "target": "#5856d6",
    "invalidation": "#ff9500",
    "grid": "#f2f2f7",
    "axis": "#d1d1d6",
    "muted": "#86868b",
    "text": "#1d1d1f",
    "band": "rgba(0, 113, 227, 0.08)",
    "band_edge": "rgba(52, 199, 89, 0.05)",
}


def build_weekly_expectancy_chart(
    ticker: str,
    expectancy: Dict[str, Any],
    *,
    df: Optional[pd.DataFrame] = None,
    height: int = 360,
) -> Dict[str, Any]:
    """Render forward scenario band chart or structured fallback."""
    sym = ticker.upper().strip()
    scenario = expectancy.get("scenario") or {}
    paths: List[Dict[str, Any]] = scenario.get("paths") or []
    price = expectancy.get("current_price")

    if not price or not paths:
        return {
            "ticker": sym,
            "status": "missing",
            "message": "Weekly scenario requires price and volatility inputs",
            "reason": expectancy.get("supervisor", {}).get("missing_inputs") or ["insufficient_data"],
            "research_only": True,
            "refresh_command": expectancy.get("refresh_command"),
        }

    if df is None or df.empty:
        try:
            from src.data_fetchers.ohlcv_cache import fetch_with_cache

            df, _ = fetch_with_cache(sym, "3mo", "1d", prefer_cache=True)
        except Exception as exc:
            return {
                "ticker": sym,
                "status": "missing",
                "message": "OHLCV not loaded for scenario chart",
                "reason": str(exc),
                "research_only": True,
            }

    if df is None or df.empty:
        return {
            "ticker": sym,
            "status": "missing",
            "message": "Insufficient OHLCV for scenario chart",
            "research_only": True,
        }

    try:
        html = _plot_scenario(sym, df, price, paths, expectancy, height=height)
        return {
            "ticker": sym,
            "status": "ok",
            "chart_html": html,
            "theme_marker": PLOTLY_LIGHT_MARKER,
            "research_only": True,
            "note": "Research scenario band — not a forecast guarantee",
        }
    except Exception as exc:
        return {
            "ticker": sym,
            "status": "missing",
            "message": f"Scenario chart render failed: {exc}",
            "research_only": True,
        }


def _hover_price(name: str) -> str:
    return f"{name}<br>%{{x|%b %d}}<br>${{y:.2f}}<extra></extra>"


def _smooth_series(values: List[float], window: int = 3) -> List[float]:
    """Light rolling smooth to reduce jagged daily close artifacts."""
    if len(values) < window:
        return values
    arr = np.asarray(values, dtype=float)
    kernel = np.ones(window) / window
    smoothed = np.convolve(arr, kernel, mode="same")
    smoothed[0] = arr[0]
    smoothed[-1] = arr[-1]
    return smoothed.tolist()


def _normalize_levels(
    price: float,
    target: Optional[float],
    invalidation: Optional[float],
    bias: float,
) -> Tuple[Optional[float], Optional[float]]:
    """Ensure target/invalidation display sensibly relative to spot and bias."""
    t, inv = target, invalidation
    if t is not None and inv is not None and t < inv:
        t, inv = inv, t
    if bias > 0.1:
        if t is not None and t < price:
            t = price + abs(price - (inv or price * 0.95)) * 0.5
        if inv is not None and inv > price:
            inv = price - abs((t or price * 1.05) - price) * 0.35
    elif bias < -0.1:
        if t is not None and t > price:
            t = price - abs(price - (inv or price * 1.05)) * 0.5
        if inv is not None and inv < price:
            inv = price + abs((t or price * 0.95) - price) * 0.35
    return t, inv


def _y_range(
    price: float,
    series: List[List[float]],
    target: Optional[float],
    invalidation: Optional[float],
    *,
    pad_pct: float = 0.08,
) -> Tuple[float, float]:
    vals = [price]
    for s in series:
        vals.extend(s)
    if target is not None:
        vals.append(target)
    if invalidation is not None:
        vals.append(invalidation)
    lo, hi = min(vals), max(vals)
    span = max(hi - lo, price * 0.02)
    pad = span * pad_pct
    return lo - pad, hi + pad


def _plot_scenario(
    ticker: str,
    df: pd.DataFrame,
    price: float,
    paths: List[Dict[str, Any]],
    expectancy: Dict[str, Any],
    *,
    height: int = 360,
) -> str:
    import plotly.graph_objects as go

    hist = df.tail(30).copy()
    hist.index = pd.to_datetime(hist.index)

    hist_x = list(hist.index)
    hist_y = _smooth_series(hist["Close"].astype(float).tolist())

    today = pd.Timestamp.today().normalize()
    fwd_x = [pd.to_datetime(p["date"]) for p in paths]
    bull_y = [p["bull"] for p in paths]
    base_y = [p["base"] for p in paths]
    bear_y = [p["bear"] for p in paths]

    bridge_x = [hist_x[-1], today] if len(hist_x) else [today]
    bridge_y = [hist_y[-1] if hist_y else price, price]
    full_x = bridge_x + fwd_x
    full_bull = bridge_y + bull_y
    full_base = bridge_y + base_y
    full_bear = bridge_y + bear_y

    eval_block = expectancy.get("evaluation") or {}
    bias_raw = eval_block.get("technical_bias") or ""
    bias = 0.65 if "bull" in str(bias_raw).lower() else -0.65 if "bear" in str(bias_raw).lower() else 0.0

    target_raw = expectancy.get("research_target")
    inv_raw = expectancy.get("invalidation_level")
    target, inv = _normalize_levels(price, target_raw, inv_raw, bias)

    y_min, y_max = _y_range(
        price,
        [hist_y, full_bull, full_base, full_bear],
        target,
        inv,
    )

    fig = go.Figure()

    # Soft scenario band
    fig.add_trace(
        go.Scatter(
            x=full_x + list(reversed(full_x)),
            y=full_bear + list(reversed(full_bull)),
            fill="toself",
            fillcolor=_IOS["band"],
            line=dict(color="rgba(0,0,0,0)"),
            hoverinfo="skip",
            showlegend=False,
        )
    )

    fig.add_trace(
        go.Scatter(
            x=hist_x,
            y=hist_y,
            mode="lines",
            name="Recent close",
            line=dict(color=_IOS["hist"], width=2.5, shape="spline", smoothing=1.1),
            hovertemplate=_hover_price("Close"),
            showlegend=False,
        )
    )

    fig.add_trace(
        go.Scatter(
            x=full_x,
            y=full_bear,
            mode="lines",
            name="Bear band",
            line=dict(color=_IOS["bear"], width=1.75, dash="dot", shape="spline", smoothing=1.0),
            hovertemplate=_hover_price("Bear"),
            showlegend=False,
        )
    )
    fig.add_trace(
        go.Scatter(
            x=full_x,
            y=full_base,
            mode="lines+markers",
            name="Base path",
            line=dict(color=_IOS["base"], width=3, shape="spline", smoothing=1.0),
            marker=dict(size=6, color=_IOS["base"], line=dict(width=2, color="#ffffff")),
            hovertemplate=_hover_price("Base"),
            showlegend=False,
        )
    )
    fig.add_trace(
        go.Scatter(
            x=full_x,
            y=full_bull,
            mode="lines",
            name="Bull band",
            line=dict(color=_IOS["bull"], width=1.75, dash="dot", shape="spline", smoothing=1.0),
            hovertemplate=_hover_price("Bull"),
            showlegend=False,
        )
    )

    fig.add_trace(
        go.Scatter(
            x=[today],
            y=[price],
            mode="markers",
            name="Now",
            marker=dict(size=11, color=_IOS["text"], line=dict(width=3, color="#ffffff")),
            hovertemplate=f"Now<br>${price:.2f}<extra></extra>",
            showlegend=False,
        )
    )

    shapes: List[Dict[str, Any]] = [
        dict(
            type="line",
            x0=today,
            x1=today,
            yref="paper",
            y0=0,
            y1=1,
            line=dict(color=_IOS["axis"], dash="dot", width=1),
        ),
    ]
    annotations: List[Dict[str, Any]] = []

    label_x = 0.985
    label_stack: List[Tuple[float, str]] = []

    if target is not None:
        shapes.append(
            dict(
                type="line",
                y0=target,
                y1=target,
                xref="paper",
                x0=0,
                x1=1,
                line=dict(color=_IOS["target"], dash="dash", width=1.25),
            )
        )
        label_stack.append((target, f"Target ${target:.2f}"))

    if inv is not None:
        shapes.append(
            dict(
                type="line",
                y0=inv,
                y1=inv,
                xref="paper",
                x0=0,
                x1=1,
                line=dict(color=_IOS["invalidation"], dash="dash", width=1.25),
            )
        )
        label_stack.append((inv, f"Invalidation ${inv:.2f}"))

    # Stagger overlapping y-labels
    label_stack.sort(key=lambda x: x[0])
    min_gap = (y_max - y_min) * 0.06
    adjusted_y: List[float] = []
    for y_val, _ in label_stack:
        ay = y_val
        if adjusted_y and abs(ay - adjusted_y[-1]) < min_gap:
            ay = adjusted_y[-1] + min_gap
        adjusted_y.append(ay)

    for (_, text), ay in zip(label_stack, adjusted_y):
        color = _IOS["target"] if "Target" in text else _IOS["invalidation"]
        annotations.append(
            dict(
                x=label_x,
                xref="paper",
                y=ay,
                text=text,
                showarrow=False,
                xanchor="right",
                font=dict(size=10, color=color),
                bgcolor="rgba(255,255,255,0.85)",
                borderpad=2,
            )
        )

    layout = plotly_light_layout(
        height=height,
        margin=dict(l=8, r=12, t=12, b=12),
        hovermode="x unified",
        showlegend=False,
        xaxis=dict(
            title="",
            showgrid=True,
            gridcolor=_IOS["grid"],
            linecolor=_IOS["axis"],
            zeroline=False,
            tickfont=dict(size=11, color=_IOS["muted"]),
            showspikes=True,
            spikethickness=1,
            spikecolor=_IOS["axis"],
        ),
        yaxis=dict(
            title="",
            showgrid=True,
            gridcolor=_IOS["grid"],
            linecolor=_IOS["axis"],
            zeroline=False,
            tickprefix="$",
            tickfont=dict(size=11, color=_IOS["muted"]),
            range=[y_min, y_max],
            fixedrange=False,
        ),
        shapes=shapes,
        annotations=annotations,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(255,255,255,0.5)",
    )
    fig.update_layout(**layout)
    return fig.to_html(full_html=False, include_plotlyjs="cdn", config={"displayModeBar": False, "responsive": True})
