"""
FULL TERMINAL — per-ticker research orchestrator.

Assembles tab payloads from verified internal sources. Research-only.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.ui.ticker_logo import resolve_company_name
from src.research.ticker_data import (
    ensure_company_structure,
    list_artifacts,
    load_artifact,
    save_artifact,
    source_status_for_artifact,
)

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

RESEARCH_CLASSIFICATIONS = (
    "Research Candidate",
    "Watchlist Candidate",
    "Blocked Candidate",
    "Manual Review Required",
)

FORBIDDEN_PHRASES = ("buy now", "sell now", "must enter", "guaranteed", "place order", "execute trade")


def load_ticker_record(ticker: str) -> Optional[Dict[str, Any]]:
    from src.data.datafill.enrichment_bridge import enrich_records_if_needed
    from src.research.board_sync import ensure_ticker_board_record
    from src.research.build_risk_plans import merge_risk_plan_into_record

    sym = ticker.upper().strip()
    rec = ensure_ticker_board_record(sym)
    if not rec or rec.get("data_status") == "MISSING_DATA":
        return None
    enriched = enrich_records_if_needed([dict(rec)])[0]
    return merge_risk_plan_into_record(enriched)


def _final_research_status(record: Optional[Dict[str, Any]], match: Optional[Dict[str, Any]]) -> str:
    if not record:
        return "Manual Review Required"
    classification = str(record.get("research_classification") or "")
    if "Avoid" in classification:
        return "Blocked Candidate"
    if record.get("trade_allowed") and match and match.get("strategy_confidence") == "STRONG_MATCH":
        return "Research Candidate"
    if "Watch" in classification or record.get("watchlist_only"):
        return "Watchlist Candidate"
    if record.get("risk_status") == "BAD_RISK" or not record.get("trade_allowed"):
        return "Blocked Candidate"
    if match and match.get("strategy_confidence") in ("STRONG_MATCH", "MODERATE_MATCH"):
        return "Research Candidate"
    return "Watchlist Candidate"


def refresh_ticker_safe(ticker: str) -> Dict[str, Any]:
    """Lightweight ticker refresh — cache-friendly, no broker actions."""
    sym = ticker.upper().strip()
    ensure_company_structure(sym)
    steps: List[str] = []

    rec = load_ticker_record(sym)
    if not rec:
        rec = {"ticker": sym, "data_status": "WARNING", "research_classification": "Manual Review Required"}

    try:
        from src.research.build_risk_plans import build_risk_plans

        build_risk_plans([sym], recompute=True, enrich=False)
        steps.append("risk_plan")
    except Exception:
        pass

    try:
        from src.research.ai_research_evaluator import run_ai_research_evaluate

        run_ai_research_evaluate(sym, mode="rules-only", rebuild_packet=False)
        steps.append("ai_evaluation")
    except Exception:
        pass

    try:
        from src.research.chart_watcher import run_chart_watch_for_ticker

        run_chart_watch_for_ticker(sym, timeframes=["45m", "1D"], safe=True)
        steps.append("chart_watch")
    except Exception:
        pass

    rec = load_ticker_record(sym) or rec
    page = build_ticker_page_payload(sym, record=rec, persist=True)
    return {
        "ticker": sym,
        "steps_completed": steps,
        "artifacts": list_artifacts(sym),
        "summary": page.get("overview", {}).get("plain_english_summary"),
        "research_only": True,
    }


def build_ticker_page_payload(
    ticker: str,
    *,
    record: Optional[Dict[str, Any]] = None,
    persist: bool = False,
    active_tab: str = "overview",
    selected_tf: Optional[str] = None,
) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    rec = record or load_ticker_record(sym)
    artifacts = list_artifacts(sym)

    if not rec:
        return _missing_ticker_payload(sym, artifacts)

    from src.opportunity.research_board_export import research_board_row
    from src.research.strategy_match_engine import evaluate_strategy_match

    export = research_board_row(rec, "Research Terminal")
    match = evaluate_strategy_match(rec)
    final_status = _final_research_status(rec, match)

    overview = _build_overview_tab(sym, rec, export, match, final_status)
    company = _build_company_tab(sym, rec, export)
    technicals = _build_technicals_tab(sym, rec, selected_tf=selected_tf)
    patterns = _build_patterns_tab(sym, rec, selected_tf=selected_tf)
    strategy = _build_strategy_tab(sym, rec, match)
    risk_plan = _build_risk_plan_tab(sym, rec)
    news = _build_news_tab(sym, rec)
    earnings = _build_earnings_tab(sym, rec)
    analysts = _build_analysts_tab(sym, rec, export)
    ai_thesis = _build_ai_thesis_tab(sym, rec)
    journal = _build_journal_tab(sym)
    chart = _build_chart_panel(sym, rec, patterns, risk_plan, timeframe=technicals.get("selected_timeframe") or "1D")
    options = _build_options_tab(sym, rec)
    confluence = _build_confluence_tab(sym, rec)
    weekly_outlook = _build_weekly_outlook_tab(sym, rec, risk_plan, export)
    historical_thesis = _build_historical_thesis_tab(sym, rec, weekly_outlook)

    from src.research.analyst_inspection import inspect_ticker_desks
    from src.research.desk_analysis import build_header_stat_details

    desk_inspection = inspect_ticker_desks(rec)
    header_stat_details = build_header_stat_details(rec, overview)

    live_readiness: Dict[str, Any] = {}
    try:
        from src.research.live_readiness import evaluate_live_readiness
        from src.research.universe_edge import ticker_universe_membership

        membership = ticker_universe_membership(sym)
        uni = membership[0] if membership else "active_trading"
        live_readiness = evaluate_live_readiness(sym, uni, safe=True)
    except Exception:
        live_readiness = {}

    market_movers_chip: Dict[str, Any] = {}
    try:
        from src.research.market_movers import fetch_market_movers_compact

        market_movers_chip = fetch_market_movers_compact()
    except Exception:
        market_movers_chip = {}

    peer_comparison: List[Dict[str, Any]] = []
    try:
        from src.ui.peer_carousel import build_peer_cards

        peer_comparison = build_peer_cards(sym)
    except Exception:
        peer_comparison = []

    payload = {
        "ticker": sym,
        "active_tab": active_tab,
        "selected_tf": technicals.get("selected_timeframe") or selected_tf or "1D",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "research_only": True,
        "data_loaded": True,
        "artifacts": artifacts,
        "final_research_status": final_status,
        "overview": overview,
        "company": company,
        "technicals": technicals,
        "patterns": patterns,
        "chart": chart,
        "strategy_backtest": strategy,
        "risk_plan": risk_plan,
        "options_research": options,
        "confluence": confluence,
        "weekly_outlook": weekly_outlook,
        "historical_thesis": historical_thesis,
        "analyst_synthesis": historical_thesis,
        "desk_inspection": desk_inspection,
        "header_stat_details": header_stat_details,
        "live_readiness": live_readiness,
        "market_movers": market_movers_chip,
        "peer_comparison": peer_comparison,
        "news_catalysts": news,
        "earnings_intel": earnings,
        "analysts": analysts,
        "ai_thesis": ai_thesis,
        "journal": journal,
        "tabs": [
            "overview",
            "company",
            "technicals",
            "patterns",
            "strategy_backtest",
            "risk_plan",
            "options_research",
            "confluence",
            "weekly_outlook",
            "historical_thesis",
            "news_catalysts",
            "earnings_intel",
            "analysts",
            "ai_thesis",
            "journal",
        ],
        "refresh_command": f"python main.py ticker-refresh --ticker {sym} --safe",
        "full_report_command": f"python main.py ticker-full-report --ticker {sym} --safe",
        "page_data_command": f"python main.py ticker-page-data --ticker {sym}",
        "chart_command": f"python main.py ticker-chart --ticker {sym}",
    }

    if persist:
        _persist_tab_artifacts(sym, payload)

    return payload


def _missing_ticker_payload(sym: str, artifacts: Dict[str, str]) -> Dict[str, Any]:
    return {
        "ticker": sym,
        "data_loaded": False,
        "error": "Data not loaded for this ticker",
        "artifacts": artifacts,
        "refresh_command": f"python main.py ticker-refresh --ticker {sym} --safe",
        "suggested_commands": [
            f"python main.py ticker-refresh --ticker {sym} --safe",
            f"python main.py ticker-full-report --ticker {sym} --safe",
            f"python main.py ticker-page-data --ticker {sym}",
            f"python main.py connect-research --tickers {sym}",
            "python main.py full-cycle-run --tickers {sym} --safe --fast".format(sym=sym),
        ],
        "tabs": [],
        "research_only": True,
    }


def _build_overview_tab(sym, rec, export, match, final_status) -> Dict[str, Any]:
    rp = rec.get("risk_plan") or {}
    blocks = list(rec.get("top5_block_reasons") or rp.get("block_reasons") or [])
    gate_explanation: Dict[str, Any] = {}
    try:
        from src.research.gate_explain import explain_gate

        gate_explanation = explain_gate(sym, profile="strict", record=rec)
    except Exception:
        pass
    return {
        "company_name": resolve_company_name(sym, record=rec, overview={"company_name": export.get("company_name")}),
        "sector": export.get("sector") or rec.get("sector") or "—",
        "industry": export.get("industry") or "—",
        "current_price": rec.get("current_price"),
        "daily_change_pct": rec.get("quote_vs_close_pct") or rec.get("daily_change_pct"),
        "market_cap": export.get("market_cap") or rec.get("market_cap"),
        "next_earnings_date": rec.get("next_earnings_date") or export.get("next_earnings"),
        "classification": export.get("research_classification"),
        "technical_grade": export.get("technical_grade") or rec.get("setup_label"),
        "fundamental_grade": export.get("fundamentals_label"),
        "risk_plan_status": rp.get("risk_plan_type") or rp.get("risk_label"),
        "strategy_match_score": match.get("strategy_match_score"),
        "strategy_confidence": match.get("strategy_confidence"),
        "options_research_label": _options_overview_badge(sym),
        "confluence_score": _confluence_overview_score(sym),
        "setup_quality_label": _setup_quality_overview(sym),
        "earnings_options_status": _earnings_options_overview(sym),
        "evidence_gate_status": "blocked" if blocks else "passed",
        "source_freshness": rec.get("data_freshness") or rec.get("data_status"),
        "final_research_status": final_status,
        "plain_english_summary": _overview_summary(rec, export, match, blocks),
        "promotion_blockers": blocks[:8],
        "what_needs_confirmation": export.get("confirmation_needed") or rec.get("next_manual_check"),
        "gate_explanation": gate_explanation,
        "next_action_command": gate_explanation.get("exact_refresh_command")
        or f"python main.py ticker-refresh --ticker {sym} --safe",
    }


def _overview_summary(rec, export, match, blocks) -> str:
    parts = []
    cls = export.get("research_classification") or "unclassified"
    parts.append(f"{rec.get('ticker')} is classified as {cls}.")
    if match.get("strategy_confidence"):
        parts.append(f"Strategy match: {match.get('strategy_confidence')} ({match.get('strategy_match_score')}/100).")
    if blocks:
        parts.append(f"Evidence gates block promotion: {', '.join(blocks[:3])}.")
    else:
        parts.append("No hard evidence gate blockers recorded — manual review still required.")
    return " ".join(parts)


def _build_company_tab(sym, rec, export) -> Dict[str, Any]:
    fund = (rec.get("analyst_reports") or {}).get("fundamentals") or {}
    if not fund and not export.get("fundamentals_summary"):
        return {
            "source_status": "missing",
            "message": "insufficient verified data",
            "load_command": f"python main.py refresh-fundamentals --tickers {sym}",
            "bull_case": None,
            "bear_case": None,
        }
    summary = fund.get("fundamentals_summary") or export.get("fundamentals_summary") or ""
    return {
        "source_status": "verified" if summary else "partial",
        "business_description": fund.get("company_description") or summary[:500],
        "revenue_drivers": fund.get("revenue_drivers") or [],
        "key_strengths": fund.get("key_strengths") or fund.get("thesis_strengths") or [],
        "key_weaknesses": fund.get("key_weaknesses") or fund.get("thesis_gaps") or [],
        "bull_case": fund.get("bull_case") or export.get("what_would_improve_setup"),
        "bear_case": fund.get("bear_case"),
        "neutral_case": fund.get("neutral_case"),
        "key_unknowns": fund.get("key_unknowns") or ["insufficient verified data for full bull/bear split"],
        "what_to_monitor": fund.get("what_to_monitor") or rec.get("next_manual_check"),
        "valuation_notes": fund.get("valuation_notes"),
        "sec_highlights": fund.get("sec_highlights"),
    }


def _build_technicals_tab(
    sym,
    rec,
    timeframes: Optional[List[str]] = None,
    selected_tf: Optional[str] = None,
) -> Dict[str, Any]:
    from src.research.chart_cache import chart_status_summary, load_technicals_by_timeframe
    from src.research.timeframes import DEFAULT_TIMEFRAME, SUPPORTED_TIMEFRAMES, normalize_timeframe

    mtf = load_technicals_by_timeframe(sym) or {}
    tf_data: Dict[str, Any] = dict(mtf.get("timeframes") or {})
    chart_status = chart_status_summary(sym)
    status_by_tf = {r["timeframe"]: r for r in chart_status.get("timeframes") or []}

    # Legacy indicator cache fallback
    legacy_tfs = timeframes or ["45m", "1D", "1W"]
    for tf in legacy_tfs:
        if tf in tf_data:
            continue
        try:
            from src.research.chart_indicators import load_indicators_cache

            ind = load_indicators_cache(sym, tf)
            if ind and ind.get("status") == "ok":
                tf_data[tf] = ind
        except Exception:
            continue

    sel = normalize_timeframe(selected_tf or mtf.get("strongest_timeframe") or DEFAULT_TIMEFRAME)
    if sel not in SUPPORTED_TIMEFRAMES:
        sel = DEFAULT_TIMEFRAME

    sel_block = tf_data.get(sel) or {}
    sel_chart = status_by_tf.get(sel) or {}
    tech = (rec.get("analyst_reports") or {}).get("technical") or {}
    return {
        "source_status": "verified" if tf_data else "partial",
        "timeframes": tf_data,
        "supported_timeframes": list(SUPPORTED_TIMEFRAMES),
        "selected_timeframe": sel,
        "chart_status_by_timeframe": status_by_tf,
        "selected_chart_status": sel_chart.get("status", "missing"),
        "strongest_timeframe": mtf.get("strongest_timeframe"),
        "trend_summary": tech.get("technical_summary") or rec.get("trend"),
        "support_zones": rec.get("key_levels", {}).get("support") if isinstance(rec.get("key_levels"), dict) else [],
        "resistance_zones": rec.get("key_levels", {}).get("resistance") if isinstance(rec.get("key_levels"), dict) else [],
        "price_location": _price_location(rec),
        "structure_explanation": sel_block.get("structure_label")
        or tech.get("technical_summary")
        or "See timeframe panels for structure detail.",
        "load_command": f"python main.py chart-refresh --ticker {sym} --timeframe {sel}",
        "refresh_command": f"python main.py technicals-refresh --ticker {sym} --timeframe {sel}",
    }


def _price_location(rec) -> str:
    parts = []
    if rec.get("near_support"):
        parts.append("near support")
    if rec.get("near_resistance"):
        parts.append("near resistance")
    trend = str(rec.get("trend") or "").lower()
    if "bull" in trend:
        parts.append("bullish trend state")
    elif "bear" in trend:
        parts.append("bearish trend state")
    return ", ".join(parts) if parts else "structure location pending chart refresh"


def build_ticker_technicals(ticker: str, timeframes: Optional[List[str]] = None) -> Dict[str, Any]:
    rec = load_ticker_record(ticker) or {"ticker": ticker.upper()}
    return _build_technicals_tab(ticker.upper(), rec, timeframes=timeframes)


def _build_patterns_tab(sym, rec, timeframe: str = "1D", selected_tf: Optional[str] = None) -> Dict[str, Any]:
    from src.research.chart_cache import load_patterns_by_timeframe
    from src.research.pattern_qa import run_pattern_qa
    from src.research.timeframes import DEFAULT_TIMEFRAME, normalize_timeframe

    tf = normalize_timeframe(selected_tf or timeframe or DEFAULT_TIMEFRAME)
    mtf = load_patterns_by_timeframe(sym) or {}
    tf_block = (mtf.get("timeframes") or {}).get(tf) or {}
    patterns: List[Dict[str, Any]] = list(tf_block.get("patterns") or mtf.get("patterns") or [])

    if not patterns:
        try:
            from src.data_fetchers.ohlcv_cache import fetch_with_cache
            from src.research.chart_patterns import detect_chart_patterns

            df, _ = fetch_with_cache(sym, "6mo", "1d" if tf.upper() in ("1D", "1W", "1M") else "1h", prefer_cache=True)
            if df is not None and not df.empty:
                raw = detect_chart_patterns(df, sym, tf)
                from src.research.pattern_validity import enrich_patterns_with_validity

                price = float(rec.get("current_price") or 0) or None
                patterns = enrich_patterns_with_validity(raw, current_price=price)
        except Exception:
            pass

    qa = run_pattern_qa(sym, timeframe=tf) if mtf else {"result": "missing", "patterns_checked": 0}
    manual = load_artifact(sym, "manual_patterns.json") or {"patterns": []}
    scan_meta = {
        "timeframe": tf,
        "bars_scanned": tf_block.get("bars_scanned"),
        "chart_status": tf_block.get("chart_status"),
        "scan_reason": tf_block.get("scan_reason") or ("No patterns detected" if not patterns else f"{len(patterns)} candidate(s)"),
    }
    return {
        "source_status": "verified" if patterns else "partial",
        "timeframe": tf,
        "selected_timeframe": tf,
        "supported_timeframes": list(__import__("src.research.timeframes", fromlist=["SUPPORTED_TIMEFRAMES"]).SUPPORTED_TIMEFRAMES),
        "patterns": [p for p in patterns if p.get("timeframe", tf) == tf or not p.get("timeframe")][:20],
        "all_patterns_count": len(patterns),
        "manual_patterns": manual.get("patterns") or [],
        "pattern_qa_status": qa.get("result"),
        "pattern_qa_warnings": qa.get("warnings") or [],
        "scan_meta": scan_meta,
        "load_command": f"python main.py pattern-scan --ticker {sym} --timeframe {tf}",
        "qa_command": f"python main.py pattern-qa --ticker {sym} --timeframe {tf}",
    }


def build_ticker_patterns(ticker: str, timeframe: str = "1D") -> Dict[str, Any]:
    rec = load_ticker_record(ticker) or {"ticker": ticker.upper()}
    return _build_patterns_tab(ticker.upper(), rec, timeframe=timeframe)


def _build_strategy_tab(sym, rec, match) -> Dict[str, Any]:
    return {
        "source_status": "verified",
        **match,
        "backtest_command": f"python main.py strategy-backtest --ticker {sym}",
    }


def _build_risk_plan_tab(sym, rec) -> Dict[str, Any]:
    rp = rec.get("risk_plan") or load_artifact(sym, "risk_plan.json") or {}
    if not rp.get("target_price") and not rp.get("invalidation_price"):
        return {
            "source_status": "missing",
            "message": "No valid structural plan",
            "load_command": f"python main.py ticker-risk-plan --ticker {sym}",
        }
    entry = rp.get("entry_reference_price") or rp.get("current_price") or rec.get("current_price")
    return {
        "source_status": source_status_for_artifact(rp),
        "current_price": entry,
        "research_entry_zone": {
            "label": "Research Entry Zone — for manual review only",
            "low": rp.get("invalidation_price"),
            "high": entry,
            "note": "Not a trade instruction — structure reference only",
        },
        "target": rp.get("target_price"),
        "invalidation": rp.get("invalidation_price"),
        "estimated_rr": rp.get("estimated_rr") or rp.get("risk_reward_ratio"),
        "target_source": rp.get("target_source"),
        "invalidation_source": rp.get("invalidation_source"),
        "risk_label": rp.get("risk_label"),
        "block_reasons": rp.get("block_reasons") or [],
        "next_research_action": rp.get("next_research_action"),
    }


def _build_weekly_outlook_tab(
    sym: str,
    rec: Dict[str, Any],
    risk_plan_tab: Dict[str, Any],
    export: Dict[str, Any],
) -> Dict[str, Any]:
    from src.research.weekly_expectancy import compute_weekly_expectancy
    from src.ui.weekly_expectancy_chart import build_weekly_expectancy_chart

    rp = rec.get("risk_plan") or {}
    merged_risk = {
        **rp,
        "current_price": risk_plan_tab.get("current_price") or rec.get("current_price"),
        "target_price": risk_plan_tab.get("target") or rp.get("target_price"),
        "invalidation_price": risk_plan_tab.get("invalidation") or rp.get("invalidation_price"),
        "target_source": risk_plan_tab.get("target_source") or rp.get("target_source"),
        "invalidation_source": risk_plan_tab.get("invalidation_source") or rp.get("invalidation_source"),
    }
    expectancy = compute_weekly_expectancy(
        sym,
        rec,
        risk_plan=merged_risk,
        fundamentals_label=export.get("fundamentals_label"),
    )
    chart = build_weekly_expectancy_chart(sym, expectancy, height=380)
    expectancy["chart"] = chart
    expectancy["source_status"] = chart.get("status") if expectancy.get("source_status") != "missing" else "missing"
    if chart.get("status") != "ok" and expectancy.get("source_status") == "ok":
        expectancy["chart_status"] = chart.get("status")
    return expectancy


def _build_historical_thesis_tab(
    sym: str,
    rec: Dict[str, Any],
    weekly_outlook: Dict[str, Any],
) -> Dict[str, Any]:
    from src.research.analyst_synthesis import build_analyst_synthesis
    from src.ui.analyst_synthesis_charts import build_analyst_synthesis_charts

    synthesis = build_analyst_synthesis(sym, rec, weekly_expectancy=weekly_outlook)
    charts = build_analyst_synthesis_charts(sym, synthesis, expectancy=weekly_outlook, height=300)
    synthesis["charts"] = charts
    return synthesis


def _build_chart_panel(
    sym,
    rec,
    patterns_tab: Dict[str, Any],
    risk_plan_tab: Dict[str, Any],
    timeframe: str = "1D",
) -> Dict[str, Any]:
    from src.ui.ticker_chart import build_ticker_chart

    key_levels = rec.get("key_levels") if isinstance(rec.get("key_levels"), dict) else {}
    levels = {
        "target": risk_plan_tab.get("target"),
        "invalidation": risk_plan_tab.get("invalidation"),
        "support": key_levels.get("support") or [],
        "resistance": key_levels.get("resistance") or [],
    }
    all_patterns = list(patterns_tab.get("patterns") or []) + list(patterns_tab.get("manual_patterns") or [])
    return build_ticker_chart(sym, timeframe=timeframe, levels=levels, patterns=all_patterns)


def build_ticker_chart_payload(ticker: str, timeframe: str = "1D") -> Dict[str, Any]:
    from src.ui.ticker_chart import build_ticker_chart

    sym = ticker.upper()
    rec = load_ticker_record(sym) or {"ticker": sym}
    patterns = _build_patterns_tab(sym, rec, timeframe=timeframe)
    risk = _build_risk_plan_tab(sym, rec)
    key_levels = rec.get("key_levels") if isinstance(rec.get("key_levels"), dict) else {}
    return build_ticker_chart(
        sym,
        timeframe=timeframe,
        levels={
            "target": risk.get("target"),
            "invalidation": risk.get("invalidation"),
            "support": key_levels.get("support") or [],
            "resistance": key_levels.get("resistance") or [],
        },
        patterns=list(patterns.get("patterns") or []) + list(patterns.get("manual_patterns") or []),
    )


def _build_news_tab(sym, rec) -> Dict[str, Any]:
    from src.research.news_impact import score_news_item
    from src.research.ticker_data import load_artifact

    items: List[Dict[str, Any]] = []

    def _ingest(raw_list: List[Any]) -> None:
        for n in raw_list[:12]:
            if not isinstance(n, dict):
                continue
            raw = {
                "headline": n.get("headline") or n.get("title"),
                "date": n.get("datetime") or n.get("date") or n.get("publishedAt"),
                "source": n.get("source"),
                "sentiment": n.get("sentiment"),
                "catalyst_type": n.get("category") or n.get("catalyst_type") or "news",
                "thesis_impact": n.get("thesis_impact"),
                "confirms_setup": n.get("confirms_setup"),
                "price_reacted": n.get("price_reacted"),
                "volume_expanded": n.get("volume_expanded"),
            }
            if raw.get("headline"):
                items.append(score_news_item(raw, rec))

    cached = load_artifact(sym, "news.json") or {}
    _ingest(cached.get("items") or [])

    if not items:
        cat = (rec.get("analyst_reports") or {}).get("catalyst") or {}
        news_raw = rec.get("latest_news") or cat.get("major_news") or []
        if isinstance(news_raw, list):
            _ingest(news_raw)

    if not items:
        try:
            from src.data.datafill.refresh_catalysts import load_catalyst_cache

            cat_cache = load_catalyst_cache(sym) or {}
            _ingest(cat_cache.get("major_news") or [])
        except Exception:
            pass

    high = sum(1 for i in items if i.get("impact_label") == "HIGH_IMPACT")
    return {
        "source_status": "verified" if items else "missing",
        "items": items,
        "impact_summary": {
            "high_impact_count": high,
            "medium_impact_count": sum(1 for i in items if i.get("impact_label") == "MEDIUM_IMPACT"),
            "manual_review_count": sum(1 for i in items if i.get("manual_review_required")),
        },
        "load_command": f"python main.py refresh-catalysts --tickers {sym} --safe",
        "refresh_command": f"python main.py ticker-refresh --ticker {sym} --safe",
    }


def _build_earnings_tab(sym, rec) -> Dict[str, Any]:
    try:
        from src.earnings_intelligence.engine import build_earnings_document

        doc = build_earnings_document(sym, rec, use_cache=True)
        d = doc.to_dict() if hasattr(doc, "to_dict") else {}
        if not doc.available:
            return {
                "source_status": "missing",
                "message": "insufficient verified earnings intelligence",
                "load_command": f"python main.py earnings-intel --ticker {sym} --latest",
            }
        return {
            "source_status": "verified" if doc.confidence != "low" else "partial",
            "summary": doc.research_summary,
            "earnings_date": doc.earnings_date or rec.get("next_earnings_date"),
            "guidance_notes": doc.guidance_comment,
            "management_commentary": doc.management_tone_label,
            "key_themes": [doc.key_opportunities] if doc.key_opportunities else [],
            "analyst_qa_themes": doc.analyst_questions_summary,
            "post_earnings_reaction": doc.earnings_quality_label,
            "sources_used": doc.sources_used,
        }
    except Exception as exc:
        return {
            "source_status": "missing",
            "message": str(exc)[:160],
            "load_command": f"python main.py earnings-intel --ticker {sym} --latest",
        }


def _build_analysts_tab(sym, rec, export) -> Dict[str, Any]:
    fund = (rec.get("analyst_reports") or {}).get("fundamentals") or {}
    analyst_target = fund.get("analyst_price_target") or fund.get("price_target")
    rp = rec.get("risk_plan") or {}
    system_target = rp.get("target_price")
    return {
        "source_status": "partial" if analyst_target else "missing",
        "analyst_view": {
            "ratings": fund.get("analyst_ratings"),
            "price_target_range": analyst_target,
            "consensus_trend": fund.get("consensus_trend"),
            "bullish_themes": fund.get("bullish_analyst_themes") or [],
            "bearish_themes": fund.get("bearish_analyst_themes") or [],
            "note": "External analyst opinion — not used as system target",
        },
        "system_view": {
            "target": system_target,
            "target_source": rp.get("target_source"),
            "invalidation": rp.get("invalidation_price"),
            "risk_label": rp.get("risk_label"),
        },
        "where_they_agree": _analyst_agreement(analyst_target, system_target),
        "where_they_conflict": _analyst_conflict(analyst_target, system_target),
        "analyst_target_not_system_target": True,
    }


def _analyst_agreement(analyst_tgt, system_tgt) -> List[str]:
    if analyst_tgt and system_tgt:
        try:
            if abs(float(analyst_tgt) - float(system_tgt)) / float(system_tgt) < 0.15:
                return ["Structural system target broadly aligned with analyst consensus range"]
        except (TypeError, ValueError, ZeroDivisionError):
            pass
    return ["Insufficient overlap data — manual review required"]


def _analyst_conflict(analyst_tgt, system_tgt) -> List[str]:
    if analyst_tgt and system_tgt:
        try:
            if abs(float(analyst_tgt) - float(system_tgt)) / float(system_tgt) >= 0.15:
                return ["Analyst price target differs from structure-based system target"]
        except (TypeError, ValueError, ZeroDivisionError):
            pass
    return []


def _build_ai_thesis_tab(sym, rec) -> Dict[str, Any]:
    thesis = load_artifact(sym, "ai_thesis.json") or {}
    brief = load_artifact(sym, "ai_research_brief.json") or {}
    ev = load_artifact(sym, "ai_evaluation.json") or {}
    packet = load_artifact(sym, "ai_evidence_packet.json") or load_artifact(sym, "llm_research_packet.json") or {}

    if not thesis and not brief and not ev:
        return {
            "source_status": "missing",
            "message": "AI research layer not generated yet.",
            "load_command": f"python main.py ai-evidence-packet --ticker {sym} --save",
            "refresh_commands": [
                f"python main.py ai-evidence-packet --ticker {sym} --save",
                f"python main.py ai-research-brief --ticker {sym}",
                f"python main.py ai-thesis-refresh --ticker {sym}",
            ],
        }

    src = thesis or brief or ev
    mode = src.get("mode") or src.get("evaluation_mode") or "rules_only"
    return {
        "source_status": "verified" if thesis or brief else "partial",
        "final_research_label": src.get("research_label") or src.get("final_research_label") or "Manual Review Required",
        "ai_research_brief": src.get("ai_research_brief") or src.get("summary") or "",
        "evidence_used": src.get("evidence_used") or src.get("key_evidence") or [],
        "bullish_thesis": src.get("bullish_case") or src.get("bullish_thesis") or src.get("bullish_summary"),
        "bearish_thesis": src.get("bearish_case") or src.get("bearish_thesis") or src.get("bearish_summary"),
        "neutral_thesis": src.get("neutral_case") or src.get("neutral_thesis"),
        "technical_interpretation": src.get("technical_interpretation") or src.get("technical_thesis"),
        "options_interpretation": src.get("options_interpretation"),
        "news_interpretation": src.get("news_catalyst_interpretation") or src.get("news_interpretation"),
        "earnings_analyst_interpretation": src.get("earnings_analyst_interpretation"),
        "confluence_explanation": src.get("confluence_explanation"),
        "conflicts": src.get("conflicts") or [],
        "what_would_confirm": src.get("what_would_confirm") or "; ".join(src.get("manual_review_checklist") or [])[:400],
        "what_would_invalidate": src.get("what_would_invalidate") or "; ".join(src.get("conflicts") or [])[:400],
        "missing_data": src.get("missing_evidence") or src.get("missing_data") or packet.get("missing_data") or [],
        "manual_review_items": src.get("manual_review_checklist") or src.get("manual_review_items") or [],
        "evaluation_mode": mode,
        "model_used": src.get("model_used") or ("rules-only" if mode == "rules_only" else mode),
        "guardrail_status": src.get("guardrail_status") or "unknown",
        "guardrail_warnings": src.get("guardrail_warnings") or [],
        "evidence_packet_freshness": packet.get("generated_at") or "",
        "generated_at": src.get("generated_at") or "",
        "confidence_label": src.get("confidence_label") or "",
        "manual_review_required": src.get("manual_review_required", True),
        "load_command": f"python main.py ai-thesis-refresh --ticker {sym}",
        "refresh_commands": [
            f"python main.py ai-evidence-packet --ticker {sym} --save",
            f"python main.py ai-research-brief --ticker {sym} --mode rules-only",
            f"python main.py ai-thesis-refresh --ticker {sym}",
        ],
    }


def _build_journal_tab(sym) -> Dict[str, Any]:
    try:
        from src.research.outcome_journal import show_ticker_journal

        data = show_ticker_journal(sym)
        return {"source_status": "verified" if data.get("entries") else "partial", **data}
    except Exception:
        return {
            "source_status": "missing",
            "entries": [],
            "load_command": f"python main.py journal-list --ticker {sym}",
        }


def _build_confluence_tab(sym: str, rec) -> Dict[str, Any]:
    from src.research.confluence_engine import build_confluence_tab_payload

    return build_confluence_tab_payload(sym, record=rec)


def _confluence_overview_score(sym: str):
    from src.research.ticker_data import load_artifact

    c = load_artifact(sym, "confluence.json") or {}
    if not c:
        return "—"
    return f"{c.get('confluence_score')} ({c.get('confluence_label')})"


def _setup_quality_overview(sym: str) -> str:
    from src.research.ticker_data import load_artifact

    s = load_artifact(sym, "setup_quality.json") or {}
    return s.get("setup_quality_label") or "INSUFFICIENT_DATA"


def _earnings_options_overview(sym: str) -> str:
    from src.research.ticker_data import load_artifact

    c = load_artifact(sym, "confluence.json") or {}
    return (c.get("earnings_options") or {}).get("earnings_options_status") or "NO_EARNINGS_DATA"


def _build_options_tab(sym: str, rec) -> Dict[str, Any]:
    from src.research.options_chain import build_options_tab_payload

    return build_options_tab_payload(sym, record=rec)


def _options_overview_badge(sym: str) -> str:
    from src.research.ticker_data import load_artifact

    strategy = load_artifact(sym, "options_strategy_match.json") or {}
    label = strategy.get("strategy_label")
    if not label:
        research = load_artifact(sym, "options_research.json")
        if not research or research.get("status") == "missing":
            return "Options data not loaded"
        label = (research.get("strategy_match") or {}).get("strategy_label")
    if label == "STRONG_RESEARCH_MATCH":
        return "Options Research Candidate"
    if label == "MODERATE_RESEARCH_MATCH":
        return "Contract Watchlist"
    if label == "WEAK_RESEARCH_MATCH":
        return "Liquidity Screen — manual review"
    return "No valid options research"


def _persist_tab_artifacts(sym: str, payload: Dict[str, Any]) -> None:
    save_artifact(sym, "profile.json", {"overview": payload.get("overview"), "source_status": "verified"})
    save_artifact(sym, "fundamentals.json", {**payload.get("company", {}), "source_status": payload.get("company", {}).get("source_status")})
    save_artifact(sym, "technicals.json", payload.get("technicals") or {})
    save_artifact(sym, "patterns.json", payload.get("patterns") or {})
    save_artifact(sym, "strategy_backtests.json", payload.get("strategy_backtest") or {})
    if payload.get("risk_plan"):
        save_artifact(sym, "risk_plan.json", payload.get("risk_plan"))
    save_artifact(sym, "news.json", payload.get("news_catalysts") or {})
    save_artifact(sym, "earnings_intel.json", payload.get("earnings_intel") or {})
    save_artifact(sym, "analysts.json", payload.get("analysts") or {})
    save_artifact(sym, "ai_thesis.json", payload.get("ai_thesis") or {})
    save_artifact(sym, "journal.json", payload.get("journal") or {})


def run_ticker_full_report(ticker: str, *, safe: bool = True) -> Dict[str, Any]:
    refresh = refresh_ticker_safe(ticker) if safe else refresh_ticker_safe(ticker)
    page = build_ticker_page_payload(ticker, persist=True)
    payload = {
        "title": f"ThesisIQ Ticker Full Report — {ticker.upper()}",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "refresh": refresh,
        "page": page,
        "research_only": True,
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    sym = ticker.upper()
    json_path = REPORTS / f"ticker_full_report_{sym}_{ts}.json"
    md_path = REPORTS / f"ticker_full_report_{sym}_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(f"# Ticker Full Report — {sym}\n\nStatus: {page.get('final_research_status')}\n", encoding="utf-8")
    payload["report_paths"] = {"json": str(json_path), "markdown": str(md_path)}
    return payload


def assert_research_language(text: str) -> bool:
    lower = text.lower()
    return not any(p in lower for p in FORBIDDEN_PHRASES)
