"""CHART-WATCHER1 — multi-timeframe chart monitoring orchestrator."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from configs.chart_watcher import (
    CHART_WATCH_REPORTS_DIR,
    DEFAULT_WATCH_TICKERS,
    DEFAULT_WATCH_TIMEFRAMES,
    RESEARCH_ONLY_NOTE,
    SUPPORTED_TIMEFRAMES,
)
from src.research.chart_events import append_chart_events, detect_chart_events, load_chart_events
from src.research.chart_indicators import (
    compute_chart_indicators,
    fetch_ohlcv_for_timeframe,
    load_indicators_cache,
    save_indicators_cache,
)
from src.research.chart_patterns import detect_chart_patterns
from src.research.tradingview_alert_validation import validate_recent_alerts


def run_chart_watch_for_ticker(
    ticker: str,
    timeframes: Sequence[str],
    *,
    safe: bool = True,
    refresh: bool = False,
    risk_plan: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    tf_payloads: Dict[str, Any] = {}
    all_events: List[Dict[str, Any]] = []
    warnings: List[str] = []

    for tf in timeframes:
        tf_norm = tf.strip()
        if tf_norm not in SUPPORTED_TIMEFRAMES:
            warnings.append(f"Unsupported timeframe skipped: {tf_norm}")
            continue
        prior = load_indicators_cache(sym, tf_norm) if safe and not refresh else None
        df, fetch_meta = fetch_ohlcv_for_timeframe(sym, tf_norm, safe=safe, refresh=refresh)
        warnings.extend(fetch_meta.get("warnings") or [])
        if df.empty:
            tf_payloads[tf_norm] = {"status": "missing", "warnings": fetch_meta.get("warnings") or []}
            continue
        indicators = compute_chart_indicators(df, sym, tf_norm, fetch_meta=fetch_meta)
        patterns = detect_chart_patterns(df, sym, tf_norm, indicators)
        events = detect_chart_events(
            indicators,
            patterns,
            prior_indicators=prior,
            risk_plan=risk_plan,
        )
        append_chart_events(sym, events)
        all_events.extend(events)
        save_indicators_cache(indicators)
        tf_payloads[tf_norm] = {
            "status": "ok",
            "indicators": indicators,
            "patterns": patterns,
            "events": events,
            "cache_path": save_indicators_cache(indicators),
        }

    primary_tf = timeframes[0] if timeframes else "1D"
    state = {
        "ticker": sym,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "primary_timeframe": primary_tf,
        "timeframes": tf_payloads,
        "event_count": len(all_events),
        "recent_events": all_events[:20],
        "warnings": warnings,
        "research_only_note": RESEARCH_ONLY_NOTE,
    }
    state["tradingview_validation"] = validate_recent_alerts(state)
    return state


def run_chart_watch_batch(
    tickers: Sequence[str],
    timeframes: Sequence[str],
    *,
    safe: bool = True,
    refresh: bool = False,
) -> Dict[str, Any]:
    rows = []
    for raw in tickers:
        sym = str(raw).upper().strip()
        if not sym:
            continue
        risk_plan = _load_risk_plan(sym)
        try:
            state = run_chart_watch_for_ticker(sym, timeframes, safe=safe, refresh=refresh, risk_plan=risk_plan)
            rows.append({"ticker": sym, "status": "ok", **state})
            if safe and len(tickers) > 1:
                time.sleep(0.5)
        except Exception as exc:
            rows.append({"ticker": sym, "status": "error", "error": str(exc)[:160]})
    payload = {
        "title": "Chart Watch Batch",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "timeframes": list(timeframes),
        "tickers": rows,
        "summary": f"{sum(1 for r in rows if r.get('status') == 'ok')}/{len(rows)} tickers watched",
        "research_only_note": RESEARCH_ONLY_NOTE,
    }
    paths = write_chart_watch_reports(payload, multi=True)
    payload["report_paths"] = paths
    _write_dashboard_cache(payload)
    return payload


def run_chart_watch_loop(
    tickers: Sequence[str],
    timeframes: Sequence[str],
    *,
    interval_sec: int = 300,
    safe: bool = True,
    max_iterations: Optional[int] = None,
) -> None:
    """Safe polling loop — no broker actions, no auto notifications."""
    print(f"📈 Chart watch loop — interval {interval_sec}s · research-only · Ctrl+C to stop")
    iteration = 0
    try:
        while max_iterations is None or iteration < max_iterations:
            iteration += 1
            print(f"\n── Iteration {iteration} @ {datetime.now().strftime('%H:%M:%S')} ──")
            payload = run_chart_watch_batch(tickers, timeframes, safe=safe, refresh=not safe)
            print(payload.get("summary"))
            for row in payload.get("tickers") or []:
                if row.get("status") != "ok":
                    print(f"  ⚠️  {row.get('ticker')}: {row.get('error', 'failed')}")
                    continue
                ev = row.get("event_count", 0)
                price = (
                    ((row.get("timeframes") or {}).get(timeframes[0]) or {}).get("indicators") or {}
                ).get("price")
                print(f"  · {row.get('ticker')}: price={price} events={ev}")
            if max_iterations is not None and iteration >= max_iterations:
                break
            time.sleep(max(30, interval_sec))
    except KeyboardInterrupt:
        print("\n✅ Chart watch loop stopped cleanly.")


def write_chart_watch_reports(payload: Dict[str, Any], *, multi: bool = False) -> Dict[str, str]:
    CHART_WATCH_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    if multi:
        base = f"chart_watch_batch_{ts}"
    else:
        sym = payload.get("ticker") or "TICKER"
        base = f"chart_watch_{sym}_{ts}"
    json_path = CHART_WATCH_REPORTS_DIR / f"{base}.json"
    md_path = CHART_WATCH_REPORTS_DIR / f"{base}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(format_chart_watch_markdown(payload), encoding="utf-8")
    latest = CHART_WATCH_REPORTS_DIR / "chart_watch_latest.json"
    latest.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "latest": str(latest)}


def format_chart_watch_markdown(payload: Dict[str, Any]) -> str:
    lines = [
        f"# {payload.get('title', 'Chart Watch')}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Summary:** {payload.get('summary', '—')}",
        "",
        RESEARCH_ONLY_NOTE,
        "",
    ]
    tickers = payload.get("tickers")
    if tickers:
        for row in tickers:
            lines.append(f"## {row.get('ticker')}")
            for tf, block in (row.get("timeframes") or {}).items():
                ind = (block.get("indicators") or {})
                lines.append(
                    f"- **{tf}** price={ind.get('price')} trend={((ind.get('trend') or {}).get('label'))} "
                    f"RSI={((ind.get('momentum') or {}).get('rsi_14'))} events={len(block.get('events') or [])}"
                )
            lines.append("")
    else:
        sym = payload.get("ticker")
        for tf, block in (payload.get("timeframes") or {}).items():
            ind = block.get("indicators") or {}
            lines.append(f"### {sym} · {tf}")
            lines.append(f"- Price: {ind.get('price')}")
            lines.append(f"- Trend: {(ind.get('trend') or {}).get('label')}")
            lines.append(f"- RSI: {(ind.get('momentum') or {}).get('rsi_14')}")
            lines.append("")
    return "\n".join(lines)


def format_chart_watch_console(payload: Dict[str, Any]) -> str:
    lines = [f"\n📈 Chart Watch — {payload.get('summary', '')}"]
    rows = payload.get("tickers") or [payload]
    for row in rows:
        sym = row.get("ticker")
        if row.get("status") == "error":
            lines.append(f"   ❌ {sym}: {row.get('error')}")
            continue
        for tf, block in (row.get("timeframes") or {}).items():
            ind = block.get("indicators") or {}
            if ind.get("status") != "ok":
                lines.append(f"   ⚠️  {sym} {tf}: insufficient data")
                continue
            trend = (ind.get("trend") or {}).get("label", "—")
            rsi = (ind.get("momentum") or {}).get("rsi_14", "—")
            lines.append(
                f"   · {sym} {tf}: ${ind.get('price')} trend={trend} RSI={rsi} "
                f"events={len(block.get('events') or [])}"
            )
    lines.append(f"   {RESEARCH_ONLY_NOTE[:80]}…")
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"   📄 {paths['markdown']}")
    return "\n".join(lines)


def load_chart_watch_state(ticker: str) -> Optional[Dict[str, Any]]:
    sym = ticker.upper()
    latest = CHART_WATCH_REPORTS_DIR / "chart_watch_latest.json"
    if latest.exists():
        try:
            data = json.loads(latest.read_text(encoding="utf-8"))
            for row in data.get("tickers") or []:
                if row.get("ticker") == sym:
                    return row
            if data.get("ticker") == sym:
                return data
        except Exception:
            pass
    # Build from caches
    from configs.chart_watcher import DEFAULT_WATCH_TIMEFRAMES

    tf_payloads = {}
    for tf in DEFAULT_WATCH_TIMEFRAMES:
        ind = load_indicators_cache(sym, tf)
        if ind:
            tf_payloads[tf] = {"status": "ok", "indicators": ind, "patterns": [], "events": []}
    if not tf_payloads:
        return None
    return {
        "ticker": sym,
        "timeframes": tf_payloads,
        "recent_events": load_chart_events(sym, limit=15),
        "available": True,
    }


def build_chart_evidence_summary(ticker: str) -> Dict[str, Any]:
    """Feed company research / AI packet with chart state."""
    state = load_chart_watch_state(ticker)
    if not state:
        return {
            "available": False,
            "suggested_command": f"python main.py chart-watch --ticker {ticker.upper()} --timeframes 45m 1D --safe",
        }
    events = load_chart_events(ticker, limit=10)
    patterns = []
    for tf, block in (state.get("timeframes") or {}).items():
        patterns.extend(block.get("patterns") or [])
    return {
        "available": True,
        "chart_state": state,
        "latest_events": events,
        "pattern_candidates": patterns[:5],
        "manual_review_questions": [
            "Do higher timeframes agree with intraday structure?",
            "Is volume confirming the observed move?",
            "Are research target/invalidation levels still valid at current price?",
        ],
        "research_only": True,
    }


def _load_risk_plan(ticker: str) -> Optional[Dict[str, Any]]:
    try:
        from src.research.build_risk_plans import merge_risk_plan_into_record

        from src.app.research_dashboard import load_latest_research_records

        records, _, _ = load_latest_research_records()
        rec = next((r for r in records if str(r.get("ticker", "")).upper() == ticker.upper()), None)
        if rec:
            return merge_risk_plan_into_record(rec).get("risk_plan")
    except Exception:
        pass
    return None


def _write_dashboard_cache(payload: Dict[str, Any]) -> None:
    cache = Path(__file__).resolve().parents[2] / "data" / "cache" / "chart_watch" / "dashboard_summary.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    summary = {
        "generated_at": payload.get("generated_at"),
        "tickers": [
            {
                "ticker": r.get("ticker"),
                "status": r.get("status"),
                "event_count": r.get("event_count", 0),
                "recent_events": (r.get("recent_events") or [])[:5],
            }
            for r in payload.get("tickers") or []
        ],
    }
    cache.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")


def write_chart_watcher_build_report(test_results: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload = {
        "title": "CHART-WATCHER1 Build Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "indicators_implemented": [
            "SMA 20/50/200", "EMA 9/20/50/200", "VWAP (session)", "RSI 14 + slope",
            "ATR 14", "relative volume", "EMA stack", "trend structure",
        ],
        "timeframes_supported": list(SUPPORTED_TIMEFRAMES),
        "pattern_detectors": [
            "falling_wedge_candidate", "rising_wedge_candidate", "bull_flag_candidate",
            "bear_flag_candidate", "double_top/bottom_candidate", "RSI divergence candidate",
        ],
        "event_types": len(__import__("configs.chart_watcher", fromlist=["EVENT_TYPES"]).EVENT_TYPES),
        "tradingview_validation": "External alerts compared to local state — never auto-promotes",
        "dashboard_status": "Chart Watch panel on /research and /research/{TICKER}",
        "tests": test_results or {},
        "limitations": [
            "No TradingView scraping — local OHLCV only",
            "45m resampled from 15m when direct interval unavailable",
            "Pattern candidates require manual confirmation",
            "VWAP session scope limited by intraday data window",
        ],
        "next_steps": [
            "Wire chart evidence into technical analyst desk scoring",
            "Add anchored VWAP when higher-quality intraday cache available",
            "Backtest pattern candidates before Top 5 promotion",
        ],
        "research_only": True,
    }
    paths = write_chart_watch_reports(payload, multi=True)
    json_out = CHART_WATCH_REPORTS_DIR / f"chart_watcher1_build_report_{ts}.json"
    md_out = CHART_WATCH_REPORTS_DIR / f"chart_watcher1_build_report_{ts}.md"
    json_out.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_out.write_text(format_chart_watch_markdown({**payload, "title": payload["title"]}), encoding="utf-8")
    return {"json": str(json_out), "markdown": str(md_out), **paths}
