"""Provider — SEC EDGAR 8-K / 10-Q context."""

from __future__ import annotations

from typing import Any, Dict

from configs.earnings_intelligence import SOURCE_SEC


def fetch_sec_context(ticker: str) -> Dict[str, Any]:
    try:
        from src.data_fetchers.sec_edgar_fetcher import fetch_sec_filing_context

        ctx = fetch_sec_filing_context(ticker, include_excerpt=True)
        data = ctx.to_dict()
        data["source"] = SOURCE_SEC
        data["document_excerpt"] = ctx.document_excerpt
        return data
    except Exception:
        return {"available": False, "source": SOURCE_SEC}
