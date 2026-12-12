"""SUPERVISOR1 — AI industry upgrade scout (rules-based, no auto-implement)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from configs.supervisor import REPORTS_DIR, RESEARCH_ONLY_NOTE, UPGRADE_LABELS
from src.supervisor.project_memory import upsert_watchlist_item
from src.supervisor.supervisor_state import build_supervisor_state
from src.supervisor.upgrade_proposals import create_upgrade_proposal


def run_ai_upgrade_scout(*, topic: Optional[str] = None) -> Dict[str, Any]:
    """Scan current system pains and map to upgrade categories — default Watch/Research."""
    state = build_supervisor_state()
    recommendations = _base_recommendations(state, topic=topic)
    if topic:
        recommendations.insert(
            0,
            _rec(
                category="topic_research",
                title=f"Research topic: {topic}",
                problem="Owner-requested upgrade scan",
                solution=f"Evaluate tools/APIs for: {topic}",
                label="Research",
                stability="unknown",
                cost="unknown",
                privacy_risk="review required",
                rewrite_risk="medium",
            ),
        )

    proposals_created = []
    for rec in recommendations[:8]:
        if rec.get("label") in ("Research", "Prototype", "Implement Later"):
            prop = create_upgrade_proposal(
                title=rec["title"],
                category=rec["category"],
                problem_solved=rec["problem"],
                current_system_pain=rec.get("current_pain", rec["problem"]),
                suggested_solution=rec["solution"],
                expected_benefit=rec.get("benefit", "TBD after research"),
                risk_level=rec.get("risk", "medium"),
                cost=rec.get("cost", "unknown"),
                complexity=rec.get("complexity", "medium"),
                recommendation=rec["label"],
            )
            proposals_created.append(prop.get("proposal_id"))
        upsert_watchlist_item(rec)

    payload = {
        "title": "ThesisIQ AI Upgrade Scout",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "topic": topic,
        "system_snapshot": {
            "phase": state.get("current_phase"),
            "usable_today": state.get("system_usable_today"),
            "technical_debt": state.get("open_technical_debt"),
        },
        "recommendations": recommendations,
        "proposals_created": proposals_created,
        "default_label": "Watch",
        "rules": [
            "Default to Watch or Research — never auto-implement",
            "Upgrade must map to a current system problem",
            "No hype-based upgrades",
            "No unsafe financial automation",
            "Implementation requires owner approval",
        ],
        "research_only_note": RESEARCH_ONLY_NOTE,
    }
    paths = write_ai_upgrade_scout_report(payload)
    payload["report_paths"] = paths
    return payload


def _base_recommendations(state: Dict[str, Any], *, topic: Optional[str]) -> List[Dict[str, Any]]:
    recs: List[Dict[str, Any]] = []

    if state.get("stale_data_warnings"):
        recs.append(
            _rec(
                category="financial_data_providers",
                title="Live quote freshness layer",
                problem="Stale daily bars vs live quotes during market hours",
                solution="Harden live price refresh in datafill + ranking (already partial)",
                label="Watch",
                benefit="Accurate dashboard prices without new vendor",
                complexity="low",
            )
        )

    if not state.get("chart_watch_available"):
        recs.append(
            _rec(
                category="chart/indicator_libraries",
                title="Chart watcher cache cadence",
                problem="Chart watch reports missing",
                solution="Schedule chart-watch-loop in safe mode during market hours",
                label="Research",
                benefit="Timely chart events on dashboard",
                complexity="low",
            )
        )

    recs.append(
        _rec(
            category="LLM provider improvements",
            title="Structured LLM evaluation for research packets",
            problem="AI evaluator optional; rules-only default",
            solution="Add guardrailed LLM review with prompt regression tests",
            label="Research",
            benefit="Richer research review without gate override",
            complexity="medium",
            privacy_risk="API key handling — use env only",
        )
    )

    recs.append(
        _rec(
            category="RAG/research packet improvements",
            title="Vector search for company dossiers",
            problem="Large dossiers hard to query quickly",
            solution="Local sqlite-vec or chroma for dossier chunks",
            label="Watch",
            benefit="Faster manual research lookup",
            complexity="medium",
            rewrite_risk="moderate",
        )
    )

    recs.append(
        _rec(
            category="background job schedulers",
            title="Lightweight supervisor cron",
            problem="Manual CLI runs for daily ops",
            solution="Use existing schedule/auto daemon for supervisor-daily only",
            label="Implement Later",
            benefit="Hands-off daily health without full-cycle weight",
            complexity="low",
        )
    )

    recs.append(
        _rec(
            category="dashboard UI frameworks",
            title="Supervisor panel polish",
            problem="Supervisor data now on /research — refine UX iteratively",
            solution="Incremental dashboard cards — no framework rewrite",
            label="Watch",
            benefit="ADHD-friendly ops view",
            complexity="low",
        )
    )

    recs.append(
        _rec(
            category="chart/indicator_libraries",
            title="Advanced wedge/pattern backtests",
            problem="Pattern candidates unvalidated for Top 5",
            solution="Defer — CHART-WATCHER1 MVP sufficient for now",
            label="Ignore",
            benefit="Would reduce false pattern confidence",
            complexity="high",
        )
    )

    recs.append(
        _rec(
            category="security/key_management",
            title="Secrets rotation checklist",
            problem="Multiple API keys in .env",
            solution="Extend security-audit with key age notes",
            label="Research",
            benefit="Safer laptop-friendly deployment",
            complexity="low",
        )
    )

    return recs


def _rec(
    *,
    category: str,
    title: str,
    problem: str,
    solution: str,
    label: str,
    benefit: str = "",
    stability: str = "unknown",
    cost: str = "low",
    privacy_risk: str = "low",
    rewrite_risk: str = "low",
    complexity: str = "medium",
    risk: str = "low",
    current_pain: str = "",
) -> Dict[str, Any]:
    if label not in UPGRADE_LABELS:
        label = "Watch"
    return {
        "category": category,
        "title": title,
        "problem": problem,
        "current_pain": current_pain or problem,
        "solution": solution,
        "benefit": benefit,
        "label": label,
        "stability": stability,
        "cost": cost,
        "privacy_risk": privacy_risk,
        "rewrite_risk": rewrite_risk,
        "complexity": complexity,
        "risk": risk,
        "auto_implement": False,
    }


def write_ai_upgrade_scout_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS_DIR / f"ai_upgrade_scout_{ts}.json"
    md_path = REPORTS_DIR / f"ai_upgrade_scout_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [
        f"# {payload.get('title')}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Topic:** {payload.get('topic') or 'general scan'}",
        "",
        payload.get("research_only_note", ""),
        "",
        "## Recommendations",
        "",
    ]
    for rec in payload.get("recommendations") or []:
        lines.append(f"### {rec.get('title')} — **{rec.get('label')}**")
        lines.append(f"- Category: {rec.get('category')}")
        lines.append(f"- Problem: {rec.get('problem')}")
        lines.append(f"- Suggested: {rec.get('solution')}")
        lines.append("")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def format_ai_upgrade_scout_console(payload: Dict[str, Any]) -> str:
    lines = ["", f"🔭 AI Upgrade Scout — {len(payload.get('recommendations') or [])} notes"]
    for rec in (payload.get("recommendations") or [])[:8]:
        lines.append(f"   · [{rec.get('label')}] {rec.get('title')} — {rec.get('problem')[:70]}")
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"   📄 {paths['markdown']}")
    lines.append("   Default: Watch/Research — no auto-implement")
    return "\n".join(lines)
