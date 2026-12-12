"""Phase 9 — route natural-language queries to deterministic handlers."""

from __future__ import annotations

import re
from typing import Optional, Tuple


def route_query(query: str) -> Tuple[str, Optional[str]]:
    q = query.lower().strip()
    if re.search(r"\b(too strict|strictness|bottleneck)\b", q):
        return "strictness", None
    if re.search(r"\b(data issue|missing data|data population)\b", q):
        return "data_bottleneck", None
    if re.search(r"what gate blocks|top blocker|most tickers", q):
        return "gate_summary", None
    if re.search(r"\bblock(ed|er|ing)?\b", q):
        return "blocked", None
    if re.search(r"pattern qa|qa fail", q):
        return "pattern_qa", None
    if "pattern" in q and ("amd" in q or "ticker" in q or "any" in q):
        return "patterns", None
    if re.search(r"\b(1d|1w|1h|15m|4h|1m)\b.*chart|chart.*\b(1d|1w|1h|15m|4h|1m)\b", q):
        return "chart_timeframe", None
    if "strongest" in q and ("timeframe" in q or "setup" in q or "chart" in q):
        return "strongest_timeframe", None
    if "compare" in q and re.search(r"\b1d\b.*\b1w\b|\b1w\b.*\b1d\b", q):
        return "chart_compare", None
    if "thesis" in q or "bull" in q or "bear case" in q:
        return "thesis", None
    if "risk plan" in q or "invalidation" in q or "stop" in q:
        return "risk", None
    if "options" in q or "dte" in q:
        return "options", None
    if "confluence" in q or "compare" in q:
        return "confluence", None
    if "stale" in q and "news" in q:
        return "stale_news", None
    if re.search(r"market mood|market pulse|market tape|risk.?on|risk.?off|how is the market", q):
        return "market_pulse", None
    if re.search(r"worth my time|actually worth|review today|what should i review", q):
        return "edge_review", None
    if re.search(r"too strict|data missing|missing data", q):
        return "edge_strictness", None
    if re.search(r"sandbox|study.only|volatility sandbox", q):
        return "edge_sandbox", None
    if re.search(r"best backtest confidence|backtest confidence", q):
        return "edge_backtest", None
    if re.search(r"live[- ]?ready|live ready|test live|before i test live|missing before live", q):
        return "live_readiness", None
    if re.search(r"what is missing|what's missing", q) and re.search(r"live|validation|ready", q):
        return "live_readiness", None
    if re.search(r"avoid today|what should i avoid", q):
        return "edge_avoid", None
    if "review next" in q or "what should i" in q or "what to do" in q:
        return "review_next", None
    if "watchlist" in q and "blocker" in q:
        return "watchlist_blockers", None
    return "general", None
