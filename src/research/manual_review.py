"""FIX-READINESS1 — Actionable manual review queue."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]

STATUS_COMMANDS = {
    "needs_data_refresh": "python main.py diagnose-price-data --tickers {ticker} --latest",
    "needs_risk_plan": "python main.py build-risk-plans --ticker {ticker} --latest",
    "needs_backtest": "python main.py diagnose-backtest-coverage --tickers {ticker} --latest",
    "needs_manual_chart_review": "python main.py company-research-ai-run --ticker {ticker} --safe",
    "needs_options_review": "python main.py refresh-options-data --tickers {ticker} --safe",
    "needs_earnings_review": "python main.py journal-earnings-review --ticker {ticker}",
    "resolved": None,
}


def _derive_status(record: Dict[str, Any]) -> str:
    data_status = str(record.get("data_status") or "")
    if data_status == "BAD_DATA":
        return "needs_data_refresh"
    rp = record.get("risk_plan") or {}
    if not rp.get("target_price") or not (rp.get("invalidation_price") or rp.get("invalidation_level")):
        return "needs_risk_plan"
    bt = str(record.get("historical_dependability_label") or "").upper()
    if bt == "INSUFFICIENT":
        return "needs_backtest"
    if record.get("manual_review_required") and str(record.get("options_label") or "").lower().find("manual") >= 0:
        return "needs_options_review"
    if record.get("earnings_within_14d") or record.get("earnings_soon"):
        return "needs_earnings_review"
    if record.get("manual_review_required"):
        return "needs_manual_chart_review"
    return "resolved"


def _derive_priority(record: Dict[str, Any]) -> str:
    data_status = str(record.get("data_status") or "")
    if data_status == "BAD_DATA":
        return "high"
    if str(record.get("source_agreement_status") or "").lower().find("conflict") >= 0:
        return "high"
    if record.get("earnings_within_14d") or record.get("earnings_soon"):
        return "high"
    rp = record.get("risk_plan") or {}
    if not rp.get("target_price"):
        return "medium"
    bt = str(record.get("historical_dependability_label") or "").upper()
    if bt == "INSUFFICIENT":
        return "medium"
    existing = str(record.get("manual_review_priority") or "").lower()
    if existing in ("high", "medium-high", "medium"):
        return existing.replace("medium-high", "high")
    return "low"


def build_manual_review_item(record: Dict[str, Any]) -> Dict[str, Any]:
    sym = str(record.get("ticker") or "").upper()
    status = _derive_status(record)
    priority = _derive_priority(record)
    cmd_tpl = STATUS_COMMANDS.get(status)
    next_cmd = cmd_tpl.format(ticker=sym) if cmd_tpl else None

    reasons: List[str] = []
    if status == "needs_data_refresh":
        reasons.append("BAD_DATA or stale price — refresh before trusting desks.")
    elif status == "needs_risk_plan":
        reasons.append("Target/invalidation missing — build risk plan from structure.")
    elif status == "needs_backtest":
        reasons.append("Backtest sample insufficient for Top 5.")
    elif status == "needs_manual_chart_review":
        reasons.append("Evidence completeness requires human chart review.")
    else:
        reasons.append(str(record.get("watch_reason") or record.get("evidence_completeness_label") or "Review"))

    report_path = ROOT / "data" / "research" / "companies" / sym / "ai_evaluation.json"
    return {
        "ticker": sym,
        "priority": priority,
        "status": status,
        "reason": "; ".join(reasons),
        "next_action": next_cmd,
        "next_command": next_cmd,
        "evidence_label": record.get("evidence_completeness_label"),
        "thesis_grade": record.get("thesis_grade"),
        "company_link": f"/research/company/{sym}",
        "linked_report": str(report_path) if report_path.exists() else None,
    }


def build_manual_review_queue(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    queue: List[Dict[str, Any]] = []
    for r in rows:
        if not r.get("manual_review_required") and _derive_priority(r) == "low":
            if str(r.get("evidence_completeness_label") or "") != "Failed":
                continue
        item = build_manual_review_item(r)
        if item["status"] == "resolved" and not r.get("manual_review_required"):
            continue
        queue.append(item)

    priority_order = {"high": 0, "medium-high": 1, "medium": 2, "low": 3}
    queue.sort(key=lambda x: priority_order.get(str(x.get("priority") or "").lower(), 9))
    return queue[:25]
