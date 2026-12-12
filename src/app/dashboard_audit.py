"""
FULL-CYCLE1 — Dashboard payload audit (no empty tabs, safe missing-data handling).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
CONTRACT_PATH = ROOT / "configs" / "full_cycle_required_fields.yaml"


def _load_contract() -> Dict[str, Any]:
    if not CONTRACT_PATH.exists():
        return {}
    return yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8")) or {}


def _panel_check(
    panel_id: str,
    payload: Dict[str, Any],
    *,
    ticker: str = "",
) -> Dict[str, Any]:
    contract = _load_contract()
    panels = (contract.get("dashboard") or {}).get("panels") or []
    spec = next((p for p in panels if p.get("id") == panel_id), None)
    if not spec:
        return {"panel": panel_id, "status": "skip"}

    path = spec.get("payload_path") or ""
    parts = path.split(".")
    cur: Any = payload
    for part in parts:
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            cur = None
            break

    fix = (contract.get("dashboard") or {}).get("fix_command", "").format(ticker=ticker or "PLTR")
    if cur is None:
        return {"panel": panel_id, "status": "missing", "path": path, "fix_command": fix}
    if isinstance(cur, list) and len(cur) == 0:
        return {"panel": panel_id, "status": "empty", "path": path, "fix_command": fix}
    if isinstance(cur, dict) and not cur:
        return {"panel": panel_id, "status": "empty", "path": path, "fix_command": fix}
    return {"panel": panel_id, "status": "ok", "path": path}


def audit_research_board_payload() -> List[Dict[str, Any]]:
    from src.app.research_dashboard import build_research_board_payload

    payload = build_research_board_payload()
    # Map contract panel ids to actual payload paths
    payload["blocked_candidates"] = (payload.get("top_blockers") or {}).get("blocked_candidates") or []
    payload["source_health"] = payload.get("source_health_snapshot") or (payload.get("datafill_panels") or {}).get("source_health")
    payload["market_summary"] = payload.get("market_context")
    checks = [
        _panel_check("source_health", payload),
        _panel_check("data_coverage", payload),
        _panel_check("top5", payload),
        _panel_check("blocked_candidates", payload),
        _panel_check("market_summary", payload),
        _panel_check("company_research_link", payload),
    ]
    return checks


def audit_ticker_payload(ticker: str) -> List[Dict[str, Any]]:
    from src.app.research_dashboard import build_ticker_detail_payload

    payload = build_ticker_detail_payload(ticker)
    checks = [
        _panel_check("ai_evaluation", payload, ticker=ticker),
    ]
    row = payload.get("summary_row") or {}
    if payload.get("error"):
        checks.append(
            {
                "panel": "ticker_record",
                "status": "missing",
                "fix_command": payload.get("suggested_command"),
            }
        )
    else:
        checks.append(
            {
                "panel": "risk_plan",
                "status": "ok" if row.get("risk_status") or payload.get("risk_plan") else "warn",
                "detail": row.get("risk_status"),
            }
        )
        checks.append(
            {
                "panel": "company_research",
                "status": "ok" if payload.get("thesis") else "warn",
            }
        )
    return checks


def audit_routes(ticker: str = "PLTR") -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    try:
        from fastapi.testclient import TestClient
        from src.webhook_server import app

        client = TestClient(app)
        for route in ("/research", f"/research/{ticker}", f"/research/company/{ticker}"):
            resp = client.get(route)
            status = "ok" if resp.status_code == 200 else "fail"
            empty_ai = "No AI evaluation generated yet" in resp.text
            results.append(
                {
                    "route": route,
                    "status": status,
                    "http_status": resp.status_code,
                    "ai_placeholder": empty_ai,
                    "crash": False,
                }
            )
    except Exception as exc:
        results.append({"route": "all", "status": "fail", "error": str(exc)[:200], "crash": True})
    return results


def run_dashboard_audit(ticker: Optional[str] = None) -> Dict[str, Any]:
    sym = (ticker or "PLTR").upper()
    board_checks = audit_research_board_payload()
    ticker_checks = audit_ticker_payload(sym)
    route_checks = audit_routes(sym)

    missing = [c for c in board_checks + ticker_checks if c.get("status") in ("missing", "empty", "fail")]
    warns = [c for c in board_checks + ticker_checks if c.get("status") == "warn"]
    route_fails = [c for c in route_checks if c.get("status") != "ok"]

    if route_fails:
        status = "FAIL"
    elif missing:
        status = "WARNING"
    elif warns:
        status = "WARNING"
    else:
        status = "PASS"

    payload = {
        "title": "Dashboard Audit (FULL-CYCLE1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "sample_ticker": sym,
        "pipeline_status": status,
        "board_checks": board_checks,
        "ticker_checks": ticker_checks,
        "route_checks": route_checks,
        "missing_panels": missing,
        "warnings": warns,
    }
    paths = write_dashboard_audit_report(payload)
    payload["report_paths"] = paths
    return payload


def write_dashboard_audit_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"dashboard_audit_{ts}.json"
    md_path = REPORTS / f"dashboard_audit_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        f"# Dashboard Audit — {payload.get('generated_at')}",
        "",
        f"**Status:** {payload.get('pipeline_status')}",
        "",
        "## Board panels",
        "",
    ]
    for c in payload.get("board_checks") or []:
        fix = f" — `{c.get('fix_command')}`" if c.get("fix_command") else ""
        lines.append(f"- {c.get('panel')}: **{c.get('status')}**{fix}")
    lines.extend(["", "## Ticker panels", ""])
    for c in payload.get("ticker_checks") or []:
        fix = f" — `{c.get('fix_command')}`" if c.get("fix_command") else ""
        lines.append(f"- {c.get('panel')}: **{c.get('status')}**{fix}")
    lines.extend(["", "## Routes", ""])
    for c in payload.get("route_checks") or []:
        lines.append(f"- `{c.get('route')}`: **{c.get('status')}** (HTTP {c.get('http_status')})")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
