"""Multi-tier analyst / manager supervision hierarchy for the Supervisor tab."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

TECH_SECTOR_MANAGER: Dict[str, Any] = {
    "id": "tech_sector",
    "title": "Tech Sector Manager",
    "level": 2,
    "tickers": ["QQQ", "NVDA", "AAPL", "MSFT", "AVGO"],
}

BROAD_MARKET_MANAGER: Dict[str, Any] = {
    "id": "broad_market",
    "title": "Broad Market Manager",
    "level": 2,
    "tickers": ["SPY", "DIA"],
}

LEVEL1_ANALYSTS: List[Dict[str, str]] = [
    {"id": "technical", "title": "Technical Analyst"},
    {"id": "macro", "title": "Macro Analyst"},
    {"id": "holdings", "title": "Holdings Analyst"},
    {"id": "risk", "title": "Risk Analyst"},
    {"id": "catalyst", "title": "Catalyst Analyst"},
]

BOB_NODE: Dict[str, Any] = {
    "id": "bob",
    "title": "Bob",
    "subtitle": "Principal Supervisor · supreme auditor",
    "level": 3,
}


def _manager_status(ticker: str, audit: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not audit:
        return {"ticker": ticker, "status": "ok", "message": ""}
    fields = audit.get("missing_fields") or []
    if "unified_state.json" in fields:
        msg = f"{ticker} calculations incomplete — unified_state.json missing"
    elif fields:
        msg = f"{ticker} calculations incomplete"
    else:
        msg = f"{ticker} calculations incomplete"
    return {
        "ticker": ticker,
        "status": "warn",
        "message": msg,
        "missing_fields": fields,
        "diagnostic": audit.get("diagnostic") or "",
        "prescription": audit.get("prescription") or "",
    }


def _build_manager_node(
    definition: Dict[str, Any],
    audit_by_ticker: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    ticker_rows = [_manager_status(t, audit_by_ticker.get(t.upper())) for t in definition["tickers"]]
    warnings = [r["message"] for r in ticker_rows if r["status"] != "ok"]
    status = "warn" if warnings else "ok"
    return {
        **definition,
        "status": status,
        "tickers": ticker_rows,
        "warnings": warnings,
    }


def build_supervision_hierarchy(bob_audit: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """
    Build a three-level supervision tree from Bob audit gaps.

    Level 3 — Bob (principal auditor)
    Level 2 — sector managers (Tech, Broad Market)
    Level 1 — desk analysts (Technical, Macro, Holdings, Risk, Catalyst)
    """
    audit = bob_audit or []
    audit_by_ticker = {str(item.get("ticker", "")).upper(): item for item in audit}

    managers = [
        _build_manager_node(TECH_SECTOR_MANAGER, audit_by_ticker),
        _build_manager_node(BROAD_MARKET_MANAGER, audit_by_ticker),
    ]

    bob_gaps = len(audit)
    bob_status = "ok" if bob_gaps == 0 else "warn"

    analysts: List[Dict[str, Any]] = []
    for desk in LEVEL1_ANALYSTS:
        desk_status = "ok"
        note = "Desk ready"
        if audit:
            desk_status = "warn"
            note = f"Blocked by {bob_gaps} ticker gap(s) upstream"
        analysts.append({**desk, "status": desk_status, "note": note})

    return {
        "bob": {
            **BOB_NODE,
            "status": bob_status,
            "gap_count": bob_gaps,
            "headline": (
                "All supervised tickers pass Bob's critical-field audit."
                if bob_gaps == 0
                else f"Bob flagged data gaps on {bob_gaps} ticker(s)."
            ),
        },
        "managers": managers,
        "analysts": analysts,
        "bob_audit": audit,
        "research_only": True,
    }
