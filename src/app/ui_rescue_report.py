"""UI Rescue — honest audit of ThesisIQ front-end before redesign."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def run_ui_rescue_audit() -> Dict[str, Any]:
    """Document pre/post UI issues for the rescue pass."""
    issues: List[str] = [
        "Weak spacing — inconsistent padding between hero, cards, and tables",
        "Typography hierarchy flat — page titles and section labels not differentiated",
        "Card hierarchy weak — all panels looked like equal debug boxes",
        "Tables cramped — low row height, monospace overused",
        "Badge styling inconsistent — mixed inline colors and sizes",
        "Color tokens scattered — inline styles instead of design system",
        "Product identity unclear — 'Command Center' felt like internal admin UI",
        "Ticker page looked like admin form — not a stock profile",
        "Tab navigation bulky — box tabs without segmented control polish",
        "Technicals tab raw text — no terminal-style structure",
        "AI Thesis tab dense paragraphs — not screenshot-worthy",
        "Empty states plain — missing command chips and block badges",
        "Supervisor page used one-off inline CSS — not shared theme",
        "No static CSS route — design tokens duplicated in Python strings",
    ]
    fixed: List[str] = [
        "Central design system in static/thesisiq.css with professional tokens",
        "Shared app shell — sticky nav, brand, status badges",
        "Command center hero + metric strip + polished research table",
        "Ticker profile header with stat boxes and thesis row",
        "Segmented tab bar with responsive wrap",
        "Technicals terminal layout — TF selector, oscillators, MA, S/R",
        "AI Thesis premium sections with source chips and guardrail cards",
        "Empty states with title, explanation, cmd-chip, block badge",
        "Supervisor page uses shared theme",
        "Screenshot readiness includes visual-quality checks",
    ]
    payload = {
        "title": "ThesisIQ UI Rescue Audit",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "routes_audited": [
            "/research",
            "/research/supervisor",
            "/research/ticker/AMD?tab=overview",
            "/research/ticker/AMD?tab=technicals",
            "/research/ticker/AMD?tab=confluence",
            "/research/ticker/AMD?tab=ai_thesis",
        ],
        "before_problems": issues,
        "design_system": "static/thesisiq.css + src/ui/thesisiq_theme.py",
        "planned_fixes": fixed,
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = REPORTS / f"ui_rescue_audit_{stamp}.md"
    md = f"""# ThesisIQ UI Rescue Audit

Generated: {payload['generated_at']}

## Routes audited
{chr(10).join('- ' + r for r in payload['routes_audited'])}

## Before — problems identified
{chr(10).join('- ' + i for i in issues)}

## Design system target
- File: `{payload['design_system']}`
- Tokens: charcoal bg, navy surfaces, calm blue accent, muted semantic colors
- Components: app shell, hero, metric cards, tables, ticker header, tabs, empty states, AI sections

## Planned fixes
{chr(10).join('- ' + f for f in fixed)}
"""
    path.write_text(md, encoding="utf-8")
    payload["report_path"] = str(path)
    return payload


def write_ui_rescue_final_report(
    *,
    tests_passed: bool,
    screenshot_label: str,
    tests_output: str = "",
) -> Dict[str, Any]:
    from src.app.screenshot_readiness_check import run_screenshot_readiness_check

    screenshot = run_screenshot_readiness_check()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload: Dict[str, Any] = {
        "title": "ThesisIQ UI Rescue — Professional Redesign",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "before_problems": [
            "Internal debug-dashboard aesthetic",
            "Inconsistent spacing and typography",
            "Weak card hierarchy and cramped tables",
            "Unpolished ticker profile and AI Thesis tab",
        ],
        "design_system_changes": [
            "static/thesisiq.css — full token set and component library",
            "src/ui/thesisiq_theme.py — shared helpers (app_nav, metric_card, empty_state, cmd_chip)",
            "StaticFiles mount at /static/thesisiq.css",
        ],
        "pages_redesigned": [
            "/research — command center with hero, metrics, table, action panels",
            "/research/supervisor — themed supervisor board",
            "/research/ticker/{TICKER} — profile header, thesis row, segmented tabs",
            "Technicals tab — terminal layout",
            "AI Thesis tab — source-grounded premium sections",
        ],
        "visual_improvements": [
            "TradingView-level structure with Robinhood simplicity",
            "Linear/Notion spacing — max-width 1320px, consistent radius/borders",
            "Dark premium calm theme — no neon overload",
            "Professional empty states with command chips",
            "Responsive grids for MacBook Air / iPad / desktop",
        ],
        "tests_passed": tests_passed,
        "tests_output_summary": tests_output[:2000],
        "screenshot_readiness": screenshot_label,
        "screenshot_details": screenshot,
        "remaining_limitations": [
            "Chart panel depends on cached chart artifacts",
            "Timeframe selector is visual-only (no JS switching yet)",
            "Some tabs still use simple card grids — future polish pass",
            "Live data freshness indicators depend on CLI refresh cadence",
        ],
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    json_path = REPORTS / f"ui_rescue_professional_redesign_{stamp}.json"
    md_path = REPORTS / f"ui_rescue_professional_redesign_{stamp}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md = f"""# ThesisIQ UI Rescue — Professional Redesign Report

Generated: {payload['generated_at']}

## Screenshot readiness
**{screenshot_label}**

## Pages redesigned
{chr(10).join('- ' + p for p in payload['pages_redesigned'])}

## Design system
{chr(10).join('- ' + d for d in payload['design_system_changes'])}

## Visual improvements
{chr(10).join('- ' + v for v in payload['visual_improvements'])}

## Tests
Passed: {tests_passed}

## Remaining limitations
{chr(10).join('- ' + r for r in payload['remaining_limitations'])}

## Artifacts
- JSON: `{json_path.name}`
"""
    md_path.write_text(md, encoding="utf-8")
    payload["report_path_md"] = str(md_path)
    payload["report_path_json"] = str(json_path)
    return payload
