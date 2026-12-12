"""Ticker logo URL resolution and HTML helpers (TradingView CDN + initials fallback)."""

from __future__ import annotations

import html
import urllib.parse
from typing import Any, Optional

TRADINGVIEW_LOGO_BASE = "https://s3-symbol-logo.tradingview.com"

TICKER_SLUG_MAP: dict[str, str] = {
    "NVDA": "nvidia",
    "AMD": "advanced-micro-devices",
    "PLTR": "palantir",
    "META": "meta-platforms",
    "TSLA": "tesla",
    "COIN": "coinbase",
    "UNH": "unitedhealth",
    "GOOG": "alphabet",
    "GOOGL": "alphabet",
    "AAPL": "apple",
    "MSFT": "microsoft",
    "AMZN": "amazon",
    "BRK.A": "berkshire-hathaway",
    "BRK.B": "berkshire-hathaway",
    "BRKB": "berkshire-hathaway",
    "QQQ": "invesco-qqq-trust",
    "SPY": "spdr-sp-500",
    "SMH": "vaneck-semiconductor",
    "INTC": "intel",
    "AVGO": "broadcom",
    "MU": "micron-technology",
    "ASML": "asml",
    "TSM": "taiwan-semiconductor",
    "CRM": "salesforce",
    "NFLX": "netflix",
    "JPM": "jpmorgan-chase",
    "V": "visa",
    "MA": "mastercard",
    "BAC": "bank-of-america",
    "WMT": "walmart",
    "DIS": "walt-disney",
    "BA": "boeing",
    "XOM": "exxon-mobil",
    "CVX": "chevron",
    "PFE": "pfizer",
    "JNJ": "johnson-johnson",
    "SOXL": "direxion-daily-semiconductor-bull-3x",
}

# Full legal / display names when artifacts only store the symbol.
TICKER_COMPANY_NAMES: dict[str, str] = {
    "PLTR": "Palantir Technologies Inc.",
    "AMD": "Advanced Micro Devices, Inc.",
    "NVDA": "NVIDIA Corporation",
    "META": "Meta Platforms, Inc.",
    "TSLA": "Tesla, Inc.",
    "COIN": "Coinbase Global, Inc.",
    "UNH": "UnitedHealth Group Incorporated",
    "AAPL": "Apple Inc.",
    "MSFT": "Microsoft Corporation",
    "GOOG": "Alphabet Inc.",
    "GOOGL": "Alphabet Inc.",
    "AMZN": "Amazon.com, Inc.",
    "INTC": "Intel Corporation",
    "AVGO": "Broadcom Inc.",
    "MU": "Micron Technology, Inc.",
    "ASML": "ASML Holding N.V.",
    "TSM": "Taiwan Semiconductor Manufacturing Company Limited",
    "CRM": "Salesforce, Inc.",
    "NFLX": "Netflix, Inc.",
    "JPM": "JPMorgan Chase & Co.",
    "QQQ": "Invesco QQQ Trust",
    "SPY": "SPDR S&P 500 ETF Trust",
    "SMH": "VanEck Semiconductor ETF",
}


