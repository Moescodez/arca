"""
AI-RESEARCH1 — Strategy-based research evaluator (rules-only + optional LLM).

Research reviewer only — never a trading bot.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.research.ai_guardrails import apply_guardrails
from src.research.llm_provider import is_llm_available, safe_llm_evaluate
from src.research.research_packet import (
    ROOT,
    ai_evaluation_path,
    ensure_company_workspace,
    ensure_llm_research_packet,
    load_llm_research_packet,
    save_llm_research_packet,
)

REPORTS = ROOT / "reports"

ALLOWED_LABELS = (
    "Strong Research Candidate",
    "Usable With Manual Review",
    "Watchlist Only",
    "Weak / Incomplete",
    "Blocked",
)


def _desk_quality(desk: Optional[Dict[str, Any]], *, keys: Tuple[str, ...]) -> str:
    if not desk:
        return "missing"
    for k in keys:
        val = desk.get(k)
        if val is not None and str(val).strip() and str(val).lower() not in ("missing", "n/a", "—"):
            return "present"
    return "weak"


def _score_dimension(status: str) -> int:
    return {"present": 2, "weak": 1, "missing": 0}.get(status, 0)


def rules_only_evaluate(packet: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic research review without LLM."""
    ticker = str(packet.get("ticker") or "").upper()
    desks = (packet.get("automatic_evidence") or {}).get("desks") or {}
    hard = packet.get("hard_gate_status") or {}
    blocked = bool(hard.get("blocked"))
    thesis = packet.get("thesis_draft") or {}
    coverage = packet.get("data_coverage") or {}
    missing = list(packet.get("missing_fields") or []) + list(coverage.get("missing_fields") or [])

    fund_q = _desk_quality(
        desks.get("fundamentals"),
        keys=("foundation_label", "fundamentals_summary", "company_label"),
    )
    tech_q = _desk_quality(
        desks.get("technical"),
        keys=("technical_grade", "technical_summary", "technical_bias"),
    )
    cat_q = _desk_quality(
        desks.get("catalyst_quartr"),
        keys=("catalyst_label", "catalyst_summary", "catalyst_score"),
    )
    bt = desks.get("backtest") or {}
    bt_label = str(bt.get("backtest_edge_label") or "")
    bt_q = "missing" if bt_label in ("", "INSUFFICIENT") else "present" if bt_label in ("DEPENDABLE", "DEVELOPING") else "weak"
    opts = packet.get("options_realism") or {}
    opt_q = "present" if opts.get("chain_available") else "weak"
    risk = desks.get("risk") or {}
    risk_q = "present" if str(risk.get("risk_label") or "") == "OK" else "weak" if risk.get("risk_label") else "missing"

    scores = {
        "fundamentals": _score_dimension(fund_q),
        "technical": _score_dimension(tech_q),
        "catalyst": _score_dimension(cat_q),
        "backtest": _score_dimension(bt_q),
        "options": _score_dimension(opt_q),
        "risk": _score_dimension(risk_q),
    }
    total = sum(scores.values())
    max_score = len(scores) * 2

    strengths: List[str] = []
    weaknesses: List[str] = []
    contradictions: List[str] = []
    manual_questions: List[str] = []
    thesis_suggestions: List[str] = []
    unsupported: List[str] = []

    if fund_q == "present":
        strengths.append(f"Fundamentals desk populated ({desks.get('fundamentals', {}).get('foundation_label')})")
    else:
        weaknesses.append("Fundamentals evidence weak or missing (desks.fundamentals)")

    if tech_q == "present":
        strengths.append(f"Technical desk graded ({desks.get('technical', {}).get('technical_grade')})")
    else:
        weaknesses.append("Technical evidence incomplete (desks.technical)")

    if cat_q == "present":
        strengths.append(f"Catalyst context available ({desks.get('catalyst_quartr', {}).get('catalyst_label')})")
    else:
        weaknesses.append("Catalyst desk lacks corroborated inputs")

    if bt_q == "present":
        strengths.append(f"Backtest edge labeled {bt_label}")
    elif bt_label == "INSUFFICIENT":
        weaknesses.append("Backtest sample INSUFFICIENT — pattern edge not validated")
        manual_questions.append("Run pattern backtest refresh for this ticker before relying on pattern claims.")

    er = packet.get("earnings_runup_summary") or {}
    if er:
        strengths.append(f"Earnings run-up study available: {er.get('conclusion', er.get('detail', 'see report'))}")
    ec = packet.get("earnings_conditions_summary") or {}
    if ec and ec.get("conclusion") == "Conditional edge supported":
        strengths.append(f"Conditional earnings edge: {ec.get('detail', '')[:120]}")

    if str((packet.get("source_agreement") or {}).get("status") or "") == "Conflict":
        contradictions.append("Source agreement conflict on price or fundamentals")
        manual_questions.append("Manually verify price and fundamentals across providers.")

    if packet.get("data_status") == "BAD_DATA" or (hard.get("block_reasons") and "price_data_status_bad_data" in hard["block_reasons"]):
        weaknesses.append("Price data quality BAD_DATA or single-source")
        manual_questions.append("Refresh price corroboration via datafill-run before decision support.")

    rp = (packet.get("automatic_evidence") or {}).get("risk_plan") or {}
    plan_type = str(rp.get("risk_plan_type") or "unavailable")
    has_target = bool(rp.get("target_price"))
    has_inv = bool(rp.get("invalidation_level") or rp.get("invalidation_price"))
    has_rr = rp.get("estimated_rr") is not None or rp.get("risk_reward_ratio") is not None

    if not has_target:
        missing.append("risk_plan.target_price")
        weaknesses.append("Target price missing — cannot assess R/R")
    if not has_inv:
        missing.append("risk_plan.invalidation")
        weaknesses.append("Invalidation level missing")
    elif has_target and has_rr and plan_type == "watchlist_only":
        strengths.append(
            f"Provisional risk plan ({rp.get('risk_label') or '—'}): "
            f"target {rp.get('target_price')} via {rp.get('target_source') or 'structure'}"
        )
        if plan_type == "watchlist_only":
            weaknesses.append("Watchlist-only risk plan — not Top 5 promotable without actionable bias")
    if opts.get("manual_contract_review_required"):
        manual_questions.append("Complete manual options chain checklist before any options expression.")

    grade = str(thesis.get("thesis_grade") or "")
    if grade and "High" not in grade and "Mixed" not in grade:
        thesis_suggestions.append("Thesis grade is weak — narrow claims to watchlist/research scope only.")

    if blocked:
        quality_label = "Blocked"
        final_label = "Blocked"
        strategy_fit = "No Fit"
    elif total >= max_score * 0.75 and not missing and not contradictions:
        quality_label = "Usable With Manual Review"
        final_label = "Usable With Manual Review"
        strategy_fit = "Partial Fit"
    elif total >= max_score * 0.5:
        quality_label = "Watchlist Only"
        final_label = "Watchlist Only"
        strategy_fit = "Weak Fit"
    else:
        quality_label = "Weak / Incomplete"
        final_label = "Weak / Incomplete"
        strategy_fit = "No Fit"

    if missing and quality_label == "Usable With Manual Review":
        final_label = "Watchlist Only"

    can_promote = final_label == "Strong Research Candidate" and not blocked

    return {
        "ticker": ticker,
        "research_quality_label": quality_label,
        "strategy_fit_label": strategy_fit,
        "hard_gate_respected": True,
        "can_be_promoted": can_promote,
        "summary": (
            f"Rules-only review for {ticker}: quality={quality_label}, "
            f"strategy_fit={strategy_fit}, score={total}/{max_score}. "
            f"{'Hard gates blocked promotion.' if blocked else 'Manual review still required before any expression decision.'}"
        ),
        "evidence_strengths": strengths,
        "evidence_weaknesses": weaknesses,
        "contradictions": contradictions,
        "missing_data": sorted(set(missing))[:25],
        "unsupported_claims": unsupported,
        "manual_review_questions": manual_questions,
        "thesis_revision_suggestions": thesis_suggestions,
        "final_research_label": final_label,
        "confidence": "Medium" if total >= max_score * 0.5 else "Low",
        "reasoning_summary": (
            f"Dimension scores: {scores}. Blocked={blocked}. "
            f"Thesis grade={grade or '—'}."
        ),
        "dimension_scores": scores,
        "evaluation_mode": "rules-only",
    }


