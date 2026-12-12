"""
Options chain realism — manual validation checklist (no broker, no execution).
"""

from __future__ import annotations

from typing import Any, Dict, List


REALISM_LABELS = (
    "Clean for manual chain review",
    "Needs liquidity confirmation",
    "Too wide / illiquid",
    "Earnings IV risk",
    "Avoid options until setup improves",
    "Insufficient chain data",
)


def build_options_realism(record: Dict[str, Any]) -> Dict[str, Any]:
    ticker = (record.get("ticker") or "UNKNOWN").upper()
    chain_available = bool(record.get("options_chain_data_available"))
    risk_bad = record.get("risk_status") == "BAD_RISK"
    earnings_risk = record.get("earnings_risk") or record.get("catalyst_label") == "earnings"
    options_label = record.get("options_label") or "Needs Chain Check"

    checklist = [
        "Confirm minimum DTE vs setup horizon",
        "Confirm max acceptable spread % on chain",
        "Confirm volume and open interest thresholds",
        "Confirm IV rank / earnings event risk",
        "Confirm theta decay acceptable for hold period",
        "Manual review required — no auto contract selection",
    ]

    if risk_bad:
        label = "Avoid options until setup improves"
    elif earnings_risk:
        label = "Earnings IV risk"
    elif not chain_available:
        label = "Insufficient chain data"
    elif options_label in ("Avoid Options", "Weak Options Setup"):
        label = "Too wide / illiquid"
    elif options_label == "Needs Chain Check":
        label = "Needs liquidity confirmation"
    else:
        label = "Clean for manual chain review"

    return {
        "ticker": ticker,
        "minimum_DTE": 14,
        "preferred_DTE_range": "21-45",
        "max_acceptable_spread_pct": 8.0,
        "min_volume": 100,
        "min_open_interest": 500,
        "IV_rank_required": True,
        "earnings_event_risk": bool(earnings_risk),
        "theta_decay_risk": "simulation only",
        "liquidity_quality": "unknown" if not chain_available else "manual_check",
        "manual_contract_checklist": checklist,
        "options_realism_label": label,
        "options_chain_data_available": chain_available,
        "options_manual_checklist": checklist,
        "options_realism_summary": (
            f"Options realism: {label}. Chain data: "
            f"{'available' if chain_available else 'not loaded'} — manual review required."
        ),
        "disclaimer": "Research simulation only — no contract recommendations.",
    }


def format_options_realism_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        f"OPTIONS REALISM — {payload.get('ticker')}",
        f"Label: {payload.get('options_realism_label')}",
        f"Chain data: {payload.get('options_chain_data_available')}",
        "",
        "Manual checklist:",
    ]
    for item in payload.get("manual_contract_checklist") or []:
        lines.append(f"  · {item}")
    return "\n".join(lines)
