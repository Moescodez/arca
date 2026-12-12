"""TERMINAL-8 — AI research pipeline orchestration."""

from __future__ import annotations

import json
import hashlib
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.ai.ai_output_verifier import verify_ai_output
from src.ai.evidence_compiler import compile_evidence_packet, load_evidence_packet, save_evidence_packet
from src.ai.llm_cache import cache_key, get_cached, set_cached
from src.ai.llm_cost_control import can_call, cost_report, record_call
from src.ai.llm_guardrails import apply_llm_guardrails
from src.ai.model_router import call_model
from src.ai.output_schemas import AIResearchBrief, ConfluenceExplanation, NewsDigestReview, OptionsResearchReview, TickerThesisReview, validate_output_dict
from src.ai.prompt_registry import build_prompt
from src.ai.provider_registry import is_llm_enabled, resolve_model_alias
from src.research.ticker_data import save_artifact


def _rules_brief(packet: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic research brief without LLM."""
    sym = packet.get("ticker") or ""
    missing = packet.get("missing_data") or []
    sections = packet.get("sections") or {}
    gate = packet.get("evidence_gate_status") or "unknown"

    strengths = []
    for k, sec in sections.items():
        if isinstance(sec, dict) and sec.get("missing_or_available") == "available":
            strengths.append(f"{k} ({sec.get('source', 'internal')})")

    conf_label = "INSUFFICIENT_EVIDENCE" if len(missing) > 4 else "LOW_CONFIDENCE_MISSING_DATA" if missing else "MODERATE_CONFIDENCE_SOURCE_GROUNDED"

    tech = (sections.get("technicals") or {}).get("value")
    opts = (sections.get("options_research") or {}).get("value")
    news = (sections.get("news") or {}).get("value")
    conf = (sections.get("confluence") or {}).get("value")

    brief = AIResearchBrief(
        ticker=sym,
        summary=f"Rules-only research brief for {sym}. Evidence gate: {gate}. "
        f"{len(strengths)} sections available, {len(missing)} missing.",
        bullish_case="Review available technical and confluence evidence for bullish alignment." if tech else "Insufficient technical data for bullish case.",
        bearish_case="Review risk plan invalidation and bear case from fundamentals if present.",
        neutral_case="Manual review required when evidence is partial.",
        key_evidence=strengths[:10],
        missing_evidence=missing,
        conflicts=[],
        confidence_label=conf_label,
        manual_review_required=bool(missing) or gate != "OPEN",
        evidence_gate_status=gate,
        mode="rules_only",
        model_used="rules-only",
        guardrail_status="ok",
        research_label="Manual Review Required" if missing or gate != "OPEN" else "Research Candidate",
        source_references=[{k: sec.get(k, "") for k in ("source", "source_type", "artifact_path", "freshness")} | {"section": name}
                           for name, sec in sections.items() if isinstance(sec, dict) and sec.get("missing_or_available") == "available"],
        technical_interpretation=str(tech)[:500] if tech else "Technicals missing — run ticker-technicals.",
        options_interpretation=str(opts)[:400] if opts else "Options data missing — does not block company research.",
        news_interpretation="News digest available." if news else "News stale or missing.",
        confluence_explanation=str(conf)[:400] if conf else "Confluence not computed.",
        manual_review_checklist=[f"Refresh missing: {m}" for m in missing[:6]],
        evidence_packet_freshness=packet.get("generated_at") or "",
        provider_status="RULES_ONLY",
    )
    return brief.to_dict()


def _merge_llm(base: Dict[str, Any], llm: Dict[str, Any], meta: Dict[str, Any]) -> Dict[str, Any]:
    out = {**base, **{k: v for k, v in llm.items() if v}}
    for field in ("ticker", "evidence_gate_status", "missing_evidence", "research_label"):
        out[field] = base.get(field)
    if base.get("manual_review_required"):
        out["manual_review_required"] = True
    out["mode"] = "hybrid" if base.get("mode") == "rules_only" else "llm"
    out["model_used"] = meta.get("model") or meta.get("alias") or "unknown"
    return validate_output_dict(out)


def run_ai_research_brief(
    ticker: str,
    *,
    mode: str = "auto",
    alias: str = "standard",
    use_cache: bool = True,
) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    packet = load_evidence_packet(sym) or compile_evidence_packet(sym)
    prompt_name = "ticker_research_brief"
    effective_mode = mode
    if mode == "auto":
        effective_mode = "llm" if is_llm_enabled() else "rules-only"
    if effective_mode == "rules_only":
        effective_mode = "rules-only"
    spec = resolve_model_alias(alias)
    identity = f"{alias}:{effective_mode}:{spec['provider']}:{spec['model']}"
    prompt_digest = hashlib.sha256(build_prompt(prompt_name, "").encode()).hexdigest()[:16]
    key = cache_key(sym, packet_hash=packet.get("packet_hash", ""), prompt_name=prompt_name,
                    model_alias=identity, prompt_version=f"2.0:{prompt_digest}")

    if use_cache:
        cached = get_cached(sym, key)
        if cached and cached.get("brief"):
            return cached["brief"]

    rules = _rules_brief(packet)
    if effective_mode in ("rules-only", "rules_only"):
        result = rules
        result["provider_status"] = "RULES_ONLY"
    else:
        if not is_llm_enabled():
            rules["provider_status"] = "LLM_UNAVAILABLE"
            rules["guardrail_warnings"] = ["LLM mode requested but THESIQ_LLM_ENABLED is false"]
            return rules
        ok, reason = can_call()
        if not ok:
            rules["provider_status"] = reason
            rules["guardrail_warnings"] = [reason]
            return rules
        prompt = build_prompt(prompt_name, json.dumps(packet, default=str)[:80000])
        llm_out, status, meta = call_model(prompt, alias=alias)
        if llm_out and status == "LLM_OK":
            result = _merge_llm(rules, llm_out, meta)
            result["provider_status"] = status
            usage = meta.get("usage") or {}
            record_call(model_alias=alias, prompt_tokens=usage.get("prompt_tokens") or 0, completion_tokens=usage.get("completion_tokens") or 0)
        else:
            result = rules
            result["provider_status"] = status
            result["mode"] = "rules_only"
            result["guardrail_warnings"] = [status]

    result, _, gstatus = apply_llm_guardrails(result, packet)
    if gstatus == "RULES_ONLY_FALLBACK":
        result = _rules_brief(packet)
        result["guardrail_status"] = gstatus

    save_artifact(sym, "ai_research_brief.json", result)
    if use_cache:
        set_cached(sym, key, {"brief": result, "packet_hash": packet.get("packet_hash")})
    return result


def run_ai_thesis_refresh(ticker: str, *, mode: str = "auto") -> Dict[str, Any]:
    sym = ticker.upper().strip()
    brief = run_ai_research_brief(sym, mode=mode)
    packet = load_evidence_packet(sym) or compile_evidence_packet(sym)

    thesis = TickerThesisReview(
        ticker=sym,
        summary=brief.get("summary", ""),
        ai_research_brief=brief.get("summary", ""),
        bullish_case=brief.get("bullish_case", ""),
        bearish_case=brief.get("bearish_case", ""),
        neutral_case=brief.get("neutral_case", ""),
        evidence_used=brief.get("key_evidence") or [],
        missing_evidence=brief.get("missing_evidence") or [],
        conflicts=brief.get("conflicts") or [],
        technical_interpretation=brief.get("technical_interpretation", ""),
        options_interpretation=brief.get("options_interpretation", ""),
        news_catalyst_interpretation=brief.get("news_interpretation", ""),
        earnings_analyst_interpretation=brief.get("earnings_analyst_interpretation", ""),
        confluence_explanation=brief.get("confluence_explanation", ""),
        manual_review_checklist=brief.get("manual_review_checklist") or [],
        confidence_label=brief.get("confidence_label", "RULES_ONLY"),
        manual_review_required=brief.get("manual_review_required", True),
        evidence_gate_status=brief.get("evidence_gate_status", ""),
        mode=brief.get("mode", "rules_only"),
        model_used=brief.get("model_used", "rules-only"),
        guardrail_status=brief.get("guardrail_status", "ok"),
        guardrail_warnings=brief.get("guardrail_warnings") or [],
        source_references=brief.get("source_references") or [],
    ).to_dict()

    thesis, _, _ = apply_llm_guardrails(thesis, packet)
    save_artifact(sym, "ai_thesis.json", thesis)

    # Backward compat with ai_evaluation.json
    save_artifact(sym, "ai_evaluation.json", {
        "ticker": sym,
        "final_research_label": brief.get("research_label") or "Manual Review Required",
        "evaluation_mode": thesis.get("mode", "rules_only"),
        "bullish_summary": thesis.get("bullish_case"),
        "bearish_summary": thesis.get("bearish_case"),
        "what_would_confirm": "; ".join(thesis.get("manual_review_checklist") or [])[:500],
        "what_would_invalidate": "; ".join(thesis.get("conflicts") or [])[:500],
        "missing_fields": thesis.get("missing_evidence") or [],
        "guardrail_warnings": thesis.get("guardrail_warnings") or [],
        "research_only": True,
        "updated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    })
    return thesis


def run_ai_freshness_check(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    packet = load_evidence_packet(sym) or compile_evidence_packet(sym)
    sections = packet.get("sections") or {}
    stale = []
    missing_core = []

    for name in ("price_snapshot", "technicals", "news", "options_research", "earnings_intel", "analysts"):
        sec = sections.get(name) or {}
        if sec.get("missing_or_available") == "missing":
            missing_core.append(name)
        elif sec.get("freshness") in ("missing", "unknown", ""):
            stale.append(name)

    brief = load_artifact_safe(sym, "ai_research_brief.json")
    brief_ts = (brief or {}).get("generated_at") or ""

    if missing_core:
        label = "NOT_READY_MISSING_CORE_DATA"
    elif stale:
        label = "READY_WITH_STALE_WARNINGS"
    else:
        label = "READY_FOR_AI_REVIEW"

    return {
        "ticker": sym,
        "freshness_label": label,
        "missing_core": missing_core,
        "stale_sections": stale,
        "evidence_packet_timestamp": packet.get("generated_at"),
        "llm_output_timestamp": brief_ts,
        "research_only": True,
    }


def load_artifact_safe(sym: str, name: str) -> Optional[Dict[str, Any]]:
    from src.research.ticker_data import load_artifact
    return load_artifact(sym, name)


def run_ai_news_brief(ticker: str, *, lookback_hours: int = 24, mode: str = "auto") -> Dict[str, Any]:
    sym = ticker.upper().strip()
    packet = load_evidence_packet(sym) or compile_evidence_packet(sym)
    news_sec = (packet.get("sections") or {}).get("news") or {}
    news_val = news_sec.get("value") or {}
    items = news_val.get("items") or [] if isinstance(news_val, dict) else []

    review = NewsDigestReview(
        ticker=sym,
        summary=f"News digest: {len(items)} items in cache (lookback {lookback_hours}h metadata).",
        thesis_impact="Review impact labels per source-tagged item.",
        metadata_only=len(items) == 0,
        missing_evidence=["news"] if not items else [],
        mode="rules_only",
        confidence_label="LOW_CONFIDENCE_MISSING_DATA" if not items else "MODERATE_CONFIDENCE_SOURCE_GROUNDED",
        manual_review_required=not items,
    )
    if items:
        clusters = []
        for i in items[:8]:
            clusters.append({
                "headline": i.get("headline"),
                "source_tag": i.get("source") or i.get("source_tag") or "unknown",
                "impact": i.get("impact_label"),
                "thesis_effect": i.get("thesis_effect"),
            })
        review.cluster_summaries = clusters
        review.source_references = [f"news.items[{i}]" for i in range(min(len(items), 5))]

    result = review.to_dict()
    if mode == "llm" and is_llm_enabled() and items:
        ok, _ = can_call()
        if ok:
            prompt = build_prompt("news_digest_synthesis", json.dumps(packet, default=str)[:60000])
            llm, status, meta = call_model(prompt, alias="fast")
            if llm:
                result.update({k: v for k, v in llm.items() if v})
                result["mode"] = "hybrid"
                result["model_used"] = meta.get("model", "")
    result, _, _ = apply_llm_guardrails(result, packet)
    save_artifact(sym, "ai_news_brief.json", result)
    return result


def run_ai_options_review(ticker: str, *, mode: str = "auto") -> Dict[str, Any]:
    sym = ticker.upper().strip()
    packet = load_evidence_packet(sym) or compile_evidence_packet(sym)
    opts = ((packet.get("sections") or {}).get("options_research") or {}).get("value") or {}

    review = OptionsResearchReview(
        ticker=sym,
        summary="Options research review from cached options_research artifact.",
        liquidity_summary=str(opts.get("provider_status") or opts.get("liquidity_label") or "missing"),
        dte_fit=str(opts.get("preferred_dte_range") or "—"),
        missing_evidence=["options_research"] if not opts else [],
        manual_review_required=True,
        mode="rules_only",
    )
    if isinstance(opts, dict) and opts:
        review.best_candidates = (opts.get("best_research_contracts") or [])[:5]
        review.rejected_contracts = (opts.get("rejected_contracts") or [])[:5]
        review.spread_risk = "Review bid-ask spread in rejected contracts list."
        review.earnings_risk = str((opts.get("data_gaps") or ["check earnings timing"])[0])
        review.manual_review_checklist = ["Manual review required — no contract recommendations."]

    result = review.to_dict()
    result, _, _ = apply_llm_guardrails(result, packet)
    save_artifact(sym, "ai_options_review.json", result)
    return result


def run_ai_confluence_explain(ticker: str, *, mode: str = "auto") -> Dict[str, Any]:
    sym = ticker.upper().strip()
    packet = load_evidence_packet(sym) or compile_evidence_packet(sym)
    conf = ((packet.get("sections") or {}).get("confluence") or {}).get("value") or {}

    expl = ConfluenceExplanation(
        ticker=sym,
        confluence_score=str(conf.get("confluence_score") or "—"),
        summary=str(conf.get("explanation") or "Confluence data missing."),
        why_high_or_low=str(conf.get("confluence_label") or ""),
        what_agrees=list(conf.get("primary_strengths") or [])[:6],
        what_blocks_promotion=list(conf.get("blockers") or [])[:6],
        would_improve_confidence=list(conf.get("missing_data") or [])[:6],
        missing_evidence=["confluence"] if not conf else [],
        mode="rules_only",
        manual_review_required=not conf,
    )
    result = expl.to_dict()
    if mode == "llm" and is_llm_enabled() and conf:
        ok, _ = can_call()
        if ok:
            prompt = build_prompt("confluence_explanation", json.dumps(packet, default=str)[:60000])
            llm, status, meta = call_model(prompt, alias="fast")
            if llm:
                result.update({k: v for k, v in llm.items() if v})
                result["mode"] = "hybrid"
                result["model_used"] = meta.get("model", "")
    result, _, _ = apply_llm_guardrails(result, packet)
    save_artifact(sym, "ai_confluence_explain.json", result)
    return result


def run_ai_batch_review(tickers: List[str], *, mode: str = "rules-only", safe: bool = True) -> Dict[str, Any]:
    limit = 5 if safe else len(tickers)
    results = []
    for sym in tickers[:limit]:
        try:
            brief = run_ai_research_brief(sym, mode=mode, use_cache=True)
            results.append({"ticker": sym, "status": "ok", "mode": brief.get("mode"), "label": brief.get("research_label")})
        except Exception as exc:
            results.append({"ticker": sym, "status": "error", "error": str(exc)[:80]})
    return {"tickers": results, "mode": mode, "safe_limit": limit, "research_only": True}


def run_ai_verify_output(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    packet = load_evidence_packet(sym) or compile_evidence_packet(sym)
    brief = load_artifact_safe(sym, "ai_research_brief.json") or run_ai_research_brief(sym, mode="rules-only")
    return verify_ai_output(brief, packet)