def evaluate_research_packet(
    packet: Dict[str, Any],
    *,
    mode: str = "auto",
) -> Dict[str, Any]:
    """
    Evaluate packet. mode: auto | rules-only | llm
    """
    mode = (mode or "auto").lower()
    use_llm = mode == "llm" or (mode == "auto" and is_llm_available())

    base = rules_only_evaluate(packet)
    llm_status = "rules-only evaluation used"
    raw_llm = None

    if use_llm and mode != "rules-only":
        raw_llm, llm_status = safe_llm_evaluate(packet)
        if raw_llm:
            merged = {**base, **{k: v for k, v in raw_llm.items() if v is not None}}
            merged["evaluation_mode"] = "llm"
            base = merged
        else:
            base["evaluation_mode"] = "rules-only"
            base["llm_fallback_reason"] = llm_status
    else:
        base["evaluation_mode"] = "rules-only"
        if mode == "llm" and not is_llm_available():
            base["llm_fallback_reason"] = "LLM unavailable — rules-only evaluation used"

    corrected, warnings = apply_guardrails(base, packet, raw_llm=raw_llm)
    corrected["guardrail_warnings"] = warnings
    corrected["llm_status"] = llm_status
    corrected["generated_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    corrected["research_only"] = True
    return corrected


def _format_markdown(evaluation: Dict[str, Any], packet: Dict[str, Any]) -> str:
    lines = [
        f"# AI Research Evaluation — {evaluation.get('ticker')}",
        "",
        f"**Generated:** {evaluation.get('generated_at')}",
        f"**Mode:** {evaluation.get('evaluation_mode')} — {evaluation.get('llm_status', '')}",
        f"**Research quality:** {evaluation.get('research_quality_label')}",
        f"**Strategy fit:** {evaluation.get('strategy_fit_label')}",
        f"**Final label:** {evaluation.get('final_research_label')}",
        f"**Can be promoted:** {'yes' if evaluation.get('can_be_promoted') else 'no'}",
        f"**Hard gate respected:** {'yes' if evaluation.get('hard_gate_respected') else 'no'}",
        "",
        "## Summary",
        "",
        str(evaluation.get("summary") or ""),
        "",
        "## Evidence strengths",
        "",
    ]
    for s in evaluation.get("evidence_strengths") or []:
        lines.append(f"- {s}")
    lines.extend(["", "## Evidence weaknesses", ""])
    for s in evaluation.get("evidence_weaknesses") or []:
        lines.append(f"- {s}")
    lines.extend(["", "## Contradictions", ""])
    for s in evaluation.get("contradictions") or []:
        lines.append(f"- {s}")
    lines.extend(["", "## Missing data", ""])
    for s in evaluation.get("missing_data") or []:
        lines.append(f"- {s}")
    lines.extend(["", "## Unsupported claims", ""])
    for s in evaluation.get("unsupported_claims") or []:
        lines.append(f"- {s}")
    lines.extend(["", "## Manual review questions", ""])
    for s in evaluation.get("manual_review_questions") or []:
        lines.append(f"- {s}")
    lines.extend(["", "## Thesis revision suggestions", ""])
    for s in evaluation.get("thesis_revision_suggestions") or []:
        lines.append(f"- {s}")
    gw = evaluation.get("guardrail_warnings") or []
    if gw:
        lines.extend(["", "## Guardrail warnings", ""])
        for s in gw:
            lines.append(f"- {s}")
    lines.extend(["", "*Research only — not financial advice. No automatic execution.*", ""])
    return "\n".join(lines)


def save_evaluation_artifacts(
    ticker: str,
    evaluation: Dict[str, Any],
    packet: Dict[str, Any],
) -> Dict[str, str]:
    sym = ticker.upper().strip()
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    company_eval = ai_evaluation_path(sym)
    company_eval.parent.mkdir(parents=True, exist_ok=True)
    company_eval.write_text(json.dumps(evaluation, indent=2, default=str), encoding="utf-8")

    json_path = REPORTS / f"ai_research_evaluation_{sym}_{ts}.json"
    md_path = REPORTS / f"ai_research_evaluation_{sym}_{ts}.md"
    payload = {"evaluation": evaluation, "packet_generated_at": packet.get("generated_at")}
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(_format_markdown(evaluation, packet), encoding="utf-8")

    return {
        "company_ai_evaluation": str(company_eval),
        "json": str(json_path),
        "markdown": str(md_path),
    }


def load_ai_evaluation(ticker: str) -> Optional[Dict[str, Any]]:
    path = ai_evaluation_path(ticker)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def run_ai_research_evaluate(
    ticker: str,
    *,
    mode: str = "auto",
    rebuild_packet: bool = False,
) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    ensure_company_workspace(sym)
    packet, packet_path, created = ensure_llm_research_packet(sym, rebuild=rebuild_packet)
    evaluation = evaluate_research_packet(packet, mode=mode)
    paths = save_evaluation_artifacts(sym, evaluation, packet)
    return {
        "ticker": sym,
        "evaluation_mode": evaluation.get("evaluation_mode"),
        "llm_status": evaluation.get("llm_status"),
        "research_quality_label": evaluation.get("research_quality_label"),
        "strategy_fit_label": evaluation.get("strategy_fit_label"),
        "final_research_label": evaluation.get("final_research_label"),
        "can_be_promoted": evaluation.get("can_be_promoted"),
        "guardrail_warnings": evaluation.get("guardrail_warnings"),
        "packet_path": str(packet_path),
        "packet_created": created,
        "report_paths": paths,
        "evaluation": evaluation,
    }


def run_ai_research_batch(
    tickers: List[str],
    *,
    mode: str = "auto",
) -> Dict[str, Any]:
    results = []
    for t in tickers:
        try:
            results.append(run_ai_research_evaluate(t, mode=mode))
        except Exception as exc:
            results.append({"ticker": t.upper(), "error": str(exc)[:200]})
    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "count": len(results),
        "results": results,
    }


