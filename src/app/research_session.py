"""
Phase D — Research session report from latest watchlist/export.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]

_FORBIDDEN_WORDS = ("buy", "sell", "take trade", "trade now", "auto trade", "guaranteed setup")


def _latest_watchlist() -> Optional[Path]:
    outputs = ROOT / "outputs"
    if not outputs.exists():
        return None
    files = sorted(
        outputs.glob("opportunity_watchlist_*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return files[0] if files else None


def _load_records(path: Path) -> List[Dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    records = data.get("watchlist") or []
    if records:
        return list(records)
    flat: List[Dict[str, Any]] = []
    for rows in (data.get("watchlist_by_group") or {}).values():
        flat.extend(rows or [])
    return flat


def _tier_records(records: List[Dict], tier: str, limit: int = 8) -> List[Dict]:
    return [r for r in records if r.get("opportunity_tier") == tier][:limit]


def _best_by_score(records: List[Dict], field: str, limit: int = 5) -> List[Dict]:
    scored = [r for r in records if r.get(field) is not None]
    scored.sort(key=lambda r: float(r.get(field) or 0), reverse=True)
    return scored[:limit]


def build_research_session_payload(
    *,
    watchlist_path: Optional[Path] = None,
) -> Dict[str, Any]:
    path = watchlist_path or _latest_watchlist()
    if not path or not path.exists():
        return {
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "source_watchlist": None,
            "error": "No watchlist found — run scan-universe and export-research-board first.",
            "records_count": 0,
        }

    records = _load_records(path)
    macro = {}
    universe = None
    if records:
        macro = {
            "vix": records[0].get("vix"),
            "macro_context": records[0].get("macro_context"),
            "regime_bias": records[0].get("macro_regime_bias"),
        }
        universe = records[0].get("universe")

    from src.app.change_detection import detect_changes

    what_changed = detect_changes()

    pltr_driver_context = None
    has_pltr = any(str(r.get("ticker", "")).upper() == "PLTR" for r in records)
    if universe == "pltr_drivers" or has_pltr:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            pltr_driver_context = data.get("pltr_driver_summary")
            if not pltr_driver_context and universe == "pltr_drivers":
                from src.opportunity.pltr_driver_summary import build_pltr_driver_summary

                pltr_driver_context = build_pltr_driver_summary(records)
        except Exception:
            pass

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_watchlist": str(path),
        "universe": universe,
        "records_count": len(records),
        "market_context": macro,
        "what_changed_since_last_session": what_changed,
        "pltr_driver_context": pltr_driver_context,
        "top_research_candidates": _tier_records(records, "Trade-Ready Opportunities"),
        "strong_watchlist_candidates": _tier_records(records, "Watchlist Candidates"),
        "blocked_interesting": _tier_records(records, "Blocked But Interesting"),
        "risk_problems": [r for r in records if r.get("risk_status") == "BAD_RISK"][:8],
        "avoid_poor_evidence": _tier_records(records, "Avoid / Weak Setups", limit=8),
        "best_fundamentals": _best_by_score(records, "fundamentals_confidence_score"),
        "best_technical": _best_by_score(records, "technical_confidence_score"),
        "strongest_catalysts": _best_by_score(records, "catalyst_confidence_score"),
        "weakest_evidence": sorted(
            records,
            key=lambda r: float(r.get("research_board_confidence_score") or 0),
        )[:5],
        "manual_checks_needed": [
            {"ticker": r.get("ticker"), "check": r.get("next_manual_check")}
            for r in records
            if r.get("next_manual_check")
        ][:12],
        "quartr_notes_needed": [
            r.get("ticker") for r in records if not r.get("quartr_summary_available")
        ][:12],
        "options_chain_checks": [
            r.get("ticker") for r in records if r.get("option_chain_check_required")
        ][:12],
    }


def format_research_session_markdown(payload: Dict[str, Any]) -> str:
    if payload.get("error"):
        return f"# Research Session Report\n\n**Error:** {payload['error']}\n"

    lines = [
        "# Research Session Report",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Source:** {payload.get('source_watchlist')}",
        f"**Records:** {payload.get('records_count')}",
        "",
        "## Market Context",
        "",
        json.dumps(payload.get("market_context") or {}, indent=2),
        "",
        "## Top Research Candidates",
        "",
    ]
    for r in payload.get("top_research_candidates") or []:
        lines.append(
            f"- **{r.get('ticker')}** — {r.get('research_classification', 'n/a')} "
            f"(Confidence: {r.get('research_board_confidence_label', 'n/a')})"
        )
    lines.extend(["", "## Strong Watchlist Candidates", ""])
    for r in payload.get("strong_watchlist_candidates") or []:
        lines.append(f"- **{r.get('ticker')}** — {r.get('watch_reason', r.get('watchlist_note', 'n/a'))[:120]}")
    lines.extend(["", "## Risk Problems", ""])
    for r in payload.get("risk_problems") or []:
        lines.append(f"- **{r.get('ticker')}** — {r.get('blocked_reason_summary', 'risk gate failed')[:120]}")
    lines.extend(["", "## Avoid / Poor Evidence", ""])
    for r in payload.get("avoid_poor_evidence") or []:
        lines.append(f"- **{r.get('ticker')}** — {r.get('research_classification', 'Avoid')}")
    lines.extend(["", "## Manual Checks Needed", ""])
    for item in payload.get("manual_checks_needed") or []:
        lines.append(f"- **{item.get('ticker')}** — {item.get('check')}")
    lines.extend(["", "## Quartr Notes Needed", ""])
    for t in payload.get("quartr_notes_needed") or []:
        lines.append(f"- {t}")
    lines.extend(["", "## Options Chain Checks", ""])
    for t in payload.get("options_chain_checks") or []:
        lines.append(f"- {t} — manual chain review required")
    wc = payload.get("what_changed_since_last_session") or {}
    if wc.get("changes") or wc.get("message"):
        lines.extend(["", "## What Changed Since Last Session", ""])
        if wc.get("message"):
            lines.append(wc["message"])
        else:
            lines.append(f"Total changes: {wc.get('total_changes', 0)}")
            for ch in (wc.get("changes") or [])[:8]:
                lines.append(f"- **{ch.get('ticker')}**: {', '.join(ch.get('changes') or [ch.get('change', '')])}")
    if payload.get("pltr_driver_context"):
        lines.extend(["", "## PLTR Driver Context", ""])
        lines.append(json.dumps(payload["pltr_driver_context"], indent=2, default=str)[:1500])
    lines.extend(["", "---", "*Research only — manual review required for all decisions.*"])
    text = "\n".join(lines)
    for word in _FORBIDDEN_WORDS:
        if word in text.lower():
            raise ValueError(f"Forbidden trade wording in report: {word}")
    return text


def write_research_session_report(
    *,
    watchlist_path: Optional[Path] = None,
    reports_dir: Optional[Path] = None,
) -> Tuple[str, str, Dict[str, Any]]:
    payload = build_research_session_payload(watchlist_path=watchlist_path)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = reports_dir or (ROOT / "reports")
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / f"research_session_{ts}.md"
    json_path = out_dir / f"research_session_{ts}.json"
    md_path.write_text(format_research_session_markdown(payload), encoding="utf-8")
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return str(md_path), str(json_path), payload
