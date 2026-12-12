"""Phase 12C — low-stress edge dashboard (main morning workflow)."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.backtest_confidence import run_backtest_confidence
from src.research.edge_scan import (
    BUCKET_BLOCKED,
    BUCKET_SANDBOX,
    BUCKET_WATCHLIST,
    BUCKET_WORTH,
    run_edge_scan,
)

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def run_edge_dashboard(*, safe: bool = True) -> Dict[str, Any]:
    scan = run_edge_scan(all_universes=True)
    bt = run_backtest_confidence(all_universes=True, safe=safe)

    buckets = scan.get("bucket_keys") or {}
    worth = buckets.get(BUCKET_WORTH) or []
    waiting = buckets.get(BUCKET_WATCHLIST) or []
    sandbox = buckets.get(BUCKET_SANDBOX) or []
    blocked = buckets.get(BUCKET_BLOCKED) or []

    journal_rows = []
    try:
        from src.research.edge_journal import journal_confidence_summary

        journal_rows = journal_confidence_summary()
    except Exception:
        pass

    blocker_counts = Counter(str(r.get("top_blocker") or "unknown") for r in blocked)
    bt_summary = bt.get("summary") or {}

    narrative = (
        f"Today, {len(worth)} ticker(s) look worth reviewing. "
        f"{len(waiting)} are waiting for confirmation. "
        f"{len(blocked)} are blocked by missing data or gates. "
    )
    if sandbox:
        low_sample = sum(
            1
            for r in sandbox
            if "insufficient" in str(r.get("backtest_confidence") or "").lower()
            or "requires validation" in str(r.get("backtest_confidence") or "").lower()
        )
        narrative += (
            f"Volatility sandbox has {len(sandbox)} study candidate(s)"
            + (f", but {low_sample} have low backtest sample." if low_sample else ".")
        )

    next_actions = _next_actions(worth, waiting, blocked, scan)

    return {
        "title": "Edge Dashboard — Low-Stress Workflow",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "narrative": narrative,
        "today_review_list": worth,
        "best_core_candidates": [
            r for r in worth if r.get("universe") == "core_research"
        ],
        "active_trading_candidates": [
            r
            for r in (worth + waiting)
            if r.get("universe") == "active_trading"
            and r.get("status") in ("Active Trading Candidate", "Study Candidate")
        ],
        "volatility_sandbox_candidates": sandbox,
        "blocked_missing_data": blocked,
        "top_recurring_blockers": [{"blocker": k, "count": v} for k, v in blocker_counts.most_common(6)],
        "backtest_confidence_summary": bt_summary,
        "journal_confidence_summary": journal_rows,
        "review_queue": scan.get("rows") or [],
        "next_actions": next_actions,
        "scan_summary": scan.get("summary"),
        "research_only": True,
        "disclaimer": (
            "ThesisIQ shows fewer candidates by design. "
            "Missing data is separated from rejected setups. Manual review required."
        ),
    }


def _next_actions(
    worth: List[Dict[str, Any]],
    waiting: List[Dict[str, Any]],
    blocked: List[Dict[str, Any]],
    scan: Dict[str, Any],
) -> List[str]:
    actions: List[str] = []
    if worth:
        syms = " ".join(r["ticker"] for r in worth[:3])
        actions.append(f"Review today: {syms}")
        actions.append(f"python main.py gate-explain --ticker {worth[0]['ticker']}")
    else:
        actions.append("python main.py populate-workspace --universe active_trading --safe --fast")
    if waiting:
        actions.append(
            f"Waiting list ({len(waiting)}): refresh confluence — "
            f"python main.py confluence-scan --universe active_trading --safe"
        )
    if blocked:
        top = (scan.get("top_blockers") or [{}])[0]
        if top.get("blocker"):
            actions.append(f"Top blocker: {top['blocker']} — run freshness check")
            actions.append("python main.py freshness --watchlist")
    actions.append("python main.py edge-journal-summary")
    actions.append("python main.py backtest-confidence --universe active_trading")
    return actions[:8]


def format_edge_dashboard_console(payload: Dict[str, Any]) -> str:
    lines = [
        f"📊 {payload.get('title')}",
        "",
        payload.get("narrative") or "",
        "",
        payload.get("disclaimer") or "",
        "",
        "── Today's Review List ──",
    ]
    worth = payload.get("today_review_list") or []
    if not worth:
        lines.append("  (none — run populate-workspace or refresh blocked tickers)")
    for row in worth[:8]:
        lines.append(
            f"  ✅ {row.get('ticker')} · {row.get('confidence_score')} · {row.get('setup_type')}"
        )

    lines.extend(["", "── Top Blockers ──"])
    for item in payload.get("top_recurring_blockers") or []:
        lines.append(f"  · {item.get('blocker')} ({item.get('count')})")

    bt = payload.get("backtest_confidence_summary") or {}
    lines.extend(
        [
            "",
            "── Backtest Confidence ──",
            (
                f"  Available: {bt.get('backtest_evidence_available', 0)} · "
                f"Weak: {bt.get('backtest_evidence_weak', 0)} · "
                f"Insufficient: {bt.get('insufficient_sample', 0)}"
            ),
            "",
            "── Next Actions ──",
        ]
    )
    for action in payload.get("next_actions") or []:
        lines.append(f"  → {action}")
    return "\n".join(lines)


def write_edge_dashboard_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"edge_dashboard_{ts}.json"
    latest = REPORTS / "edge_dashboard_latest.json"
    md_path = REPORTS / f"edge_dashboard_{ts}.md"
    text = json.dumps(payload, indent=2, default=str)
    json_path.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")
    md_lines = [
        f"# {payload.get('title')}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        "",
        payload.get("narrative") or "",
        "",
        "## Next actions",
        "",
    ]
    for action in payload.get("next_actions") or []:
        md_lines.append(f"- {action}")
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "latest": str(latest)}


def _trading_intelligence_row_summary(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    return {
        "final_grade": row.get("final_grade"),
        "final_score": row.get("final_score"),
        "trend_score": row.get("trend_score"),
        "relative_strength_score": row.get("relative_strength_score"),
        "volume_score": row.get("volume_score"),
        "risk_score": row.get("risk_score"),
        "approved": row.get("approved"),
    }


def build_edge_workflow_ui_payload(*, cached_only: bool = False) -> Dict[str, Any]:
    """Compact payload for /research dashboard cards."""
    if cached_only:
        try:
            dash = json.loads((REPORTS / "edge_dashboard_latest.json").read_text(encoding="utf-8"))
            if not isinstance(dash, dict):
                raise ValueError("Invalid saved dashboard")
        except (OSError, ValueError):
            dash = {"narrative": "No saved edge dashboard. Run the edge dashboard command to generate research.",
                    "disclaimer": "Saved research only; opening this page does not start a scan."}
    else:
        dash = run_edge_dashboard(safe=True)
    ti_by_ticker: Dict[str, Dict[str, Any]] = {}
    try:
        from src.research.trading_intelligence.journal import load_latest_scan_by_ticker

        ti_by_ticker = load_latest_scan_by_ticker()
    except Exception:
        pass
    return {
        "generated_at": dash.get("generated_at"),
        "narrative": dash.get("narrative"),
        "disclaimer": dash.get("disclaimer"),
        "cards": {
            "worth_reviewing_today": dash.get("today_review_list") or [],
            "waiting_for_confirmation": [
                r
                for r in (dash.get("review_queue") or [])
                if r.get("bucket") == BUCKET_WATCHLIST
            ],
            "volatility_sandbox": dash.get("volatility_sandbox_candidates") or [],
            "blocked_missing_data": dash.get("blocked_missing_data") or [],
            "backtest_confidence": dash.get("backtest_confidence_summary") or {},
            "journal_confidence": dash.get("journal_confidence_summary") or [],
        },
        "review_queue": [
            {
                "ticker": r.get("ticker"),
                "universe": r.get("universe"),
                "status": r.get("status"),
                "confidence": r.get("confidence_score"),
                "setup": r.get("setup_type"),
                "blocker": r.get("top_blocker"),
                "next_action": r.get("next_command"),
                "trading_intelligence": _trading_intelligence_row_summary(
                    ti_by_ticker.get(str(r.get("ticker") or "").upper())
                ),
            }
            for r in (dash.get("review_queue") or [])[:40]
        ],
        "next_actions": dash.get("next_actions") or [],
        "research_only": True,
    }