def _clean_name(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in ("unknown", "—", "-", "n/a"):
        return None
    return text


def resolve_company_name(
    ticker: str,
    *,
    record: Optional[dict[str, Any]] = None,
    overview: Optional[dict[str, Any]] = None,
) -> str:
    """Best-effort company display name (never returns bare symbol when a real name exists)."""
    sym = (ticker or "").upper().strip()
    rec = record or {}
    ov = overview or {}

    for source in (ov, rec, rec.get("company_profile") or {}, rec.get("profile") or {}):
        if not isinstance(source, dict):
            continue
        for key in ("company_name", "name", "longName", "shortName", "short_name"):
            val = _clean_name(source.get(key))
            if val and val.upper() != sym:
                return val

    fund = rec.get("fundamentals") or rec.get("analyst_reports", {}).get("fundamentals") or {}
    if isinstance(fund, dict):
        for key in ("company_name", "name", "short_name"):
            val = _clean_name(fund.get(key))
            if val and val.upper() != sym:
                return val

    mapped = TICKER_COMPANY_NAMES.get(sym)
    if mapped:
        return mapped

    fallback = _clean_name(ov.get("company_name")) or _clean_name(rec.get("company_name"))
    return fallback or sym

_AVATAR_COLORS = (
    "#089981",
    "#2962FF",
    "#F23645",
    "#FF9800",
    "#9C27B0",
    "#00BCD4",
    "#795548",
    "#607D8B",
)


def tradingview_slug(ticker: str) -> str:
    sym = (ticker or "").upper().strip()
    if sym in TICKER_SLUG_MAP:
        return TICKER_SLUG_MAP[sym]
    return sym.lower().replace(".", "-").replace(" ", "-")


def resolve_logo_url(ticker: str, record_logo_url: Optional[str] = None) -> str:
    """Resolve logo URL: record override → TradingView CDN."""
    if record_logo_url:
        return str(record_logo_url)
    slug = tradingview_slug(ticker)
    return f"{TRADINGVIEW_LOGO_BASE}/{slug}--big.svg"


def ticker_initials(ticker: str) -> str:
    sym = (ticker or "").upper().strip()
    if len(sym) <= 2:
        return sym
    letters = "".join(c for c in sym if c.isalpha())[:2]
    return letters or sym[:2]


def ticker_avatar_color(ticker: str) -> str:
    sym = (ticker or "").upper()
    idx = sum(ord(c) for c in sym) * 37
    return _AVATAR_COLORS[idx % len(_AVATAR_COLORS)]


def initials_avatar_data_uri(ticker: str, *, size: int = 32) -> str:
    initials = html.escape(ticker_initials(ticker))
    color = ticker_avatar_color(ticker)
    font_size = max(10, size // 3)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}">'
        f'<circle cx="{size // 2}" cy="{size // 2}" r="{size // 2}" fill="{color}"/>'
        f'<text x="50%" y="50%" text-anchor="middle" dominant-baseline="central" '
        f'fill="#ffffff" font-family="system-ui,sans-serif" font-size="{font_size}" '
        f'font-weight="600">{initials}</text></svg>'
    )
    return "data:image/svg+xml," + urllib.parse.quote(svg)


def ticker_logo_html(
    ticker: str,
    *,
    size: int = 32,
    logo_url: Optional[str] = None,
    css_class: str = "ticker-logo",
) -> str:
    sym = html.escape((ticker or "").upper().strip())
    url = html.escape(resolve_logo_url(ticker, logo_url))
    fallback = html.escape(initials_avatar_data_uri(ticker, size=size), quote=True)
    return (
        f'<img class="{css_class}" src="{url}" alt="{sym}" width="{size}" height="{size}" '
        f'loading="lazy" onerror="this.onerror=null;this.src=\'{fallback}\';">'
    )


def ticker_symbol_cell_html(
    ticker: str,
    *,
    company_name: Optional[str] = None,
    sector: Optional[str] = None,
    href: Optional[str] = None,
    logo_url: Optional[str] = None,
    size: int = 32,
) -> str:
    sym = (ticker or "").upper().strip()
    link = href or f"/research/ticker/{html.escape(sym)}"
    name = company_name or sym
    show_name = name and name.upper() != sym
    logo = ticker_logo_html(sym, size=size, logo_url=logo_url)
    name_html = (
        f'<span class="ticker-company-name">{html.escape(str(name))}</span>'
        if show_name
        else ""
    )
    sector_html = (
        f'<span class="ticker-sector-tag">{html.escape(str(sector))}</span>'
        if sector and str(sector).lower() not in ("unknown", "—", "")
        else ""
    )
    return (
        f'<div class="ticker-symbol-cell">'
        f"{logo}"
        f'<div class="ticker-symbol-meta">'
        f'<div class="ticker-symbol-line">'
        f'<a class="ticker-symbol-link" href="{html.escape(link)}">{html.escape(sym)}</a>'
        f"{name_html}"
        f"</div>"
        f"{sector_html}"
        f"</div></div>"
    )


def ticker_logo_api_payload(ticker: str, record: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    rec = record or {}
    record_logo = rec.get("logo_url") or (rec.get("company_profile") or {}).get("logo_url")
    slug = tradingview_slug(ticker)
    return {
        "ticker": (ticker or "").upper().strip(),
        "logo_url": resolve_logo_url(ticker, record_logo),
        "slug": slug,
        "initials": ticker_initials(ticker),
        "initials_avatar": initials_avatar_data_uri(ticker),
        "company_name": resolve_company_name(ticker, record=rec),
    }
