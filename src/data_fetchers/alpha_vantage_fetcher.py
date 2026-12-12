"""
Alpha Vantage fundamentals fetcher — Wave 2 enrichment for company evaluation.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

import requests

logger = logging.getLogger(__name__)

CACHE_DIR = Path(__file__).resolve().parents[2] / ".cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
CACHE_TTL_SECONDS = 6 * 3600
RATE_LIMIT_DELAY = 12.0  # free tier: 5 calls/min


class AlphaVantageFetcher:
    """Company overview and fundamentals via Alpha Vantage OVERVIEW endpoint."""

    BASE_URL = "https://www.alphavantage.co/query"

    def __init__(self):
        self._api_key = (os.getenv("ALPHA_VANTAGE_API_KEY", "") or "").strip()
        self._last_call = 0.0
        self._session = requests.Session()

    def _rate_limit(self) -> None:
        elapsed = time.time() - self._last_call
        if elapsed < RATE_LIMIT_DELAY:
            time.sleep(RATE_LIMIT_DELAY - elapsed)
        self._last_call = time.time()

    def _cache_path(self, symbol: str) -> Path:
        return CACHE_DIR / f"alpha_overview_{symbol.upper()}.json"

    def _read_cache(self, symbol: str) -> Optional[Dict[str, Any]]:
        path = self._cache_path(symbol)
        if not path.exists():
            return None
        try:
            if time.time() - path.stat().st_mtime > CACHE_TTL_SECONDS:
                return None
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _write_cache(self, symbol: str, data: Dict[str, Any]) -> None:
        try:
            self._cache_path(symbol).write_text(json.dumps(data), encoding="utf-8")
        except Exception as exc:
            logger.debug("Alpha cache write failed: %s", exc)

    def fetch_overview(self, ticker: str) -> Dict[str, Any]:
        """Return normalized fundamentals or available=False."""
        symbol = ticker.upper().strip()
        cached = self._read_cache(symbol)
        if cached is not None:
            return cached

        payload: Dict[str, Any] = {
            "ticker": symbol,
            "available": False,
            "source": "alpha_vantage",
        }
        if not self._api_key:
            return payload

        self._rate_limit()
        try:
            resp = self._session.get(
                self.BASE_URL,
                params={"function": "OVERVIEW", "symbol": symbol, "apikey": self._api_key},
                timeout=30,
            )
            data = resp.json() if resp.ok else {}
            if not data or data.get("Symbol") is None:
                if "Note" in data or "Information" in data:
                    payload["rate_limited"] = True
                self._write_cache(symbol, payload)
                return payload

            def _pct(raw: Optional[str]) -> Optional[float]:
                if raw in (None, "", "None"):
                    return None
                try:
                    return float(raw)
                except (TypeError, ValueError):
                    return None

            payload.update(
                {
                    "available": True,
                    "sector": data.get("Sector"),
                    "industry": data.get("Industry"),
                    "market_cap": _pct(data.get("MarketCapitalization")),
                    "profit_margin": _pct(data.get("ProfitMargin")),
                    "operating_margin": _pct(data.get("OperatingMarginTTM")),
                    "revenue_growth": _pct(data.get("QuarterlyRevenueGrowthYOY")),
                    "earnings_growth": _pct(data.get("QuarterlyEarningsGrowthYOY")),
                    "trailing_pe": _pct(data.get("PERatio")),
                    "beta": _pct(data.get("Beta")),
                    "eps": _pct(data.get("EPS")),
                    "name": data.get("Name"),
                }
            )
        except Exception as exc:
            logger.debug("Alpha Vantage overview failed for %s: %s", symbol, exc)

        self._write_cache(symbol, payload)
        return payload


def clear_alpha_vantage_cache() -> None:
    for path in CACHE_DIR.glob("alpha_overview_*.json"):
        try:
            path.unlink()
        except OSError:
            pass
