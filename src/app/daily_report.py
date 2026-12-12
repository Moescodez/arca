"""Phase 9 — daily market briefing (rules-only)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.board_sync import board_health, ensure_ticker_board_record
from src.research.ticker_data import load_artifact, resolve_universe_tickers, source_status_for_artifact

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def _session_context() -> Dict[str, str]:
    try:
        from src.utils.market_session import market_session_snapshot

        snap = market_session_snapshot()
        return {
            "session": str(snap.get("session_label") or snap.get("session") or "unknown"),
            "market_open": str(snap.get("market_open") or "unknown"),
        }
    except Exception:
        return {"session": "unknown", "market_open": "unknown"}


def generate_daily_report(*, tickers: Optional[List[str]] = None) -> Dict[str, Any]:
    tickers = tickers or resolve_universe_tickers("core_watchlist")
    health = board_health()
    session = _session_context()

    candidates: List[str] = []
    blocked: List[str] = []
    stale: List[str] = []
    earnings_watch: List[str] = []
    options_watch: List[str] = []
    risk_review: List[str] = []

    for sym in tickers:
        rec = ensure_ticker_board_record(sym)
        cls = str(rec.get("research_classification") or "")
        if "Block" in cls or rec.get("data_status") == "MISSING_DATA":
            blocked.append(sym)
        elif rec.get("data_status") == "OK":
            candidates.append(sym)
        arts = rec.get("missing_sections") or []
        if len(arts) > 5:
            stale.append(f"{sym} ({len(arts)} missing sections)")
        earn = load_artifact(sym, "earnings_intel.json")
        if earn and earn.get("earnings_date"):
            earnings_watch.append(f"{sym}: {earn.get('earnings_date')}")
        opt = load_artifact(sym, "options_research.json")
        if opt and source_status_for_artifact(opt) != "missing":
            options_watch.append(sym)
        risk = load_artifact(sym, "risk_plan.json")
        if risk and (risk.get("block_reasons") or risk.get("risk_label") == "HIGH_RISK"):
            risk_review.append(sym)

    sections = {
        "market_session_context": session,
        "watchlist_summary": {
            "tickers": tickers,
            "count": len(tickers),
            "board_health": {
                "export_count": health.get("export_ticker_count"),
                "synthesized_candidates": health.get("synthesized_candidates"),
            },
        },
        "top_research_candidates": candidates[:8],
        "blocked_candidates": blocked[:8],
        "stale_data_warnings": stale[:10],
        "earnings_catalyst_watch": earnings_watch[:8],
        "options_research_watch": options_watch[:8],
        "risk_plan_review": risk_review[:8],
        "journal_prompt": "Review open journal entries and log outcomes for recent research decisions.",
        "suggested_commands": [
            "python main.py board-health",
            "python main.py board-sync --tickers " + " ".join(tickers[:4]),
            "python main.py supervisor-daily --safe",
            "python main.py thesis-assistant ask \"What should I review next?\" --mode rules-only",
        ],
    }

    return {
        "title": "ThesisIQ Daily Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "research_only": True,
        "disclaimer": "Research-only briefing — not financial advice, not trade execution.",
        "sections": sections,
    }


def format_daily_report_md(report: Dict[str, Any]) -> str:
    s = report.get("sections") or {}
    lines = [
        f"# {report.get('title')}",
        "",
        f"Generated: {report.get('generated_at')}",
        "",
        report.get("disclaimer", ""),
        "",
        "## Market / session context",
        json.dumps(s.get("market_session_context") or {}, indent=2),
        "",
        "## Watchlist summary",
        json.dumps(s.get("watchlist_summary") or {}, indent=2),
        "",
        "## Top research candidates",
        ", ".join(s.get("top_research_candidates") or []) or "none",
        "",
        "## Blocked candidates",
        ", ".join(s.get("blocked_candidates") or []) or "none",
        "",
        "## Stale data warnings",
        "\n".join(f"- {x}" for x in (s.get("stale_data_warnings") or [])) or "- none",
        "",
        "## Earnings / catalyst watch",
        "\n".join(f"- {x}" for x in (s.get("earnings_catalyst_watch") or [])) or "- none",
        "",
        "## Options research watch",
        ", ".join(s.get("options_research_watch") or []) or "none",
        "",
        "## Risk plan review",
        ", ".join(s.get("risk_plan_review") or []) or "none",
        "",
        "## Journal prompt",
        s.get("journal_prompt") or "",
        "",
        "## Suggested commands",
    ]
    for cmd in s.get("suggested_commands") or []:
        lines.append(f"- `{cmd}`")
    return "\n".join(lines)


def save_daily_report(report: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"daily_report_{ts}.json"
    md_path = REPORTS / f"daily_report_{ts}.md"
    json_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    md_path.write_text(format_daily_report_md(report), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
