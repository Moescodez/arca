"""Analyst synthesis charts — Plotly light theme with real dates on x-axis."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from src.ui.ticker_chart import PLOTLY_LIGHT_MARKER, plotly_light_layout

_IOS = {
    "hist": "#aeaeb2",
    "base": "#0071e3",
    "bull": "#34c759",
    "bear": "#ff3b30",
    "constructive": "#34c759",
    "neutral": "#ff9500",
    "event": "#5856d6",
    "grid": "#f2f2f7",
    "muted": "#86868b",
    "text": "#1d1d1f",
    "band": "rgba(0, 113, 227, 0.12)",
}
_PLOTLY_CONFIG = {"displayModeBar": False, "responsive": True, "scrollZoom": False}


def build_analyst_synthesis_charts(
    ticker: str,
    synthesis: Dict[str, Any],
    *,
    expectancy: Optional[Dict[str, Any]] = None,
    df: Optional[pd.DataFrame] = None,
    height: int = 320,
) -> Dict[str, Any]:
    """Render all four synthesis charts or structured fallbacks."""
    sym = ticker.upper().strip()
    charts: Dict[str, Any] = {}

    calendar = synthesis.get("calendar_windows") or []
    causal = synthesis.get("causal_links") or []
    desk = synthesis.get("desk_inspection") or {}
    exp = expectancy or {}

    charts["calendar_heatmap"] = _calendar_heatmap(sym, calendar, height=height)
    charts["causality_timeline"] = _causality_timeline(sym, causal, df=df, height=height)
    charts["scenario_band"] = _scenario_band_chart(sym, exp, synthesis, height=height)
    charts["desk_radar"] = _desk_radar(sym, desk, synthesis, height=height)

    ok_count = sum(1 for c in charts.values() if c.get("status") == "ok")
    return {
        "ticker": sym,
        "status": "ok" if ok_count else "partial" if ok_count >= 2 else "missing",
        "charts": charts,
        "chart_count_ok": ok_count,
        "theme_marker": PLOTLY_LIGHT_MARKER,
        "research_only": True,
    }


def _calendar_heatmap(sym: str, windows: List[Dict[str, Any]], *, height: int) -> Dict[str, Any]:
    if not windows:
        return {"status": "missing", "message": "No weekly calendar buckets from OHLCV cache"}

    try:
        import plotly.graph_objects as go

        dates = [w["week_start"] for w in windows]
        returns = [w.get("return_pct") or 0 for w in windows]
        win_rates = [w.get("seasonal_win_rate") or 0 for w in windows]
        constructive = [w.get("constructive_research_window") for w in windows]

        colors = [
            _IOS["constructive"] if c else (_IOS["bull"] if r > 0 else _IOS["bear"])
            for c, r in zip(constructive, returns)
        ]

        fig = go.Figure()
        fig.add_trace(
            go.Bar(
                x=dates,
                y=returns,
                name="Weekly return %",
                marker_color=colors,
                opacity=0.85,
                hovertemplate="Week %{x|%b %d, %Y}<br>Return: %{y:.2f}%<extra></extra>",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=dates,
                y=win_rates,
                name="Seasonal win rate",
                mode="lines+markers",
                line=dict(color=_IOS["base"], width=2),
                marker=dict(size=5),
                yaxis="y2",
                hovertemplate="Week %{x|%b %d}<br>Win rate: %{y:.1f}%<extra></extra>",
            )
        )
        fig.update_layout(
            **plotly_light_layout(
                height=height,
                title=dict(text=f"{sym} — Weekly calendar (constructive windows)", font=dict(size=14, color=_IOS["text"])),
                yaxis=dict(title="Return %", gridcolor=_IOS["grid"]),
                yaxis2=dict(title="Win rate %", overlaying="y", side="right", range=[0, 100], showgrid=False),
                bargap=0.15,
            )
        )
        fig.update_xaxes(type="date", tickformat="%b %d", gridcolor=_IOS["grid"])
        html = fig.to_html(full_html=False, include_plotlyjs="cdn", config=_PLOTLY_CONFIG)
        return {"status": "ok", "chart_html": f"<!-- {PLOTLY_LIGHT_MARKER} -->\n{html}", "date_axis": True}
    except Exception as exc:
        return {"status": "missing", "message": str(exc)}


def _causality_timeline(
    sym: str,
    causal: List[Dict[str, Any]],
    *,
    df: Optional[pd.DataFrame],
    height: int,
) -> Dict[str, Any]:
    if df is None or df.empty:
        try:
            from src.data_fetchers.ohlcv_cache import fetch_with_cache

            df, _ = fetch_with_cache(sym, "6mo", "1d", prefer_cache=True)
        except Exception:
            df = None

    if df is None or df.empty:
        return {"status": "missing", "message": "OHLCV required for causality timeline"}

    try:
        import plotly.graph_objects as go

        work = df.copy()
        if not isinstance(work.index, pd.DatetimeIndex):
            work.index = pd.to_datetime(work.index)
        work = work.sort_index().tail(120)
        dates = work.index
        close = work["Close"].astype(float).values

        fig = go.Figure()
        fig.add_trace(
            go.Scatter(
                x=dates,
                y=close,
                name="Price",
                mode="lines",
                line=dict(color=_IOS["hist"], width=2),
                hovertemplate="%{x|%b %d, %Y}<br>${y:.2f}<extra></extra>",
            )
        )

        annotations = []
        # Annotate recent weeks with constructive / causal context on price line
        n = min(len(causal), 5)
        if n and len(dates) > n:
            step = len(dates) // (n + 1)
            for i, link in enumerate(causal[:n]):
                idx = min((i + 1) * step, len(dates) - 1)
                dt = dates[idx]
                annotations.append(
                    dict(
                        x=dt,
                        y=close[idx],
                        text=(link.get("cause") or "")[:40],
                        showarrow=True,
                        arrowhead=2,
                        ax=0,
                        ay=-40,
                        font=dict(size=10, color=_IOS["event"]),
                        bgcolor="rgba(255,255,255,0.9)",
                        bordercolor=_IOS["event"],
                        borderwidth=1,
                    )
                )

        fig.update_layout(
            **plotly_light_layout(
                height=height,
                title=dict(text=f"{sym} — Causality timeline", font=dict(size=14, color=_IOS["text"])),
                annotations=annotations,
            )
        )
        fig.update_xaxes(type="date", tickformat="%b %d", gridcolor=_IOS["grid"])
        fig.update_yaxes(title="Price", gridcolor=_IOS["grid"])
        html = fig.to_html(full_html=False, include_plotlyjs="cdn", config=_PLOTLY_CONFIG)
        return {"status": "ok", "chart_html": f"<!-- {PLOTLY_LIGHT_MARKER} -->\n{html}", "date_axis": True}
    except Exception as exc:
        return {"status": "missing", "message": str(exc)}


def _scenario_band_chart(
    sym: str,
    expectancy: Dict[str, Any],
    synthesis: Dict[str, Any],
    *,
    height: int,
) -> Dict[str, Any]:
    scenario = expectancy.get("scenario") or {}
    paths = scenario.get("paths") or []
    price = expectancy.get("current_price")
    proof = synthesis.get("historical_proof") or []

    if not price or not paths:
        move = synthesis.get("expected_move_pct") or {}
        if move.get("scenario_band_low_pct") is None:
            return {"status": "missing", "message": "Weekly expectancy scenario required for band chart"}
        price = price or 100.0
        low = move.get("scenario_band_low_pct") or -3
        high = move.get("scenario_band_high_pct") or 3
        dates = pd.bdate_range(start=pd.Timestamp.today().normalize(), periods=6)[1:]
        paths = []
        for i, dt in enumerate(dates, 1):
            t = i / 5
            paths.append(
                {
                    "date": dt.strftime("%Y-%m-%d"),
                    "bear": round(price * (1 + low / 100 * t), 4) if price else 0,
                    "base": round(price * (1 + (low + high) / 200 * t), 4) if price else 0,
                    "bull": round(price * (1 + high / 100 * t), 4) if price else 0,
                }
            )

    try:
        import plotly.graph_objects as go

        dates = [pd.Timestamp(p["date"]) for p in paths]
        bear = [p["bear"] for p in paths]
        base = [p["base"] for p in paths]
        bull = [p["bull"] for p in paths]

        fig = go.Figure()
        fig.add_trace(go.Scatter(x=dates, y=bull, name="Bull band", line=dict(color=_IOS["bull"], dash="dot"), fill=None))
        fig.add_trace(go.Scatter(x=dates, y=bear, name="Bear band", line=dict(color=_IOS["bear"], dash="dot"), fill="tonexty", fillcolor=_IOS["band"]))
        fig.add_trace(go.Scatter(x=dates, y=base, name="Base path", line=dict(color=_IOS["base"], width=2.5)))

        if price:
            fig.add_hline(y=price, line_dash="dash", line_color=_IOS["muted"], annotation_text="Spot")

        # Backtest win-rate marker
        for cite in proof[:2]:
            wr = cite.get("sample_size")
            if wr:
                fig.add_annotation(
                    x=dates[-1],
                    y=bull[-1],
                    text=f"BT n={cite.get('sample_size')}",
                    showarrow=False,
                    font=dict(size=10, color=_IOS["muted"]),
                    xanchor="left",
                )
                break

        fig.update_layout(
            **plotly_light_layout(
                height=height,
                title=dict(text=f"{sym} — Scenario band + backtest overlay", font=dict(size=14, color=_IOS["text"])),
            )
        )
        fig.update_xaxes(type="date", tickformat="%b %d", gridcolor=_IOS["grid"])
        fig.update_yaxes(title="Price", gridcolor=_IOS["grid"])
        html = fig.to_html(full_html=False, include_plotlyjs="cdn", config=_PLOTLY_CONFIG)
        return {"status": "ok", "chart_html": f"<!-- {PLOTLY_LIGHT_MARKER} -->\n{html}", "date_axis": True}
    except Exception as exc:
        return {"status": "missing", "message": str(exc)}


def _desk_radar(sym: str, desk: Dict[str, Any], synthesis: Dict[str, Any], *, height: int) -> Dict[str, Any]:
    desks = desk.get("desks") or []
    if not desks:
        return {"status": "missing", "message": "Desk inspection data required"}

    try:
        import plotly.graph_objects as go

        labels = [d.get("label") or d.get("key") for d in desks]
        scores = [2 if d.get("status") == "present" else 1 if d.get("status") == "weak" else 0 for d in desks]

        bt_dep = 0
        for cite in synthesis.get("historical_proof") or []:
            dep = str(cite.get("dependability") or "").upper()
            if dep in ("DEPENDABLE", "DEVELOPING"):
                bt_dep = 2
            elif dep in ("PROMISING", "WEAK"):
                bt_dep = 1
            break
        labels.append("Backtest dependability")
        scores.append(bt_dep)

        fig = go.Figure()
        fig.add_trace(
            go.Scatterpolar(
                r=scores + [scores[0]],
                theta=labels + [labels[0]],
                fill="toself",
                fillcolor="rgba(0, 113, 227, 0.15)",
                line=dict(color=_IOS["base"], width=2),
                name="Desk completeness",
            )
        )
        fig.update_layout(
            **plotly_light_layout(
                height=height,
                title=dict(text=f"{sym} — Desk evidence radar", font=dict(size=14, color=_IOS["text"])),
                polar=dict(
                    radialaxis=dict(visible=True, range=[0, 2], gridcolor=_IOS["grid"]),
                    bgcolor="rgba(255,255,255,0)",
                ),
            )
        )
        html = fig.to_html(full_html=False, include_plotlyjs="cdn", config=_PLOTLY_CONFIG)
        return {"status": "ok", "chart_html": f"<!-- {PLOTLY_LIGHT_MARKER} -->\n{html}", "date_axis": False}
    except Exception as exc:
        return {"status": "missing", "message": str(exc)}
