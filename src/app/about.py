"""ThesisIQ about / product summary (STABILIZE-PR1)."""

from __future__ import annotations

from configs.branding import (
    DEFAULT_DASHBOARD_URL,
    DEFAULT_SUPERVISOR_URL,
    ENGINE_FOOTER,
    ENGINE_NAME,
    ENGINE_TAGLINE,
    ENGINE_VERSION,
    KEY_COMMANDS,
    PRODUCT_SUBTITLE,
    RESEARCH_ONLY_DISCLAIMER,
)


def build_about_payload() -> dict:
    return {
        "product": ENGINE_NAME,
        "subtitle": PRODUCT_SUBTITLE,
        "tagline": ENGINE_TAGLINE,
        "footer": ENGINE_FOOTER,
        "version": ENGINE_VERSION,
        "purpose": (
            "Private company research command center: multi-source data pipelines, "
            "evidence gates, risk plans, chart monitoring, AI/rules research review, "
            "and outcome journaling."
        ),
        "research_only_disclaimer": RESEARCH_ONLY_DISCLAIMER,
        "dashboard_url": DEFAULT_DASHBOARD_URL,
        "supervisor_url": DEFAULT_SUPERVISOR_URL,
        "key_commands": KEY_COMMANDS,
    }


def format_about_console() -> str:
    p = build_about_payload()
    lines = [
        "",
        f"╔{'═' * 66}╗",
        f"║  {p['product']:<64}║",
        f"║  {p['subtitle']:<64}║",
        f"╚{'═' * 66}╝",
        "",
        p["tagline"],
        p["footer"],
        "",
        "Purpose",
        f"  {p['purpose']}",
        "",
        "Research-only",
        f"  {p['research_only_disclaimer']}",
        "",
        "Dashboard",
        f"  {p['dashboard_url']}",
        f"  Supervisor: {p['supervisor_url']}",
        "",
        "Key commands",
    ]
    for cmd in p["key_commands"]:
        lines.append(f"  $ {cmd}")
    lines.append("")
    return "\n".join(lines)
