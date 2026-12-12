"""Provider — Finnhub EPS surprise and earnings calendar."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from configs.earnings_intelligence import SOURCE_FINNHUB


def _period_to_report_date(period: Optional[str]) -> Optional[str]:
    if not period:
        return None
    try:
        from datetime import datetime, timedelta

        end = datetime.strptime(str(period)[:10], "%Y-%m-%d").date()
        est = end + timedelta(days=32)
        if est > datetime.now().date():
            return None
        return est.isoformat()
    except ValueError:
        return None


def fetch_finnhub_earnings(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper()
    result: Dict[str, Any] = {"available": False, "source": SOURCE_FINNHUB}
    try:
        from src.strategy.catalyst_intelligence import fetch_earnings_context, _finnhub_eps_context

        ctx = fetch_earnings_context(sym)
        eps = _finnhub_eps_context(sym)
        if ctx.get("available") or eps.get("finnhub_eps_available"):
            result.update(
                {
                    "available": True,
                    "last_earnings_date": ctx.get("last_earnings_date") or _period_to_report_date(eps.get("eps_report_period")),
                    "next_earnings_date": ctx.get("next_earnings_date"),
                    "earnings_source": ctx.get("source"),
                    **eps,
                }
            )
    except Exception:
        pass
    return result


def fetch_finnhub_news(ticker: str) -> Dict[str, Any]:
    try:
        from src.strategy.catalyst_research_engine import _fetch_finnhub_news_context

        data = _fetch_finnhub_news_context(ticker.upper())
        data["source"] = "finnhub_news"
        return data
    except Exception:
        return {"available": False, "headlines": [], "source": "finnhub_news"}
