"""Phase 9 — index local ThesisIQ artifacts for retrieval."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from src.assistant.assistant_schemas import SourceChunk
from src.research.board_sync import ensure_ticker_board_record
from src.research.ticker_data import (
    ARTIFACT_FILES,
    artifact_path,
    list_artifacts,
    load_artifact,
    load_universes_config,
    resolve_universe_tickers,
    source_status_for_artifact,
)

ROOT = Path(__file__).resolve().parents[2]

ARTIFACT_SECTIONS = {
    "profile.json": "Company",
    "technicals.json": "Technical View",
    "patterns.json": "Patterns",
    "risk_plan.json": "Risk Plan",
    "options_research.json": "Options View",
    "options_liquidity.json": "Options View",
    "confluence.json": "Confluence",
    "ai_thesis.json": "AI Thesis",
    "ai_research_brief.json": "AI Thesis",
    "news.json": "News View",
    "earnings_intel.json": "Earnings",
    "analysts.json": "Analyst View",
    "journal.json": "Journal View",
    "strategy_backtests.json": "Strategy",
    "workspace.json": "Workspace",
}


def _freshness(data: Optional[Dict[str, Any]]) -> str:
    if not data:
        return "missing"
    for key in ("updated_at", "generated_at", "as_of", "freshness"):
        if data.get(key):
            return str(data[key])
    return source_status_for_artifact(data)


def _chunk_from_fields(
    ticker: str,
    name: str,
    data: Dict[str, Any],
    fields: List[str],
) -> List[SourceChunk]:
    section = ARTIFACT_SECTIONS.get(name, name.replace(".json", ""))
    path = str(artifact_path(ticker, name))
    fresh = _freshness(data)
    chunks: List[SourceChunk] = []
    for fp in fields:
        val = data
        for part in fp.split("."):
            if not isinstance(val, dict):
                val = None
                break
            val = val.get(part)
        if val is None or val == "":
            continue
        summary = str(val)
        if len(summary) > 400:
            summary = summary[:397] + "..."
        chunks.append(
            SourceChunk(
                ticker=ticker,
                artifact_path=path,
                section=section,
                field_path=fp,
                summary=summary,
                freshness=fresh,
                confidence=str(data.get("confidence_label") or data.get("confidence") or "") or None,
            )
        )
    return chunks


def index_ticker(ticker: str) -> List[SourceChunk]:
    sym = ticker.upper().strip()
    chunks: List[SourceChunk] = []

    field_map = {
        "profile.json": ["company_name", "sector", "summary", "business_description"],
        "technicals.json": ["structure_explanation", "trend_summary", "price_location"],
        "technicals_by_timeframe.json": ["strongest_timeframe", "timeframes.1D.structure_label", "timeframes.1W.structure_label"],
        "patterns_by_timeframe.json": ["pattern_count", "patterns"],
        "patterns.json": ["patterns", "pattern_qa_status"],
        "risk_plan.json": ["risk_label", "invalidation", "target", "estimated_rr", "block_reasons"],
        "options_research.json": ["strategy_label", "explanation", "provider_status"],
        "confluence.json": ["confluence_score", "confluence_label", "explanation", "blockers"],
        "ai_thesis.json": [
            "ai_research_brief",
            "summary",
            "bullish_thesis",
            "bearish_thesis",
            "what_would_confirm",
            "what_would_invalidate",
        ],
        "ai_research_brief.json": ["summary", "ai_research_brief"],
        "news.json": ["impact_summary"],
        "earnings_intel.json": ["summary", "earnings_date"],
        "analysts.json": ["analyst_view.note", "system_view.target"],
        "journal.json": ["entries"],
        "strategy_backtests.json": ["strategy_match_score", "historical_success_rate"],
    }

    for name in ARTIFACT_FILES:
        data = load_artifact(sym, name)
        if not data:
            continue
        fps = field_map.get(name, [])
        if fps:
            chunks.extend(_chunk_from_fields(sym, name, data, fps))
        elif name == "news.json":
            items = data.get("items") or []
            if items:
                chunks.append(
                    SourceChunk(
                        ticker=sym,
                        artifact_path=str(artifact_path(sym, name)),
                        section="News View",
                        field_path="items[0].headline",
                        summary=str(items[0].get("headline") or "news cached"),
                        freshness=_freshness(data),
                    )
                )

    rec = ensure_ticker_board_record(sym)
    if rec.get("research_board_summary"):
        chunks.append(
            SourceChunk(
                ticker=sym,
                artifact_path=str(rec.get("board_source") or "board_record"),
                section="Board Record",
                field_path="research_board_summary.final_research_summary",
                summary=str((rec.get("research_board_summary") or {}).get("final_research_summary") or ""),
                freshness=str(rec.get("board_generated_at") or rec.get("synthesized_at") or "unknown"),
            )
        )
    return chunks


def index_watchlist() -> Dict[str, List[SourceChunk]]:
    tickers = set()
    for key in ("core_watchlist", "custom_watchlist", "semiconductor", "mega_cap_tech"):
        tickers.update(resolve_universe_tickers(key))
    return {sym: index_ticker(sym) for sym in sorted(tickers)}


def index_status() -> Dict[str, Any]:
    cfg = load_universes_config()
    universes = list((cfg.get("universes") or {}).keys())
    ticker_stats = []
    for key in universes[:8]:
        for sym in resolve_universe_tickers(key)[:5]:
            arts = list_artifacts(sym)
            ticker_stats.append(
                {
                    "ticker": sym,
                    "universe": key,
                    "artifacts_present": sum(1 for v in arts.values() if v == "present"),
                    "chunks": len(index_ticker(sym)),
                }
            )
    return {
        "universes_indexed": universes,
        "sample_tickers": ticker_stats,
        "research_only": True,
    }
