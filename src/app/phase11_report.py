"""Phase 11 — light UI visual audit report."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def write_phase11_reports(*, visual_rating: str = "acceptable but needs minor polish") -> Dict[str, Any]:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    REPORTS.mkdir(parents=True, exist_ok=True)
    audit_md = REPORTS / f"phase11_light_ui_visual_audit_{ts}.md"
    polish_json = REPORTS / f"phase11_frontend_demo_polish_report_{ts}.json"
    polish_md = REPORTS / f"phase11_frontend_demo_polish_report_{ts}.md"

    payload: Dict[str, Any] = {
        "phase": 11,
        "title": "Apple-inspired light research UI",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "design_direction": "Light-first premium research workspace — Apple/iOS inspired clarity",
        "pages_changed": [
            "/research",
            "/research/assistant",
            "/research/supervisor",
            "/research/ticker/{TICKER}?tab=overview",
            "/research/ticker/{TICKER}?tab=technicals&tf=1D",
            "/research/ticker/{TICKER}?tab=patterns&tf=1D",
            "/research/ticker/{TICKER}?tab=ai_thesis",
        ],
        "light_theme_tokens": [
            "--bg", "--bg-soft", "--surface", "--surface-glass", "--surface-elevated",
            "--border", "--shadow-soft", "--text-primary", "--accent", "--success",
            "--warning", "--danger", "--ai-purple",
        ],
        "visual_rating": visual_rating,
        "known_limitations": [
            "Plotly charts retain default styling — may need separate light chart theme",
            "Some legacy tabs still use generic card layout",
            "Portfolio mode is display-only label — does not fake data",
        ],
        "research_only": True,
    }

    audit_body = f"""# Phase 11 Light UI Visual Audit

Generated: {payload['generated_at']}

## Previous problems
- Dark terminal aesthetic felt like admin panel
- Cramped tables and harsh contrast
- Static timeframe buttons without segmented control polish

## Design direction
Light-first Research OS with white cards, soft shadows, glass nav, rounded corners, calm typography.

## Visual rating
**{visual_rating}**

## Pages changed
{chr(10).join('- ' + p for p in payload['pages_changed'])}
"""
    audit_md.write_text(audit_body, encoding="utf-8")
    polish_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    polish_md.write_text(audit_body, encoding="utf-8")
    payload["audit_md"] = str(audit_md)
    payload["report_json"] = str(polish_json)
    payload["report_md"] = str(polish_md)
    return payload
