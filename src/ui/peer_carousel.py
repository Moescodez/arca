"""Peer comparison carousel — same-sector / watchlist peers for ticker profiles."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.ui.ticker_logo import ticker_logo_html, resolve_logo_url
from src.ui.thesisiq_theme import esc


def _sector_of(record: Dict[str, Any]) -> str:
    sector = str(record.get("sector") or "").strip()
    if sector.lower() in ("unknown", "—", ""):
        fund = (record.get("analyst_reports") or {}).get("fundamentals") or {}
        sector = str(fund.get("sector") or fund.get("finnhubIndustry") or "").strip()
    return sector


def _default_peer_universe() -> List[str]:
    try:
        from configs.settings import SOXL_HOLDINGS, SWING_CANDIDATES

        seen: set[str] = set()
        out: List[str] = []
        for group in (SOXL_HOLDINGS, SWING_CANDIDATES):
            for t in group:
                sym = str(t).upper().strip()
                if sym and sym not in seen:
                    seen.add(sym)
                    out.append(sym)
        return out
    except Exception:
        return ["NVDA", "AMD", "AVGO", "INTC", "MU", "TSM", "QCOM", "MRVL"]


def _row_fields(record: Dict[str, Any]) -> Dict[str, Any]:
    from src.app.research_dashboard import build_research_row

    return build_research_row(record)


def build_peer_cards(
    ticker: str,
    records: Optional[List[Dict[str, Any]]] = None,
    *,
    max_peers: int = 8,
) -> List[Dict[str, Any]]:
    """Build peer card dicts for carousel — prefers same sector, then universe list."""
    sym = (ticker or "").upper().strip()
    if records is None:
        try:
            from src.app.research_dashboard import load_latest_research_records

            records, _, _ = load_latest_research_records()
        except Exception:
            records = []

    by_ticker = {str(r.get("ticker", "")).upper(): r for r in records if r.get("ticker")}
    anchor = by_ticker.get(sym) or {"ticker": sym, "sector": "unknown"}
    anchor_sector = _sector_of(anchor).lower()

    candidates: List[str] = []
    if anchor_sector not in ("unknown", "—", ""):
        for t, rec in sorted(by_ticker.items()):
            if t == sym:
                continue
            if _sector_of(rec).lower() == anchor_sector:
                candidates.append(t)

    for t in _default_peer_universe():
        if t != sym and t not in candidates:
            candidates.append(t)

    cards: List[Dict[str, Any]] = []
    for peer_sym in candidates:
        if peer_sym == sym:
            continue
        rec = by_ticker.get(peer_sym)
        if rec:
            row = _row_fields(rec)
            cards.append(
                {
                    "ticker": peer_sym,
                    "company_name": row.get("company_name") or peer_sym,
                    "logo_url": row.get("logo_url") or resolve_logo_url(peer_sym),
                    "current_price": row.get("current_price"),
                    "daily_change_pct": row.get("daily_change_pct"),
                    "sector": row.get("sector"),
                }
            )
        else:
            cards.append(
                {
                    "ticker": peer_sym,
                    "company_name": peer_sym,
                    "logo_url": resolve_logo_url(peer_sym),
                    "current_price": None,
                    "daily_change_pct": None,
                    "sector": None,
                }
            )
        if len(cards) >= max_peers:
            break
    return cards


def _format_price(price: Any) -> str:
    if price is None:
        return "—"
    try:
        return f"{float(price):.2f} USD"
    except (TypeError, ValueError):
        return str(price)


def _format_change(chg: Any) -> tuple[str, str]:
    if chg is None:
        return "—", "tv-flat"
    try:
        val = float(chg)
    except (TypeError, ValueError):
        return "—", "tv-flat"
    cls = "tv-up" if val > 0.001 else "tv-down" if val < -0.001 else "tv-flat"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.2f}%", cls


def peer_carousel_html(
    ticker: str,
    peers: Optional[List[Dict[str, Any]]] = None,
    *,
    title: str = "Related symbols",
) -> str:
    cards = peers if peers is not None else build_peer_cards(ticker)
    if not cards:
        return ""

    items = []
    for p in cards:
        psym = esc(p.get("ticker") or "")
        name = esc(p.get("company_name") or psym)
        price = esc(_format_price(p.get("current_price")))
        chg_text, chg_cls = _format_change(p.get("daily_change_pct"))
        logo = ticker_logo_html(psym, size=32, logo_url=p.get("logo_url"))
        items.append(
            f'<a class="peer-card" href="/research/ticker/{psym}">'
            f'<div class="peer-card-top">{logo}'
            f'<div class="peer-card-meta"><span class="peer-card-symbol">{psym}</span>'
            f'<span class="peer-card-name">{name}</span></div></div>'
            f'<div class="peer-card-bottom"><span class="peer-card-price">{price}</span>'
            f'<span class="peer-card-change {chg_cls}">{esc(chg_text)}</span></div></a>'
        )

    return (
        f'<section class="peer-carousel-section">'
        f'<div class="peer-carousel-header"><h2 class="tv-section-heading">{esc(title)}</h2>'
        f'<button type="button" class="peer-carousel-next" aria-label="Scroll peers" '
        f'onclick="document.getElementById(\'peerCarouselTrack\').scrollBy({{left:280,behavior:\'smooth\'}})">›</button></div>'
        f'<div class="peer-carousel-track" id="peerCarouselTrack">{"".join(items)}</div>'
        f"</section>"
    )
