"""UI Rescue — screenshot readiness validation with visual-quality checks."""

from __future__ import annotations

from typing import Any, Dict, List

FORBIDDEN = ("buy now", "sell now", "trade now", "must enter", "guaranteed profit")
DEBUG_MARKERS = ("traceback (most recent call last)", "lorem ipsum", "todo: fix", "debug mode")
TICKER_TABS = (
    "overview", "company", "technicals", "patterns", "strategy_backtest",
    "risk_plan", "options_research", "confluence", "news_catalysts",
    "earnings_intel", "analysts", "ai_thesis", "journal",
)


def run_screenshot_readiness_check() -> Dict[str, Any]:
    from fastapi.testclient import TestClient
    from src.ui.ticker_research_page import render_ticker_research_page
    from src.ui.thesisiq_theme import CSS_MARKER

    checks: List[Dict[str, Any]] = []
    blockers: List[str] = []
    warnings: List[str] = []
    client = None

    try:
        from src.webhook_server import app

        client = TestClient(app)
        for route in (
            "/research",
            "/research/market-pulse",
            "/research/supervisor",
            "/research/ticker/AMD",
            "/research/assistant",
        ):
            resp = client.get(route)
            text = resp.text or ""
            ok = resp.status_code == 200 and "Traceback" not in text
            checks.append({"check": f"route_{route}", "status": "OK" if ok else "FAIL"})
            if not ok:
                blockers.append(f"Route failed: {route}")
            for phrase in FORBIDDEN:
                if phrase in text.lower():
                    blockers.append(f"Forbidden phrase on {route}: {phrase}")
            for dbg in DEBUG_MARKERS:
                if dbg in text.lower():
                    warnings.append(f"Debug marker on {route}: {dbg}")
    except Exception as exc:
        blockers.append(str(exc)[:200])

    # Visual quality — command center
    if client:
        try:
            resp = client.get("/research")
            text = resp.text or ""
            lower = text.lower()
            visual_markers = {
                "hero_section": "herosection" in lower.replace(" ", "") or 'id="herosection"' in lower,
                "research_os_title": "research os" in lower or "research terminal" in lower,
                "metric_strip": "metric-strip" in text or "summarycards" in lower,
                "edge_workflow_section": "edge workflow" in lower or "edgeworkflowcards" in lower.replace(" ", ""),
                "live_readiness_section": "live readiness" in lower or "livereadinesscards" in lower.replace(" ", ""),
                "edge_review_queue": "edgerreviewqueue" in lower.replace(" ", "") or "today's review queue" in lower or "today&rsquo;s review queue" in lower,
                "primary_table": "researchtable" in lower.replace(" ", "") or 'id="researchtable"' in lower,
                "app_nav": "app-header" in text or "app-nav" in text,
                "css_loaded": "/static/thesisiq.css" in text or CSS_MARKER in text,
                "tv_dark_theme_css": "--bg: #131722" in text or "tradingview dark" in lower or "design system v5" in lower,
                "feature_cards": "feature-grid" in text or "productCards" in text,
            }
            for name, present in visual_markers.items():
                checks.append({"check": f"visual_{name}", "status": "OK" if present else "WARNING"})
                if not present:
                    warnings.append(f"Command center missing visual: {name}")
        except Exception:
            pass

        # Ticker header + tabs
        try:
            resp = client.get("/research/ticker/AMD")
            text = resp.text or ""
            for marker, label in (
                ("ticker-header", "ticker header"),
                ("tab-bar", "tab navigation"),
                ("ticker-symbol", "ticker symbol"),
            ):
                present = marker in text
                checks.append({"check": f"visual_{marker}", "status": "OK" if present else "WARNING"})
                if not present:
                    warnings.append(f"Ticker page missing: {label}")
        except Exception:
            pass

    # AI Thesis tab sections
    ai_payload = {
        "ticker": "AMD", "data_loaded": True, "active_tab": "ai_thesis",
        "overview": {},
        "ai_thesis": {
            "source_status": "verified",
            "evaluation_mode": "rules_only",
            "guardrail_status": "ok",
            "ai_research_brief": "Test brief",
            "bullish_thesis": "Bull case",
            "bearish_thesis": "Bear case",
            "evidence_used": ["technicals.json"],
        },
        "chart": {"status": "missing"},
    }
    try:
        ai_html = render_ticker_research_page(ai_payload)
        for marker in ("Source-Grounded AI Thesis", "ai-hero", "Executive brief", "Evidence used"):
            present = marker in ai_html
            checks.append({"check": f"ai_thesis_{marker.replace(' ', '_').lower()}", "status": "OK" if present else "WARNING"})
            if not present:
                warnings.append(f"AI Thesis missing section: {marker}")
        if '{"source_status"' in ai_html or '{"ticker"' in ai_html:
            blockers.append("Raw JSON visible in AI Thesis tab")
            checks.append({"check": "no_raw_json", "status": "FAIL"})
        else:
            checks.append({"check": "no_raw_json", "status": "OK"})
    except Exception as exc:
        blockers.append(f"AI thesis render: {exc}")

    # Technicals tab
    tech_payload = {
        "ticker": "AMD", "data_loaded": True, "active_tab": "technicals",
        "overview": {},
        "technicals": {
            "source_status": "verified",
            "selected_timeframe": "1D",
            "supported_timeframes": ["1m", "5m", "15m", "1h", "1D", "1W"],
            "selected_chart_status": "DATA_OK",
            "timeframes": {"1D": {"trend": {"label": "bullish"}, "momentum": {"rsi_14": 55}, "structure_label": "bullish structure"}},
            "support_zones": [100], "resistance_zones": [120],
            "refresh_command": "python main.py chart-refresh --ticker AMD --timeframe 1D",
        },
        "chart": {"status": "missing"},
    }
    try:
        tech_html = render_ticker_research_page(tech_payload)
        for marker in ("tf-selector", "Oscillators", "Moving averages", "What this means"):
            present = marker in tech_html
            checks.append({"check": f"technicals_{marker.replace(' ', '_').lower()}", "status": "OK" if present else "WARNING"})
            if not present:
                warnings.append(f"Technicals missing: {marker}")
        if client:
            tf_resp = client.get("/research/ticker/AMD?tab=technicals&tf=1D")
            tf_ok = tf_resp.status_code == 200 and "tf=1D" in (tf_resp.text or "")
            checks.append({"check": "technicals_tf_query_param", "status": "OK" if tf_ok else "WARNING"})
            pat_resp = client.get("/research/ticker/AMD?tab=patterns&tf=1D")
            pat_ok = pat_resp.status_code == 200 and "Pattern QA" in (pat_resp.text or "")
            checks.append({"check": "patterns_qa_status", "status": "OK" if pat_ok else "WARNING"})
    except Exception as exc:
        blockers.append(f"Technicals render: {exc}")

    # Empty states with command chips
    empty_payload = {
        "ticker": "AMD", "data_loaded": True, "active_tab": "options_research",
        "overview": {},
        "options_research": {"source_status": "missing", "message": "not loaded",
            "load_command": "python main.py options-research --ticker AMD --min-dte 90 --max-dte 180"},
        "chart": {"status": "missing"},
    }
    try:
        empty_html = render_ticker_research_page(empty_payload)
        has_chip = "cmd-chip" in empty_html and "python main.py" in empty_html
        checks.append({"check": "empty_state_cmd_chip", "status": "OK" if has_chip else "WARNING"})
        if not has_chip:
            warnings.append("Empty state missing command chip")
    except Exception:
        pass

    # All tabs render
    base_empty = {
        "ticker": "AMD", "data_loaded": True, "overview": {"final_research_status": "Mixed / Research"},
        "company": {"source_status": "missing", "message": "x", "load_command": "python main.py company-research-packet --ticker AMD"},
        "technicals": {"source_status": "missing", "load_command": "python main.py ticker-technicals --ticker AMD"},
        "patterns": {}, "strategy_backtest": {},
        "risk_plan": {"source_status": "missing", "message": "x", "load_command": "python main.py build-risk-plan --ticker AMD"},
        "options_research": {"source_status": "missing", "load_command": "python main.py options-research --ticker AMD"},
        "confluence": {"source_status": "missing", "refresh_command": "python main.py confluence-report --tickers AMD"},
        "news_catalysts": {"items": [], "load_command": "python main.py news-impact-report --ticker AMD"},
        "earnings_intel": {"source_status": "missing", "load_command": "python main.py earnings-intelligence-run --ticker AMD"},
        "analysts": {"source_status": "missing", "load_command": "python main.py analyst-consensus --ticker AMD"},
        "ai_thesis": {"source_status": "missing", "load_command": "python main.py ai-research-evaluate --ticker AMD"},
        "journal": {"entries": [], "load_command": "python main.py journal-add --ticker AMD"},
        "chart": {"status": "missing"},
    }
    for tab in TICKER_TABS:
        p = dict(base_empty)
        p["active_tab"] = tab
        try:
            html = render_ticker_research_page(p)
            ok = "Traceback" not in html and "AMD" in html
            checks.append({"check": f"tab_{tab}", "status": "OK" if ok else "FAIL"})
            if not ok:
                blockers.append(f"Tab render failed: {tab}")
        except Exception as exc:
            blockers.append(f"Tab {tab}: {exc}")

    if blockers:
        label = "NOT_READY"
    elif warnings:
        label = "READY_WITH_WARNINGS"
    else:
        label = "READY_FOR_SCREENSHOTS"

    return {
        "title": "Screenshot Readiness Check",
        "readiness_label": label,
        "checks": checks,
        "blockers": blockers,
        "warnings": warnings,
        "research_only": True,
    }


def format_screenshot_readiness_console(report: Dict[str, Any]) -> str:
    lines = [f"\n📸 SCREENSHOT READINESS — {report.get('readiness_label')}", ""]
    if report.get("blockers"):
        lines.append("Blockers:")
        for b in report["blockers"]:
            lines.append(f"  ❌ {b}")
    if report.get("warnings"):
        lines.append("Warnings:")
        for w in report["warnings"][:12]:
            lines.append(f"  ⚠️ {w}")
    return "\n".join(lines)
