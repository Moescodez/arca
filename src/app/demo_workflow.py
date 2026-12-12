"""
DEMO-WORKFLOW1 — Clean, repeatable ThesisIQ demo / portfolio summary.

Research-only. No trading, broker actions, gate weakening, or invented data.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from configs.branding import ENGINE_NAME, RESEARCH_ONLY_DISCLAIMER
from configs.supervisor import RESEARCH_ONLY_NOTE as SUPERVISOR_NOTE

REPORTS = Path(__file__).resolve().parents[2] / "reports"

DEFAULT_DEMO_TICKERS = ["PLTR", "AMD", "NVDA", "META", "TSLA"]

SCREENSHOTS_CHECKLIST = [
    "/research — Research Command Center (Top 5, blockers, source health, market context)",
    "/research/supervisor — Supervisor status, action plan, ship-mode lens",
    "/research/PLTR — Ticker detail: thesis, evidence, structure-based risk plan",
    "/research/company/PLTR — Company research alias (same dossier view)",
    "/research/journal — Outcome journal and learning loop (if entries exist)",
    "Risk-plan panel — target, invalidation, R/R, structure confidence, blockers",
    "AI research evaluation — rules-only label and guardrail warnings",
    "Blocker report section — why Top 5 is empty when gates block promotion",
]


def run_demo_workflow(
    tickers: Optional[List[str]] = None,
    *,
    safe: bool = True,
) -> Dict[str, Any]:
    """Run end-to-end demo workflow using existing ThesisIQ commands."""
    syms = [t.upper() for t in (tickers or DEFAULT_DEMO_TICKERS)]
    steps: List[Dict[str, Any]] = []

    def _step(name: str, fn) -> Any:
        try:
            result = fn()
            steps.append({"step": name, "status": "ok"})
            return result
        except Exception as exc:
            steps.append({"step": name, "status": "error", "error": str(exc)[:240]})
            return None

    system_check = _step("system-check-quick", _run_system_check_quick)

    if safe:
        steps.append({"step": "datafill-run", "status": "skipped", "reason": "--safe (use without --safe for live refresh)"})
        datafill = None
    else:
        datafill = _step("datafill-run", lambda: _run_datafill(syms))

    source_health = _step("source-health-check", _run_source_health)
    board = _step("research-board", _load_board_payload)
    risk_report = _step("risk-plan-report", lambda: _run_risk_plan_report(syms))
    ai_batch = _step(
        "ai-research-batch",
        lambda: _run_ai_research_batch(syms, rules_only=safe),
    )
    supervisor = _step("supervisor-daily", lambda: _run_supervisor_daily(safe=safe))
    ship_mode = _step("ship-mode-status", _run_ship_mode)
    dashboard = _step("dashboard-audit", lambda: _run_dashboard_audit(syms[0] if syms else "PLTR"))
    blockers = _step("blocker-report", _run_blocker_report)

    ticker_table = _build_ticker_summary_table(syms, ai_batch, risk_report)
    top5_info = _top5_summary(syms)
    ready_today, postponed = _ready_and_postponed(supervisor, ship_mode)

    payload: Dict[str, Any] = {
        "title": f"{ENGINE_NAME} Demo Workflow Report (DEMO-WORKFLOW1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": syms,
        "safe_mode": safe,
        "research_only": True,
        "research_only_note": RESEARCH_ONLY_DISCLAIMER,
        "system_status": _system_status_summary(system_check, ship_mode, supervisor),
        "dashboard_status": _dashboard_status_summary(dashboard, board),
        "source_health": _source_health_summary(source_health),
        "ticker_summary": ticker_table,
        "risk_plan_summary": _risk_plan_summary(risk_report),
        "ai_research_summary": _ai_research_summary(ai_batch),
        "top_blockers": _top_blockers_summary(blockers, top5_info),
        "top5": top5_info,
        "why_top5_empty": top5_info.get("why_empty"),
        "ready_today": ready_today,
        "postponed": postponed,
        "screenshots_checklist": SCREENSHOTS_CHECKLIST,
        "dashboard_routes": {
            "research_board": "/research",
            "supervisor": "/research/supervisor",
            "sample_ticker": f"/research/{syms[0]}" if syms else "/research/PLTR",
        },
        "workflow_steps": steps,
        "datafill_skipped": safe,
        "commands_run": [s["step"] for s in steps if s.get("status") == "ok"],
    }
    paths = write_demo_workflow_report(payload)
    payload["report_paths"] = paths
    return payload


def _run_system_check_quick() -> Dict[str, Any]:
    from src.app.system_health import run_system_check

    return run_system_check(live_data_probe=False, live_scan_smoke=False, run_unit_tests=False, quick=True)


def _run_datafill(symbols: List[str]) -> Dict[str, Any]:
    from src.data.datafill.run import run_datafill

    return run_datafill(tickers=symbols, safe=True, fast=True, skip_options=False)


def _run_source_health() -> Dict[str, Any]:
    from src.data.source_health_check import run_source_health_check, write_source_health_check

    payload = run_source_health_check()
    write_source_health_check(payload)
    return payload


def _load_board_payload() -> Dict[str, Any]:
    from src.app.research_dashboard import build_research_board_payload

    return build_research_board_payload()


def _run_risk_plan_report(symbols: List[str]) -> Dict[str, Any]:
    from src.research.risk_plan_report import run_risk_plan_report

    return run_risk_plan_report(symbols, latest=False)


def _run_ai_research_batch(symbols: List[str], *, rules_only: bool) -> Dict[str, Any]:
    from src.research.ai_research_evaluator import run_ai_research_batch

    mode = "rules-only" if rules_only else "auto"
    return run_ai_research_batch(symbols, mode=mode)


def _run_supervisor_daily(*, safe: bool) -> Dict[str, Any]:
    from src.supervisor.supervisor_daily import run_supervisor_daily

    return run_supervisor_daily(safe=safe)


def _run_ship_mode() -> Dict[str, Any]:
    from src.supervisor.ship_mode import run_ship_mode_status

    return run_ship_mode_status(run_tests=False)


def _run_dashboard_audit(sample: str) -> Dict[str, Any]:
    from src.app.dashboard_audit import run_dashboard_audit

    return run_dashboard_audit(ticker=sample)


def _run_blocker_report() -> Dict[str, Any]:
    from src.app.blocker_report import run_blocker_report

    return run_blocker_report(latest=True)


def _build_ticker_summary_table(
    symbols: List[str],
    ai_batch: Optional[Dict[str, Any]],
    risk_report: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    from src.app.research_dashboard import load_latest_research_records
    from src.data.datafill.enrichment_bridge import enrich_records_if_needed
    from src.opportunity.backtest_first_ranker import evaluate_candidate
    from src.opportunity.research_board_export import research_board_row
    from src.research.build_risk_plans import merge_risk_plan_into_record

    records, _, _ = load_latest_research_records()
    records = enrich_records_if_needed(list(records))
    by_ticker = {str(r.get("ticker", "")).upper(): merge_risk_plan_into_record(r) for r in records}

    ai_by = {}
    for row in (ai_batch or {}).get("results") or []:
        ai_by[str(row.get("ticker") or "").upper()] = row

    risk_by = {}
    for row in (risk_report or {}).get("results") or []:
        risk_by[str(row.get("ticker") or "").upper()] = row

    table: List[Dict[str, Any]] = []
    for sym in symbols:
        rec = by_ticker.get(sym, {"ticker": sym})
        export = research_board_row(rec, "Demo Watchlist")
        rp = rec.get("risk_plan") or {}
        risk_row = risk_by.get(sym) or {}
        ai_row = ai_by.get(sym) or {}
        _, _, _, _, _, eval_row = evaluate_candidate(rec)
        table.append(
            {
                "ticker": sym,
                "classification": export.get("research_classification"),
                "risk_label": export.get("risk_label") or rp.get("risk_label"),
                "risk_plan_type": risk_row.get("risk_plan_type") or rp.get("risk_plan_type"),
                "target_price": risk_row.get("selected_target") or rp.get("target_price"),
                "invalidation_price": risk_row.get("selected_invalidation") or rp.get("invalidation_price"),
                "estimated_rr": risk_row.get("estimated_rr") or rp.get("estimated_rr"),
                "backtest_edge": export.get("backtest_edge_label") or rec.get("historical_dependability_label"),
                "ai_research_label": ai_row.get("final_research_label") or ai_row.get("research_quality_label"),
                "top5_qualified": bool(eval_row.get("top5_qualified")),
                "top5_block_reasons": eval_row.get("top5_block_reasons") or [],
            }
        )
    return table


def _top5_summary(symbols: List[str]) -> Dict[str, Any]:
    from src.app.research_dashboard import load_latest_research_records
    from src.data.datafill.enrichment_bridge import enrich_records_if_needed
    from src.opportunity.backtest_first_ranker import rank_top_candidates

    records, source, generated_at = load_latest_research_records()
    records = enrich_records_if_needed(list(records))
    sym_set = set(symbols)
    demo_records = [r for r in records if str(r.get("ticker") or "").upper() in sym_set]
    if not demo_records:
        demo_records = [{"ticker": s} for s in symbols]

    ranked = rank_top_candidates(demo_records, top_n=5)
    candidates = ranked.get("candidates") or []
    why_empty = None
    if not candidates:
        why_empty = ranked.get("no_candidates_message")
        block_freq: Dict[str, int] = {}
        for b in ranked.get("blocked_candidates") or []:
            for reason in b.get("block_reasons") or []:
                block_freq[reason] = block_freq.get(reason, 0) + 1
        why_empty = {
            "message": ranked.get("no_candidates_message"),
            "demo_tickers_evaluated": len(demo_records),
            "common_block_reasons": sorted(block_freq.items(), key=lambda x: -x[1])[:8],
            "blocked_tickers": [
                {
                    "ticker": b.get("ticker"),
                    "block_reasons": (b.get("block_reasons") or [])[:5],
                }
                for b in (ranked.get("blocked_candidates") or [])[:5]
            ],
        }

    return {
        "qualified_count": len(candidates),
        "candidates": [{"ticker": c.get("ticker"), "rank_score": c.get("rank_score")} for c in candidates],
        "defensive_mode": ranked.get("defensive_mode"),
        "why_empty": why_empty,
        "research_source": source,
        "research_generated_at": generated_at,
    }


def _system_status_summary(
    system_check: Optional[Dict[str, Any]],
    ship_mode: Optional[Dict[str, Any]],
    supervisor: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    checks = (system_check or {}).get("checks") or []
    passed = sum(1 for c in checks if str(c.get("status") or "").upper() == "PASS")
    return {
        "system_check_passed": passed,
        "system_check_total": len(checks),
        "ship_label": (ship_mode or {}).get("ship_label"),
        "app_runnable": (ship_mode or {}).get("app_runnable"),
        "supervisor_steps_ok": sum(
            1 for s in ((supervisor or {}).get("steps") or []) if s.get("status") == "ok"
        ),
        "supervisor_title": (supervisor or {}).get("title"),
    }


def _dashboard_status_summary(
    dashboard: Optional[Dict[str, Any]],
    board: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    routes = (dashboard or {}).get("route_checks") or []
    route_ok = all(r.get("status") == "ok" for r in routes)
    supervisor_route = _check_supervisor_route()
    return {
        "pipeline_status": (dashboard or {}).get("pipeline_status"),
        "board_panel_count": len((dashboard or {}).get("board_checks") or []),
        "routes_usable": route_ok and supervisor_route.get("status") == "ok",
        "routes": [{"route": r.get("route"), "status": r.get("status")} for r in routes]
        + [supervisor_route],
        "research_board_rows": len((board or {}).get("rows") or []),
        "top5_on_board": len((board or {}).get("top5_candidates") or []),
    }


def _check_supervisor_route() -> Dict[str, Any]:
    try:
        from fastapi.testclient import TestClient
        from src.webhook_server import app

        resp = TestClient(app).get("/research/supervisor")
        return {
            "route": "/research/supervisor",
            "status": "ok" if resp.status_code == 200 else "fail",
            "http_status": resp.status_code,
        }
    except Exception as exc:
        return {"route": "/research/supervisor", "status": "fail", "error": str(exc)[:120]}


def _source_health_summary(source_health: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not source_health:
        return {"status": "unknown"}
    providers = source_health.get("providers") or source_health.get("sources") or []
    degraded = [
        p.get("name") or p.get("provider")
        for p in providers
        if str(p.get("status") or "").lower() not in ("ok", "healthy", "pass")
    ]
    return {
        "overall_status": source_health.get("overall_status") or source_health.get("summary"),
        "provider_count": len(providers) if isinstance(providers, list) else None,
        "degraded_providers": degraded[:6],
    }


def _risk_plan_summary(risk_report: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not risk_report:
        return {}
    return {
        "promotable_count": risk_report.get("promotable_count"),
        "watchlist_count": risk_report.get("watchlist_count"),
        "no_valid_plan_count": risk_report.get("no_valid_plan_count"),
        "summary": risk_report.get("summary"),
    }


def _ai_research_summary(ai_batch: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    results = (ai_batch or {}).get("results") or []
    labels: Dict[str, int] = {}
    for r in results:
        label = str(r.get("final_research_label") or r.get("research_quality_label") or "unknown")
        labels[label] = labels.get(label, 0) + 1
    return {
        "evaluated_count": len(results),
        "label_counts": labels,
        "results": [
            {
                "ticker": r.get("ticker"),
                "final_research_label": r.get("final_research_label"),
                "can_be_promoted": r.get("can_be_promoted"),
            }
            for r in results
        ],
    }


def _top_blockers_summary(
    blockers: Optional[Dict[str, Any]],
    top5_info: Dict[str, Any],
) -> Dict[str, Any]:
    grouped = (blockers or {}).get("blocker_groups") or []
    return {
        "top_groups": grouped[:8],
        "answer_summary": (blockers or {}).get("answer_summary"),
        "top5_defensive": top5_info.get("defensive_mode"),
    }


def _ready_and_postponed(
    supervisor: Optional[Dict[str, Any]],
    ship_mode: Optional[Dict[str, Any]],
) -> tuple[List[str], List[str]]:
    ready: List[str] = []
    plan = (supervisor or {}).get("action_plan") or {}
    for item in plan.get("do_now") or []:
        ready.append(str(item.get("title") or item))
    if (ship_mode or {}).get("app_runnable"):
        ready.append("ThesisIQ CLI and dashboard routes are runnable for private research demo")
    ready.append("Research Command Center at /research and /research/supervisor")
    postponed = list((ship_mode or {}).get("postpone") or [])
    for item in plan.get("later") or []:
        postponed.append(str(item.get("title") or item))
    return ready[:8], postponed[:8]


def write_demo_workflow_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"demo_workflow1_report_{ts}.json"
    md_path = REPORTS / f"demo_workflow1_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        f"# {payload.get('title')}",
        "",
        f"**Generated:** {payload.get('generated_at')} · **Safe mode:** {payload.get('safe_mode')}",
        "",
        f"> {payload.get('research_only_note') or SUPERVISOR_NOTE}",
        "",
        "## System status",
        "",
        f"- System checks passed: {(payload.get('system_status') or {}).get('system_check_passed')}/"
        f"{(payload.get('system_status') or {}).get('system_check_total')}",
        f"- Ship label: {(payload.get('system_status') or {}).get('ship_label')}",
        f"- App runnable: {(payload.get('system_status') or {}).get('app_runnable')}",
        "",
        "## Dashboard status",
        "",
        f"- Pipeline: {(payload.get('dashboard_status') or {}).get('pipeline_status')}",
        f"- Routes usable: {(payload.get('dashboard_status') or {}).get('routes_usable')}",
        f"- Top 5 on board: {(payload.get('dashboard_status') or {}).get('top5_on_board')}",
        "",
        "## Source health",
        "",
        f"- Overall: {(payload.get('source_health') or {}).get('overall_status')}",
        "",
        "## Ticker summary",
        "",
        "| Ticker | Classification | Risk label | Plan type | Target | Invalidation | R/R | Backtest | AI label | Top5 |",
        "|--------|----------------|------------|-----------|--------|----------------|-----|----------|----------|------|",
    ]
    for row in payload.get("ticker_summary") or []:
        lines.append(
            f"| {row.get('ticker')} | {row.get('classification') or '—'} | "
            f"{row.get('risk_label') or '—'} | {row.get('risk_plan_type') or '—'} | "
            f"{row.get('target_price') or '—'} | {row.get('invalidation_price') or '—'} | "
            f"{row.get('estimated_rr') or '—'} | {row.get('backtest_edge') or '—'} | "
            f"{row.get('ai_research_label') or '—'} | {'yes' if row.get('top5_qualified') else 'no'} |"
        )

    rp = payload.get("risk_plan_summary") or {}
    lines.extend(
        [
            "",
            "## Risk-plan summary",
            "",
            f"- {rp.get('summary') or '—'}",
            "",
            "## AI research summary",
            "",
        ]
    )
    ai = payload.get("ai_research_summary") or {}
    for r in ai.get("results") or []:
        lines.append(f"- **{r.get('ticker')}:** {r.get('final_research_label') or '—'}")
    if not ai.get("results"):
        lines.append("- No AI evaluations in this run.")

    tb = payload.get("top_blockers") or {}
    lines.extend(["", "## Top blockers", ""])
    for item in tb.get("top_groups") or []:
        if isinstance(item, dict):
            lines.append(f"- {item.get('group')}: {item.get('count')}")
        else:
            lines.append(f"- {item}")

    top5 = payload.get("top5") or {}
    lines.extend(["", "## Top 5 status", ""])
    lines.append(f"- Qualified: {top5.get('qualified_count', 0)}")
    why = payload.get("why_top5_empty")
    if why:
        lines.append("")
        lines.append("### Why Top 5 is empty")
        if isinstance(why, dict):
            lines.append(f"- {why.get('message')}")
            for reason, count in (why.get("common_block_reasons") or [])[:5]:
                lines.append(f"  - `{reason}` ({count})")
        else:
            lines.append(f"- {why}")

    lines.extend(["", "## Ready today", ""])
    for item in payload.get("ready_today") or []:
        lines.append(f"- {item}")
    lines.extend(["", "## Postponed", ""])
    for item in payload.get("postponed") or []:
        lines.append(f"- {item}")
    lines.extend(["", "## Screenshots checklist (portfolio / demo)", ""])
    for item in payload.get("screenshots_checklist") or []:
        lines.append(f"- [ ] {item}")
    lines.extend(["", "## Workflow steps", ""])
    for step in payload.get("workflow_steps") or []:
        lines.append(f"- {step.get('step')}: **{step.get('status')}**")

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def format_demo_workflow_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        f"📋 {payload.get('title')}",
        f"   Tickers: {', '.join(payload.get('tickers') or [])} · safe={payload.get('safe_mode')}",
    ]
    sys_st = payload.get("system_status") or {}
    lines.append(
        f"   System: {sys_st.get('system_check_passed')}/{sys_st.get('system_check_total')} checks · "
        f"ship={sys_st.get('ship_label')}"
    )
    dash = payload.get("dashboard_status") or {}
    lines.append(f"   Dashboard: {dash.get('pipeline_status')} · Top5={dash.get('top5_on_board')}")
    rp = payload.get("risk_plan_summary") or {}
    lines.append(f"   Risk plans: {rp.get('summary') or '—'}")
    top5 = payload.get("top5") or {}
    lines.append(f"   Top 5 qualified (demo set): {top5.get('qualified_count', 0)}")
    if top5.get("defensive_mode"):
        lines.append("   ⚠️  Top 5 empty — defensive gates working as designed")
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"   📄 {paths['markdown']}")
    return "\n".join(lines)