def format_evaluate_console(result: Dict[str, Any]) -> str:
    if result.get("error"):
        return f"❌ {result.get('ticker')}: {result['error']}"
    lines = [
        "",
        f"AI RESEARCH EVALUATION — {result.get('ticker')}",
        "=" * 50,
        f"Mode: {result.get('evaluation_mode')} ({result.get('llm_status')})",
        f"Quality: {result.get('research_quality_label')}",
        f"Strategy fit: {result.get('strategy_fit_label')}",
        f"Final label: {result.get('final_research_label')}",
        f"Can be promoted: {result.get('can_be_promoted')}",
    ]
    gw = result.get("guardrail_warnings") or []
    if gw:
        lines.append(f"Guardrail warnings: {', '.join(gw)}")
    paths = result.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"Report: {paths['markdown']}")
    lines.append("\nResearch only — not financial advice.")
    return "\n".join(lines)


def write_ai_research1_build_report(
    *,
    test_summary: Optional[Dict[str, Any]] = None,
    sample_evaluation: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    """Write AI-RESEARCH1 build report (md + json)."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    REPORTS.mkdir(parents=True, exist_ok=True)
    files_changed = [
        "src/research/ai_research_evaluator.py",
        "src/research/ai_guardrails.py",
        "src/research/llm_provider.py",
        "src/research/research_packet.py",
        "src/research/company_research_ai.py",
        "configs/ai_research_prompt_template.md",
        "src/app/research_dashboard.py",
        "src/webhook_server.py",
        "main.py",
        "docs/ai_research_evaluator.md",
        "tests/test_ai_research_evaluator.py",
        "tests/test_ai_guardrails.py",
        "tests/test_llm_provider.py",
    ]
    commands_added = [
        "ai-research-evaluate",
        "ai-research-batch",
        "company-research-ai-run",
        "company-research-packet",
    ]
    payload = {
        "phase": "AI-RESEARCH1",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "files_changed": files_changed,
        "commands_added": commands_added,
        "tests": test_summary or {},
        "sample_pltr_evaluation": sample_evaluation,
        "guardrail_behavior": [
            "forbidden_language_downgrade",
            "hard_gate_override_protection",
            "missing_risk_plan_protection",
            "source_conflict_manual_review",
            "options_manual_only",
        ],
        "dashboard_integration": [
            "/research/{ticker}",
            "/research/company/{ticker}",
            "AI Research Evaluation panel",
        ],
        "known_limitations": [
            "LLM optional — rules-only default without OPENAI_API_KEY",
            "Packet quality depends on latest research board scan",
            "No automatic Notion sync for AI evaluation",
        ],
        "next_steps": [
            "Set LLM_ENABLED=true for optional LLM review",
            "Expand manual workspace UI for notes attachments",
            "Wire outcome tracking to post-evaluation journal",
        ],
    }
    json_path = REPORTS / f"ai_research1_build_report_{ts}.json"
    md_path = REPORTS / f"ai_research1_build_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_lines = [
        "# AI-RESEARCH1 Build Report",
        "",
        f"**Generated:** {payload['generated_at']}",
        "",
        "## Files changed",
        "",
    ]
    for f in files_changed:
        md_lines.append(f"- `{f}`")
    md_lines.extend(["", "## Commands added", ""])
    for c in commands_added:
        md_lines.append(f"- `python main.py {c}`")
    if sample_evaluation:
        md_lines.extend(
            [
                "",
                "## Sample PLTR evaluation",
                "",
                f"- Final label: {sample_evaluation.get('final_research_label')}",
                f"- Mode: {sample_evaluation.get('evaluation_mode')}",
                f"- Quality: {sample_evaluation.get('research_quality_label')}",
            ]
        )
    if test_summary:
        md_lines.extend(["", "## Tests", "", f"- {test_summary}"])
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
