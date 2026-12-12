"""Phase 12C — edge workflow universe helpers and sandbox safety."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from src.research.ticker_data import load_universes_config, resolve_universe_tickers

EDGE_UNIVERSE_KEYS = ("core_research", "active_trading", "volatility_sandbox")

SANDBOX_ALLOWED_LABELS = frozenset(
    {
        "Volatility Sandbox Candidate",
        "Study Candidate",
        "Manual Review Required",
        "Blocked Candidate",
        "Data Missing",
        "Watchlist Candidate",
    }
)

CORE_RESEARCH_LABEL = "Core Research Candidate"
ACTIVE_TRADING_LABEL = "Active Trading Candidate"
SANDBOX_LABEL = "Volatility Sandbox Candidate"


def edge_universe_config(key: str) -> Dict[str, Any]:
    cfg = load_universes_config()
    return dict((cfg.get("universes") or {}).get(key) or {})


def sandbox_ticker_set() -> Set[str]:
    return set(resolve_universe_tickers("volatility_sandbox"))


def ticker_universe_membership(ticker: str) -> List[str]:
    sym = ticker.upper().strip()
    keys: List[str] = []
    for key in EDGE_UNIVERSE_KEYS:
        if sym in resolve_universe_tickers(key):
            keys.append(key)
    return keys


def is_sandbox_ticker(ticker: str) -> bool:
    return ticker.upper().strip() in sandbox_ticker_set()


def apply_sandbox_label_safety(
    ticker: str,
    *,
    universe: str,
    proposed_label: str,
) -> str:
    """Sandbox tickers can never be Core Research Candidate."""
    sym = ticker.upper().strip()
    in_sandbox = is_sandbox_ticker(sym) or universe == "volatility_sandbox"
    if not in_sandbox:
        return proposed_label
    if proposed_label == CORE_RESEARCH_LABEL:
        return SANDBOX_LABEL
    if proposed_label == ACTIVE_TRADING_LABEL:
        return SANDBOX_LABEL
    if proposed_label not in SANDBOX_ALLOWED_LABELS:
        return "Manual Review Required"
    return proposed_label


def universe_primary_label(universe: str) -> str:
    if universe == "core_research":
        return CORE_RESEARCH_LABEL
    if universe == "active_trading":
        return ACTIVE_TRADING_LABEL
    if universe == "volatility_sandbox":
        return SANDBOX_LABEL
    return "Study Candidate"


def sandbox_warnings(universe: str, ticker: str) -> List[str]:
    if universe != "volatility_sandbox" and not is_sandbox_ticker(ticker):
        return []
    meta = edge_universe_config("volatility_sandbox")
    text = str(meta.get("warning_text") or "")
    parts = [p.strip() for p in text.replace("·", "·").split("·") if p.strip()]
    return parts or [
        "High Risk",
        "Smaller Size Required",
        "Slippage/Spread Warning",
        "Journal Required",
        "Backtest Required",
    ]


def resolve_edge_scan_tickers(
    *,
    universe: Optional[str] = None,
    all_universes: bool = False,
    extra_tickers: Optional[List[str]] = None,
) -> List[Dict[str, str]]:
    """Return ordered list of {ticker, universe} pairs for scanning."""
    keys: List[str] = []
    if all_universes:
        keys = list(EDGE_UNIVERSE_KEYS)
    elif universe:
        keys = [universe]
    else:
        keys = ["active_trading"]

    seen: set[str] = set()
    rows: List[Dict[str, str]] = []
    for key in keys:
        for sym in resolve_universe_tickers(key):
            u = sym.upper().strip()
            if not u or u in seen:
                continue
            seen.add(u)
            rows.append({"ticker": u, "universe": key})
    for sym in extra_tickers or []:
        u = sym.upper().strip()
        if u and u not in seen:
            seen.add(u)
            membership = ticker_universe_membership(u)
            rows.append({"ticker": u, "universe": membership[0] if membership else "active_trading"})
    return rows
