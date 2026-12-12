"""Phase 9 — keyword retrieval over local index."""

from __future__ import annotations

import re
from typing import List, Optional, Set

from src.assistant.assistant_schemas import SourceChunk
from src.assistant.local_index import index_ticker, index_watchlist

STOP = frozenset("a an the is are was were what why how show me my for and or".split())


def detect_tickers(query: str, *, hint: Optional[str] = None) -> List[str]:
    found: Set[str] = set()
    if hint:
        found.add(hint.upper().strip())
    for m in re.finditer(r"\b[A-Z]{1,5}\b", query.upper()):
        tok = m.group(0)
        if tok not in ("AI", "RR", "DTE", "ETF", "API", "CLI", "USD"):
            found.add(tok)
    return sorted(found)


def score_chunk(chunk: SourceChunk, terms: List[str]) -> float:
    text = f"{chunk.section} {chunk.field_path} {chunk.summary}".lower()
    score = 0.0
    for t in terms:
        if t in text:
            score += 2.0 if t in chunk.field_path.lower() else 1.0
    if chunk.section.lower() in text:
        score += 0.5
    return score


def retrieve(
    query: str,
    *,
    ticker: Optional[str] = None,
    limit: int = 12,
) -> List[SourceChunk]:
    terms = [w.lower() for w in re.findall(r"[a-z0-9]+", query.lower()) if w not in STOP and len(w) > 1]
    tickers = detect_tickers(query, hint=ticker)
    if not tickers:
        wl = index_watchlist()
        tickers = list(wl.keys())[:5]

    chunks: List[SourceChunk] = []
    for sym in tickers:
        chunks.extend(index_ticker(sym))

    if not terms:
        return chunks[:limit]

    ranked = sorted(chunks, key=lambda c: score_chunk(c, terms), reverse=True)
    filtered = [c for c in ranked if score_chunk(c, terms) > 0]
    return (filtered or ranked)[:limit]
