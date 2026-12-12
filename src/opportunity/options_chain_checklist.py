"""
Phase G — Options chain manual checklist (no broker, no contract picks, no execution).
"""

from __future__ import annotations

from typing import Any, Dict


def _expiration_window(record: Dict[str, Any]) -> str:
    style = record.get("option_style") or record.get("options_style") or ""
    tier = record.get("opportunity_tier") or ""
    if tier == "Options Ideas To Monitor" or "swing" in str(style).lower():
        return "2-8 weeks (swing research window)"
    if record.get("setup_style") == "intraday":
        return "0-5 DTE (intraday research only)"
    return "2-6 weeks (standard manual review window)"


def _minimum_dte(record: Dict[str, Any]) -> int:
    if record.get("catalyst_type") == "earnings":
        return 14
    return 7


def enrich_options_chain_checklist(record: Dict[str, Any]) -> Dict[str, Any]:
    risk_failed = record.get("risk_status") == "BAD_RISK" or not record.get("trade_allowed")
    setup_clean = record.get("setup_label") in ("A", "B") and record.get("data_status") == "OK"
    opts_label = record.get("options_label") or ""

    if risk_failed or opts_label in ("Avoid Options", "Too Risky", "Stock/ETF Better"):
        chain_required = False
        research_notes = "Options chain review not recommended yet — resolve risk gate or setup quality first."
    elif setup_clean or opts_label in ("Options Suitable", "Needs Chain Check"):
        chain_required = True
        research_notes = "Manual chain review required — verify liquidity, spread, IV, and earnings overlap."
    else:
        chain_required = opts_label == "Needs Chain Check"
        research_notes = (
            "Manual chain review required — setup developing; confirm structure before sizing research."
            if chain_required
            else "Options chain review deferred — improve setup evidence first."
        )

    earnings_near = record.get("catalyst_type") == "earnings" or record.get("last_earnings_date")
    return {
        "option_chain_check_required": chain_required,
        "preferred_expiration_window": _expiration_window(record),
        "minimum_DTE": _minimum_dte(record),
        "liquidity_check": "Review open interest and volume manually" if chain_required else "N/A",
        "spread_check": "Review bid-ask spread manually" if chain_required else "N/A",
        "IV_check": "Review implied volatility vs historical range" if chain_required else "N/A",
        "earnings_risk_check": (
            "Check earnings date vs expiration — avoid unintended earnings exposure"
            if earnings_near and chain_required
            else "N/A"
        ),
        "suggested_contract_research_notes": research_notes,
    }
