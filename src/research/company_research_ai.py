"""
AI-RESEARCH1 — Company research + AI evaluation workflow orchestrator.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.ai_research_evaluator import format_evaluate_console, run_ai_research_evaluate
from src.research.research_packet import (
    ROOT,
    build_llm_research_packet,
    company_dir,
    ensure_company_workspace,
    ensure_llm_research_packet,
    save_llm_research_packet,
)

REPORTS = ROOT / "reports"


def _parse_tickers(argv: List[str]) -> List[str]:
    if "--tickers" in argv:
        idx = argv.index("--tickers")
        out = []
        for arg in argv[idx + 1 :]:
            if arg.startswith("-"):
                break
            if arg.strip():
                out.append(arg.upper())
        if out:
            return out
    if "--ticker" in argv:
        idx = argv.index("--ticker")
        if idx + 1 < len(argv) and not argv[idx + 1].startswith("-"):
            return [argv[idx + 1].upper()]
    return []


def company_research_create(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    wp = ensure_company_workspace(sym)
    packet_path = save_llm_research_packet(sym)
    return {
        "ticker": sym,
        "workspace_path": str(wp),
        "packet_path": str(packet_path),
        "status": "ok",
    }


def company_research_refresh(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    ensure_company_workspace(sym)
    packet = build_llm_research_packet(sym)
    path = save_llm_research_packet(sym, packet)
    return {"ticker": sym, "packet_path": str(path), "status": "ok"}


def company_research_packet(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    packet, path, created = ensure_llm_research_packet(sym, rebuild=True)
    return {"ticker": sym, "packet_path": str(path), "created": created, "record_count": 1}


def company_research_thesis(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    packet = build_llm_research_packet(sym)
    thesis = packet.get("thesis_draft") or {}
    thesis_file = company_dir(sym) / "thesis_draft.json"
    thesis_file.write_text(json.dumps(thesis, indent=2, default=str), encoding="utf-8")
    return {"ticker": sym, "thesis_path": str(thesis_file), "thesis_grade": thesis.get("thesis_grade")}


def company_research_evaluate(ticker: str) -> Dict[str, Any]:
    """Stub for strategy rubric — delegates to rules snapshot in packet."""
    sym = ticker.upper().strip()
    packet, _, _ = ensure_llm_research_packet(sym)
    return {
        "ticker": sym,
        "strategy_rules_present": bool(packet.get("strategy_rules_excerpt")),
        "hard_gate_blocked": (packet.get("hard_gate_status") or {}).get("blocked"),
        "status": "ok",
    }


def run_company_research_ai_run(argv: Optional[List[str]] = None) -> Dict[str, Any]:
    argv = argv or sys.argv
    tickers = _parse_tickers(argv)
    if not tickers:
        tickers = ["PLTR"]
    safe = "--safe" in argv
    rules_only = "--rules-only" in argv or safe
    mode = "rules-only" if rules_only else "auto"
    steps: List[Dict[str, Any]] = []
    sym = tickers[0]

    def _step(name: str, status: str, **extra):
        steps.append({"step": name, "status": status, **extra})

    try:
        company_research_create(sym)
        _step("company-research-create", "ok")
    except Exception as exc:
        _step("company-research-create", "error", error=str(exc)[:120])

    try:
        company_research_refresh(sym)
        _step("company-research-refresh", "ok")
    except Exception as exc:
        _step("company-research-refresh", "error", error=str(exc)[:120])
        return {"pipeline_status": "FAIL", "steps": steps, "ticker": sym}

    try:
        company_research_evaluate(sym)
        _step("company-research-evaluate", "ok")
    except Exception as exc:
        _step("company-research-evaluate", "warn", error=str(exc)[:120])

    try:
        company_research_thesis(sym)
        _step("company-research-thesis", "ok")
    except Exception as exc:
        _step("company-research-thesis", "warn", error=str(exc)[:120])

    try:
        company_research_packet(sym)
        _step("company-research-packet", "ok")
    except Exception as exc:
        _step("company-research-packet", "error", error=str(exc)[:120])
        return {"pipeline_status": "FAIL", "steps": steps, "ticker": sym}

    try:
        ai_result = run_ai_research_evaluate(sym, mode=mode, rebuild_packet=False)
        _step("ai-research-evaluate", "ok", label=ai_result.get("final_research_label"))
    except Exception as exc:
        _step("ai-research-evaluate", "error", error=str(exc)[:120])
        return {"pipeline_status": "FAIL", "steps": steps, "ticker": sym}

    payload = {
        "title": "Company Research AI Run (AI-RESEARCH1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "ticker": sym,
        "mode": mode,
        "steps": steps,
        "ai_evaluation": {
            "final_research_label": ai_result.get("final_research_label"),
            "research_quality_label": ai_result.get("research_quality_label"),
            "report_paths": ai_result.get("report_paths"),
        },
        "pipeline_status": "PASS",
        "dashboard_hint": f"http://localhost:8000/research/{sym}",
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = REPORTS / f"company_research_ai_run_{sym}_{ts}.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    payload["report_path"] = str(path)

    try:
        from src.research.ai_research_evaluator import write_ai_research1_build_report

        write_ai_research1_build_report(sample_evaluation=ai_result)
    except Exception:
        pass

    return payload


def format_company_ai_run_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        "COMPANY RESEARCH AI RUN",
        "=" * 50,
        f"Ticker: {payload.get('ticker')}",
        f"Status: {payload.get('pipeline_status')}",
    ]
    for s in payload.get("steps") or []:
        mark = "✅" if s.get("status") == "ok" else "⚠️"
        lines.append(f"  {mark} {s.get('step')}")
    ev = payload.get("ai_evaluation") or {}
    lines.append(f"\nFinal label: {ev.get('final_research_label')}")
    if payload.get("dashboard_hint"):
        lines.append(f"Dashboard: {payload['dashboard_hint']}")
    return "\n".join(lines)
