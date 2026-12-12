"""TERMINAL-4 — confluence engine orchestrator."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.research.confluence_scoring import (
    apply_penalties,
    confluence_label,
    load_confluence_config,
    score_earnings_timing,
    score_fundamentals,
    score_news_impact,
    score_options_quality,
    score_pattern_validity,
    score_risk_plan_quality,
    score_source_quality,
    score_strategy_match_component,
    score_technical_structure,
    weighted_confluence_score,
)
from src.research.earnings_options_confluence import evaluate_earnings_options_confluence
from src.research.setup_quality import evaluate_setup_quality
from src.research.ticker_data import load_artifact, save_artifact


def evaluate_confluence(
    ticker: str,
    *,
    record: Optional[Dict[str, Any]] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    """Compute full confluence payload for one ticker."""
    from src.app.ticker_terminal import load_ticker_record
    from src.research.strategy_match_engine import evaluate_strategy_match

    sym = ticker.upper().strip()
    rec = record or load_ticker_record(sym)
    if not rec:
        return _insufficient_payload(sym, "No ticker record — run ticker-refresh")

    cfg = load_confluence_config()
    match = evaluate_strategy_match(rec)
    options_match = load_artifact(sym, "options_strategy_match.json") or {}
    options_research = load_artifact(sym, "options_research.json") or {}
    manual_patterns = load_artifact(sym, "manual_patterns.json") or {}
    patterns_data = load_artifact(sym, "patterns.json") or {}

    patterns: List[Dict[str, Any]] = list(patterns_data.get("patterns") or [])
    if not patterns:
        try:
            from src.app.ticker_terminal import build_ticker_patterns

            patterns = (build_ticker_patterns(sym).get("patterns") or []) + (build_ticker_patterns(sym).get("manual_patterns") or [])
        except Exception:
            patterns = list(manual_patterns.get("patterns") or [])

    earnings_conf = evaluate_earnings_options_confluence(rec, options_match=options_match, options_research=options_research)
    news_items = _news_items(rec)

    tech_score, tech_notes = score_technical_structure(rec)
    rp_score, rp_blockers, _ = score_risk_plan_quality(rec)
    strat_score = score_strategy_match_component(match)
    pat_score, pat_notes = score_pattern_validity(patterns)
    opt_score, opt_notes = score_options_quality(options_match or None)
    fund_score, fund_notes = score_fundamentals(rec)
    src_score, src_notes = score_source_quality(rec)
    earn_score, earn_notes = score_earnings_timing(earnings_conf)
    news_score, _ = score_news_impact(news_items)

    components = {
        "technical_structure": tech_score,
        "risk_plan_quality": rp_score,
        "strategy_match": strat_score,
        "pattern_validity": pat_score,
        "options_quality": opt_score,
        "earnings_catalyst_timing": earn_score,
        "fundamentals": fund_score,
        "source_quality": src_score,
    }
    base = weighted_confluence_score(components, cfg=cfg)

    penalty_keys: List[str] = []
    blockers: List[str] = list(rp_blockers)
    missing: List[str] = []
    conflicts: List[str] = []
    strengths: List[str] = []

    if not options_match and not options_research.get("status") == "ok":
        penalty_keys.append("missing_options_data")
        missing.append("options_research")
    if "poor_liquidity" in opt_notes:
        penalty_keys.append("poor_liquidity")
        blockers.append("poor_liquidity")
    if "invalidated_pattern" in pat_notes:
        penalty_keys.append("invalidated_pattern")
        conflicts.append("Pattern invalidated")
    if earnings_conf.get("earnings_options_status") == "EARNINGS_TOO_CLOSE":
        penalty_keys.append("earnings_too_close")
        conflicts.append("Earnings/catalyst timing risk")
    if "weak_fundamentals" in fund_notes:
        penalty_keys.append("weak_fundamentals")
    if "stale_price_data" in src_notes:
        penalty_keys.append("stale_price_data")
        missing.append("fresh_price_data")
    if "no_valid_risk_plan" in rp_blockers:
        penalty_keys.append("no_valid_risk_plan")

    sample = int((rec.get("analyst_reports") or {}).get("backtest", {}).get("sample_size") or rec.get("historical_sample_size") or 0)
    if sample < 8:
        penalty_keys.append("insufficient_backtest_sample")
        missing.append("backtest_sample")

    hard_blocks = list(rec.get("top5_block_reasons") or (rec.get("risk_plan") or {}).get("block_reasons") or [])
    if hard_blocks or not rec.get("trade_allowed", True):
        penalty_keys.append("evidence_gate_block")
        blockers.append("evidence_gate_block")
        blockers.extend(hard_blocks[:5])

    if strat_score < 40 and tech_score < 45:
        penalty_keys.append("conflicting_trend")
        conflicts.append("Weak strategy match vs structure")

    final_score = apply_penalties(base, penalty_keys, cfg=cfg)

    if tech_score >= 70:
        strengths.append("Technical structure")
    if rp_score >= 65:
        strengths.append("Risk plan quality")
    if strat_score >= 60:
        strengths.append("Strategy match")
    if pat_score >= 60:
        strengths.append("Pattern validity")
    if opt_score >= 55:
        strengths.append("Options research quality")

    label = confluence_label(final_score, blockers=blockers, missing=missing, cfg=cfg)
    manual = label != "HIGH_CONFLUENCE_RESEARCH" or bool(blockers) or bool(missing)

    pattern_summary = {
        "count": len(patterns),
        "has_breakout": any("breakout" in str(p.get("pattern_name") or "").lower() for p in patterns),
        "active": sum(1 for p in patterns if str(p.get("status") or "").lower() not in ("invalidated", "expired")),
    }

    payload = {
        "ticker": sym,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "confluence_score": final_score,
        "confluence_label": label,
        "score_breakdown": components,
        "base_weighted_score": base,
        "penalties_applied": penalty_keys,
        "primary_strengths": strengths,
        "primary_conflicts": conflicts,
        "blockers": blockers,
        "missing_data": missing,
        "pattern_summary": pattern_summary,
        "strategy_match_score": strat_score,
        "strategy_confidence": match.get("strategy_confidence"),
        "options_research_label": options_match.get("strategy_label"),
        "earnings_options": earnings_conf,
        "news_impact_avg": news_score,
        "next_research_action": _next_action(sym, blockers, missing),
        "manual_review_required": manual,
        "explanation": _explain(final_score, label, strengths, conflicts, blockers),
        "research_only": True,
    }

    setup = evaluate_setup_quality(payload, rec, earnings_conf=earnings_conf)
    if persist:
        save_artifact(sym, "confluence.json", payload)
        save_artifact(sym, "setup_quality.json", setup)

    payload["setup_quality"] = setup
    return payload


def _news_items(rec: Dict[str, Any]) -> List[Dict[str, Any]]:
    try:
        from src.research.news_impact import score_news_item

        raw = rec.get("latest_news") or []
        return [score_news_item(n, rec) for n in raw[:8] if isinstance(n, dict)]
    except Exception:
        return []


def _next_action(sym: str, blockers: List[str], missing: List[str]) -> str:
    if "no_valid_risk_plan" in blockers:
        return f"python main.py ticker-risk-plan --ticker {sym}"
    if "missing_options_data" in missing or "options_research" in missing:
        return f"python main.py options-research --ticker {sym} --min-dte 90 --max-dte 180"
    if "evidence_gate_block" in blockers:
        return f"python main.py ticker-refresh --ticker {sym} --safe"
    return f"python main.py confluence-report --tickers {sym}"


def _explain(score, label, strengths, conflicts, blockers) -> str:
    parts = [f"Confluence {score}/100 ({label})."]
    if strengths:
        parts.append(f"Strengths: {', '.join(strengths[:4])}.")
    if conflicts:
        parts.append(f"Thesis conflicts: {', '.join(conflicts[:3])}.")
    if blockers:
        parts.append(f"Blockers: {', '.join(blockers[:3])}.")
    parts.append("Research-only — not a trade signal.")
    return " ".join(parts)


def _insufficient_payload(sym: str, msg: str) -> Dict[str, Any]:
    return {
        "ticker": sym,
        "confluence_score": 0,
        "confluence_label": "INSUFFICIENT_DATA",
        "missing_data": ["ticker_record"],
        "blockers": [],
        "primary_strengths": [],
        "primary_conflicts": [],
        "explanation": msg,
        "next_research_action": f"python main.py ticker-refresh --ticker {sym} --safe",
        "manual_review_required": True,
        "research_only": True,
    }


def build_confluence_tab_payload(ticker: str, record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    sym = ticker.upper()
    conf = load_artifact(sym, "confluence.json")
    setup = load_artifact(sym, "setup_quality.json")
    if not conf:
        fresh = evaluate_confluence(sym, record=record, persist=False)
        conf = fresh
        setup = fresh.get("setup_quality") or {}
    return {
        "source_status": "verified" if conf.get("confluence_score", 0) > 0 else "missing",
        **conf,
        "setup_quality": setup,
        "refresh_command": f"python main.py confluence-report --tickers {sym}",
        "disclaimer": "Confluence Score — research alignment only, not a trade signal.",
        "research_only": True,
    }
