"""
DATAFILL2 / FULL-CYCLE1 — Merge DATAFILL + TV-equivalent caches into research records.

Applied at scan time (before analyst desks) and at read time for legacy exports.
Research-only. Never invents values — only applies cached corroborated data.
Does not override Avoid/BAD_RISK classification or daily risk gates from scan.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[3]


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _load_price_cache(ticker: str) -> Optional[Dict[str, Any]]:
    return _read_json(ROOT / "data" / "cache" / "multi_source" / f"{ticker.upper()}_price.json")


def _load_fundamentals_cache(ticker: str) -> Optional[Dict[str, Any]]:
    return _read_json(ROOT / "data" / "cache" / "fundamentals" / f"{ticker.upper()}_fundamentals_normalized.json")


def _load_catalyst_cache(ticker: str) -> Optional[Dict[str, Any]]:
    return _read_json(ROOT / "data" / "cache" / "catalysts" / f"{ticker.upper()}_catalysts_normalized.json")


def _load_sec_cache(ticker: str) -> Optional[Dict[str, Any]]:
    return _read_json(ROOT / "data" / "cache" / "sec" / f"{ticker.upper()}_sec_summary.json")


def _load_options_cache(ticker: str) -> Optional[Dict[str, Any]]:
    return _read_json(ROOT / "data" / "cache" / "options" / f"{ticker.upper()}_options_chain_normalized.json")


def _load_backtest_cache(ticker: str) -> Optional[Dict[str, Any]]:
    return _read_json(ROOT / "data" / "cache" / "backtests" / f"{ticker.upper()}_pattern_backtest.json")


def _apply_options_cache(rec: Dict[str, Any], opts: Dict[str, Any]) -> None:
    chain = bool(opts.get("chain_available"))
    rec["options_chain_available"] = chain
    rec["options_chain_data_available"] = chain
    rec["options_data_status"] = opts.get("options_data_status")
    if opts.get("liquidity_label"):
        rec["options_label"] = opts["liquidity_label"]
    reports = dict(rec.get("analyst_reports") or {})
    desk = dict(reports.get("options") or {})
    desk.update(
        {
            "options_chain_data_available": chain,
            "options_data_status": opts.get("options_data_status"),
            "expiration_count": opts.get("expiration_count"),
            "nearest_expiration": opts.get("nearest_expiration"),
            "manual_contract_review_required": opts.get("manual_contract_review_required", True),
            "options_realism_label": desk.get("options_realism_label")
            or ("Needs liquidity confirmation" if chain else "Insufficient chain data"),
        }
    )
    reports["options"] = desk
    rec["analyst_reports"] = reports


def _apply_backtest_cache(rec: Dict[str, Any], bt: Dict[str, Any]) -> None:
    label = str(bt.get("dependability_label") or "INSUFFICIENT")
    sample = bt.get("sample_size") or bt.get("historical_sample_size")
    rec["historical_dependability_label"] = label
    rec["backtest_edge_label"] = label
    rec["backtest_validation_status"] = bt.get("validation_status") or "legacy_unverified"
    if sample is not None:
        rec["historical_sample_size"] = sample
        rec["backtest_sample_size"] = sample
    if bt.get("historical_win_rate") is not None:
        rec["historical_win_rate"] = bt["historical_win_rate"]
    if bt.get("false_breakout_rate") is not None:
        rec["historical_false_breakout_rate"] = bt["false_breakout_rate"]
    reports = dict(rec.get("analyst_reports") or {})
    desk = dict(reports.get("backtest") or {})
    desk.update(
        {
            "backtest_edge_label": label,
            "sample_size": sample,
            "historical_win_rate": bt.get("historical_win_rate"),
            "false_breakout_rate": bt.get("false_breakout_rate"),
            "insufficient_sample_warning": bt.get("insufficient_sample_warning", label == "INSUFFICIENT"),
            "validation_status": bt.get("validation_status") or "legacy_unverified",
            "validation": bt.get("validation") or {},
            "methodology_version": bt.get("methodology_version"),
            "expectancy": bt.get("expectancy"),
        }
    )
    reports["backtest"] = desk
    rec["analyst_reports"] = reports


def cache_field_value(ticker: str, field_name: str) -> Optional[Any]:
    """Return a field value from DATAFILL caches if present (for coverage audit)."""
    sym = ticker.upper()
    fund = _load_fundamentals_cache(sym)
    if fund and fund.get("normalized"):
        norm = fund["normalized"]
        if field_name in norm and norm[field_name] is not None:
            return norm[field_name]
    cat = _load_catalyst_cache(sym)
    if cat:
        mapping = {
            "earnings_calendar": cat.get("next_earnings_date"),
            "latest_news": cat.get("major_news"),
            "earnings_date": cat.get("next_earnings_date"),
        }
        if field_name in mapping and mapping[field_name]:
            return mapping[field_name]
    price = _load_price_cache(sym)
    if field_name == "current_price" and price:
        corr = price.get("corroborated") or {}
        return corr.get("canonical_value")
    sec = _load_sec_cache(sym)
    if sec and field_name in ("sec_filing_summaries", "business_description") and sec.get("filings_found"):
        return sec.get("recent_filings")
    opts = _load_options_cache(sym)
    if opts and field_name == "options_chain" and opts.get("chain_available"):
        return opts.get("expirations")
    return None


def _revalidate_price_gate_from_ohlcv(rec: Dict[str, Any], ticker: str) -> Dict[str, Any]:
    """Re-run price sanity on OHLCV when scan stamped BAD_DATA but cache is now valid."""
    if str(rec.get("data_status") or "") != "BAD_DATA":
        return rec
    try:
        from src.data_fetchers.ohlcv_cache import read_cache
        from src.processors.indicators import IndicatorEngine
        from src.processors.price_sanity import apply_price_gate_to_record, validate_ticker_price

        df, _ = read_cache(ticker, "6mo", "1d")
        if df is None or df.empty:
            return rec
        engine = IndicatorEngine()
        if len(df) >= 50:
            indicators = engine.calculate(df, ticker)
        else:
            from dataclasses import replace

            price = float(rec.get("current_price") or df["Close"].iloc[-1])
            indicators = replace(
                engine._default_snapshot(ticker, "1D"),
                price=price,
                date=str(df.index[-1])[:10],
            )
        gate = validate_ticker_price(
            df,
            indicators,
            ticker=ticker,
            quote_price=rec.get("current_price") or rec.get("regular_market_price"),
        )
        if gate.status == "BAD_DATA":
            return rec
        apply_price_gate_to_record(rec, gate)
        meta = dict(rec.get("datafill_enrichment") or {})
        meta["ohlcv_price_revalidated"] = True
        meta.setdefault("warnings", []).append(
            f"Scan BAD_DATA cleared by OHLCV revalidation → {gate.status}"
        )
        rec["datafill_enrichment"] = meta
    except Exception:
        pass
    return rec


def enrich_record_from_datafill(record: Dict[str, Any], *, refresh_live: bool = True) -> Dict[str, Any]:
    """Apply DATAFILL caches to a scan record without weakening desk gates."""
    rec = dict(record)
    ticker = str(rec.get("ticker") or "").upper()
    if not ticker:
        return rec

    try:
        from src.data.market_data_service import refresh_record_live_price
        from src.utils.market_session import get_market_session

        if refresh_live and get_market_session().prefer_live_quotes:
            rec = refresh_record_live_price(rec)
    except Exception:
        pass

    meta: Dict[str, Any] = dict(rec.get("datafill_enrichment") or {})
    warnings: List[str] = list(meta.get("warnings") or [])

    price = _load_price_cache(ticker)
    if price:
        corr = price.get("corroborated") or {}
        canonical = corr.get("canonical_value")
        if canonical is not None:
            rec["current_price"] = canonical
            rec["price_source"] = corr.get("canonical_source") or rec.get("price_source")
            meta["price_cache_applied"] = True
        agreement = str(corr.get("agreement_status") or price.get("status") or "")
        rec["source_agreement_status"] = agreement or rec.get("source_agreement_status")
        if agreement in ("Confirmed", "Minor Difference") and rec.get("data_status") == "BAD_DATA":
            rec["data_status"] = "OK"
            meta["price_status_refreshed"] = True
            warnings.append("Scan data_status was BAD_DATA — overridden by fresh price corroboration cache")
        elif agreement == "Single Source":
            warnings.append("Price is single-source — manual review recommended")

    fund = _load_fundamentals_cache(ticker)
    if fund and fund.get("normalized"):
        snap = dict(rec.get("fundamentals_snapshot") or {})
        for k, v in fund["normalized"].items():
            if v is not None and snap.get(k) is None:
                snap[k] = v
        rec["fundamentals_snapshot"] = snap
        meta["fundamentals_cache_fields"] = fund.get("fields_present", 0)
        if fund.get("agreement", {}).get("single_source_warning"):
            warnings.append("Fundamentals partially single-source")

    cat = _load_catalyst_cache(ticker)
    if cat:
        if cat.get("next_earnings_date") and not rec.get("next_earnings_date"):
            rec["next_earnings_date"] = cat["next_earnings_date"]
        if cat.get("last_earnings_date") and not rec.get("last_earnings_date"):
            rec["last_earnings_date"] = cat["last_earnings_date"]
        elif cat.get("earnings_events") and not rec.get("last_earnings_date"):
            last = _last_past_earnings_from_events(cat.get("earnings_events") or [])
            if last:
                rec["last_earnings_date"] = last
        if cat.get("major_news"):
            rec["latest_news"] = cat.get("major_news")
            reports = dict(rec.get("analyst_reports") or {})
            catalyst = dict(reports.get("catalyst") or {})
            catalyst["major_news"] = cat.get("major_news")
            reports["catalyst"] = catalyst
            rec["analyst_reports"] = reports
            ds = dict(rec.get("data_sources") or {})
            if str(ds.get("news", "")).lower() in ("", "missing", "skipped"):
                ds["news"] = "available"
                rec["data_sources"] = ds
        meta["catalyst_cache_sources"] = cat.get("source_count", 0)
        meta["catalyst_news_cached"] = bool(cat.get("major_news"))

    try:
        from src.data.earnings_history.queries import earnings_context_from_history

        hist = earnings_context_from_history(ticker)
        if hist.get("available"):
            if hist.get("last_earnings_date") and not rec.get("last_earnings_date"):
                rec["last_earnings_date"] = hist["last_earnings_date"]
            if hist.get("next_earnings_date") and not rec.get("next_earnings_date"):
                rec["next_earnings_date"] = hist["next_earnings_date"]
            meta["earnings_history_events"] = hist.get("past_event_count", 0)
            meta["earnings_history_backtest_ready"] = hist.get("backtest_ready", False)
    except Exception:
        pass

    try:
        from src.data.earnings_history.timing import build_earnings_timing_context

        timing = build_earnings_timing_context(ticker, thesis_window_days=30)
        if timing.get("next_earnings_date") and not rec.get("next_earnings_date"):
            rec["next_earnings_date"] = timing["next_earnings_date"]
        if timing.get("last_earnings_date") and not rec.get("last_earnings_date"):
            rec["last_earnings_date"] = timing["last_earnings_date"]
        if timing.get("next_earnings_date"):
            rec["earnings_timing_phase"] = timing.get("timing_phase")
            rec["in_earnings_thesis_window"] = timing.get("in_thesis_window")
            rec["earnings_timing_note"] = timing.get("trade_timing_note")
            meta["earnings_timing"] = {
                "thesis_window_start": timing.get("thesis_window_start"),
                "thesis_window_end": timing.get("thesis_window_end"),
                "days_until_next": timing.get("days_until_next_earnings"),
                "future_events": timing.get("future_events") or [],
            }
    except Exception:
        pass

    sec = _load_sec_cache(ticker)
    if sec and sec.get("filings_found"):
        rec["sec_filing_handles"] = sec.get("recent_filings") or sec.get("filing_urls")
        rec["sec_filings_available"] = True
        if sec.get("latest_8k_date") and not rec.get("last_earnings_date"):
            rec["last_earnings_date"] = sec["latest_8k_date"]
        if sec.get("latest_10q_date"):
            rec["sec_latest_10q_date"] = sec["latest_10q_date"]
        if sec.get("latest_8k_date"):
            rec["sec_latest_8k_date"] = sec["latest_8k_date"]
        meta["sec_filings_found"] = sec.get("filings_found")

    opts = _load_options_cache(ticker)
    if opts:
        _apply_options_cache(rec, opts)
        meta["options_data_status"] = opts.get("options_data_status")

    bt = _load_backtest_cache(ticker)
    if bt:
        _apply_backtest_cache(rec, bt)
        meta["backtest_cache_applied"] = True
        meta["backtest_dependability_label"] = bt.get("dependability_label")

    meta["warnings"] = warnings
    meta["enriched_at"] = price.get("fetched_at") if price else meta.get("enriched_at")
    rec["datafill_enrichment"] = meta
    return _revalidate_price_gate_from_ohlcv(rec, ticker)


def enrich_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [enrich_record_from_datafill(r) for r in records]


def tv_earnings_context_from_cache(ticker: str) -> Dict[str, Any]:
    """Load last/next earnings dates from TV-MIRROR1 earnings cache."""
    try:
        from src.data.tradingview_equivalent_router import load_tv_equivalent_cache

        cached = load_tv_equivalent_cache(ticker, "earnings")
    except Exception:
        cached = None
    if not cached:
        return {}
    cv = cached.get("canonical_values") or {}
    last = cv.get("last_earnings_date")
    nxt = cv.get("next_earnings_date")
    if not last and not nxt:
        for field, resolution in (cached.get("field_resolutions") or {}).items():
            if not isinstance(resolution, dict):
                continue
            val = resolution.get("canonical_value")
            if field == "last_earnings_date" and val:
                last = val
            if field == "next_earnings_date" and val:
                nxt = val
    if not last and not nxt:
        return {}
    return {
        "available": True,
        "source": "tv_equivalent",
        "last_earnings_date": last,
        "next_earnings_date": nxt,
    }


def _canonical_map(cached: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not cached:
        return {}
    out = dict(cached.get("canonical_values") or {})
    for field, resolution in (cached.get("field_resolutions") or {}).items():
        if isinstance(resolution, dict) and resolution.get("canonical_value") is not None:
            out.setdefault(field, resolution["canonical_value"])
    return out


def _build_tv_guidance_proxy(
    estimates_cv: Dict[str, Any],
    earnings_cv: Dict[str, Any],
) -> str:
    parts: List[str] = []
    rating = estimates_cv.get("analyst_rating_consensus")
    if rating:
        parts.append(f"Analyst consensus: {rating}")
    forward_eps = estimates_cv.get("forward_eps_estimate")
    if forward_eps is not None:
        parts.append(f"Forward EPS estimate: {forward_eps}")
    target = estimates_cv.get("average_price_target")
    if target is not None:
        parts.append(f"Average price target: {target}")
    surprise = earnings_cv.get("eps_surprise_pct")
    if surprise is not None:
        try:
            parts.append(f"Last EPS surprise: {float(surprise):+.1f}%")
        except (TypeError, ValueError):
            parts.append(f"Last EPS surprise: {surprise}")
    return "; ".join(parts)


def _apply_tv_catalyst_fields(rec: Dict[str, Any], ticker: str) -> None:
    """Promote TV-MIRROR1 earnings/news/estimates into catalyst desk fields (Quartr substitute)."""
    try:
        from src.data.tradingview_equivalent_router import load_tv_equivalent_cache
    except Exception:
        return

    earnings_cv = _canonical_map(load_tv_equivalent_cache(ticker, "earnings"))
    estimates_cv = _canonical_map(load_tv_equivalent_cache(ticker, "estimates"))
    news_cached = load_tv_equivalent_cache(ticker, "news")

    if earnings_cv.get("last_earnings_date") and not rec.get("last_earnings_date"):
        rec["last_earnings_date"] = earnings_cv["last_earnings_date"]
    if earnings_cv.get("next_earnings_date") and not rec.get("next_earnings_date"):
        rec["next_earnings_date"] = earnings_cv["next_earnings_date"]
    if earnings_cv.get("eps_surprise_pct") is not None and rec.get("eps_surprise_pct") is None:
        rec["eps_surprise_pct"] = earnings_cv["eps_surprise_pct"]

    proxy = _build_tv_guidance_proxy(estimates_cv, earnings_cv)
    if proxy and not rec.get("guidance_comment"):
        rec["guidance_comment"] = proxy
        rec["tv_guidance_proxy"] = proxy

    if news_cached and _canonical_map(news_cached):
        ds = dict(rec.get("data_sources") or {})
        if str(ds.get("news", "")).lower() in ("", "missing", "skipped"):
            ds["news"] = "available"
            rec["data_sources"] = ds

    groups_with_data = sum(
        1
        for g in ("earnings", "news", "estimates", "overview")
        if load_tv_equivalent_cache(ticker, g)
    )
    if groups_with_data >= 2 or (groups_with_data >= 1 and (proxy or rec.get("last_earnings_date"))):
        rec["tradingview_equivalent_connected"] = True
        integrations = dict(rec.get("data_integrations") or {})
        integrations["tradingview_equivalent"] = "available"
        rec["data_integrations"] = integrations
        if not rec.get("document_context_available"):
            rec["document_context_available"] = True
        if not rec.get("tv_guidance_proxy"):
            rec["tv_guidance_proxy"] = (
                proxy
                or "TV-MIRROR1 connected — analyst estimates/guidance via official APIs (Quartr optional)"
            )
    elif groups_with_data >= 1:
        rec["tradingview_equivalent_connected"] = True
        integrations = dict(rec.get("data_integrations") or {})
        integrations["tradingview_equivalent"] = "available"
        rec["data_integrations"] = integrations
        if not rec.get("document_context_available"):
            rec["document_context_available"] = True
        if not rec.get("tv_guidance_proxy"):
            rec["tv_guidance_proxy"] = "TV-MIRROR1 connected — analyst estimates/guidance via official APIs (Quartr optional)"


def enrich_record_from_tv_equivalent(record: Dict[str, Any]) -> Dict[str, Any]:
    """Merge TradingView-equivalent canonical cache fields into a record."""
    rec = dict(record)
    ticker = str(rec.get("ticker") or "").upper()
    if not ticker:
        return rec

    try:
        from src.data.tv_equivalent.run import ticker_hub_payload

        hub = ticker_hub_payload(ticker)
    except Exception:
        hub = {"available": False, "groups": {}}

    meta: Dict[str, Any] = dict(rec.get("tv_equivalent_enrichment") or {})
    groups = hub.get("groups") or {}
    hub_summary: Dict[str, Any] = {}
    merged_fields = 0
    snap = dict(rec.get("fundamentals_snapshot") or {})

    for group_name, info in groups.items():
        if not isinstance(info, dict):
            continue
        hub_summary[group_name] = {
            "coverage_pct": info.get("coverage_pct"),
            "source_agreement": info.get("source_agreement"),
            "fetched_at": info.get("fetched_at"),
            "missing_count": len(info.get("missing_fields") or []),
        }
        for field, val in (info.get("canonical_values") or {}).items():
            if val is not None and snap.get(field) is None:
                snap[field] = val
                merged_fields += 1
        for field, resolution in (info.get("field_resolutions") or {}).items():
            if not isinstance(resolution, dict):
                continue
            val = resolution.get("canonical_value")
            if val is not None and snap.get(field) is None:
                snap[field] = val
                merged_fields += 1

    if snap:
        rec["fundamentals_snapshot"] = snap

    _apply_tv_catalyst_fields(rec, ticker)

    rec["tv_equivalent_hub"] = {
        "available": bool(hub.get("available")),
        "groups": hub_summary,
    }
    meta["fields_merged"] = merged_fields
    meta["available"] = bool(hub.get("available")) or bool(rec.get("tradingview_equivalent_connected"))
    meta["group_count"] = len(groups)
    meta["catalyst_context"] = bool(rec.get("tradingview_equivalent_connected"))
    meta["guidance_proxy_available"] = bool(rec.get("tv_guidance_proxy") or rec.get("guidance_comment"))
    rec["tv_equivalent_enrichment"] = meta
    return rec


def enrich_record_full_cycle(
    record: Dict[str, Any],
    *,
    cycle_id: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Apply DATAFILL + TV-equivalent caches and stamp FULL-CYCLE1 provenance."""
    rec = dict(record)
    if (
        not force
        and rec.get("full_cycle_enriched_at")
        and cycle_id
        and rec.get("full_cycle_id") == cycle_id
    ):
        return rec

    rec = enrich_record_from_datafill(rec)
    rec = enrich_record_from_tv_equivalent(rec)

    ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    if cycle_id:
        rec["full_cycle_id"] = cycle_id
    rec["full_cycle_enriched_at"] = ts

    df_meta = rec.get("datafill_enrichment") or {}
    tv_meta = rec.get("tv_equivalent_enrichment") or {}
    rec["record_provenance"] = {
        "full_cycle_id": rec.get("full_cycle_id"),
        "full_cycle_enriched_at": ts,
        "datafill_price_applied": bool(df_meta.get("price_cache_applied")),
        "datafill_fundamentals_fields": df_meta.get("fundamentals_cache_fields"),
        "tv_equivalent_available": bool(tv_meta.get("available")),
        "tv_equivalent_fields_merged": tv_meta.get("fields_merged"),
    }
    return rec


def enrich_records_full_cycle(
    records: List[Dict[str, Any]],
    *,
    cycle_id: Optional[str] = None,
    force: bool = False,
) -> List[Dict[str, Any]]:
    return [enrich_record_full_cycle(r, cycle_id=cycle_id, force=force) for r in records]


def _apply_cached_desk_data(rec: Dict[str, Any], ticker: str) -> Dict[str, Any]:
    """Lightweight cache merge for options/backtest — safe on every read."""
    opts = _load_options_cache(ticker)
    if opts:
        _apply_options_cache(rec, opts)
    bt = _load_backtest_cache(ticker)
    if bt:
        _apply_backtest_cache(rec, bt)
    from src.research.ticker_data import load_artifact

    fundamentals = load_artifact(ticker, "fundamentals.json") or {}
    if fundamentals.get("source") == "normalized_financial_cache":
        reports = dict(rec.get("analyst_reports") or {})
        reports["fundamentals"] = fundamentals
        rec["analyst_reports"] = reports
        rec["company_evaluation_label"] = fundamentals.get("foundation_label")
    return rec


def _last_past_earnings_from_events(events: List[Dict[str, Any]]) -> Optional[str]:
    from datetime import date, datetime

    today = date.today()
    past: List[date] = []
    for ev in events or []:
        raw = ev.get("date") or ev.get("earningsDate") or ev.get("reportDate")
        if not raw:
            continue
        try:
            dt = datetime.strptime(str(raw)[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if dt <= today:
            past.append(dt)
    return max(past).isoformat() if past else None


def rebuild_analyst_pipeline(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Re-rank records so catalyst/technical desks reflect enriched field values."""
    from src.opportunity.scoring import rank_opportunities
    from src.strategy.catalyst_intelligence import clear_catalyst_cache

    if not records:
        return []
    clear_catalyst_cache()
    return rank_opportunities([dict(r) for r in records])


def enrich_records_if_needed(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Read-time helper: re-apply DATAFILL + TV-MIRROR1 caches; revalidate stale BAD_DATA."""
    out: List[Dict[str, Any]] = []
    for record in records:
        rec = dict(record)
        ticker = str(rec.get("ticker") or "").upper()
        rec = enrich_record_from_datafill(rec, refresh_live=False)
        rec = enrich_record_from_tv_equivalent(rec)
        rec = _revalidate_price_gate_from_ohlcv(rec, ticker)
        rec = _apply_cached_desk_data(rec, ticker)
        out.append(rec)
    return out


def top_blocker_summary(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Aggregate Top 5 block reasons after enrichment."""
    from src.opportunity.backtest_first_ranker import rank_top_candidates

    ranked = rank_top_candidates(enrich_records_if_needed(records), top_n=5, cached_only=True)
    counts: Dict[str, int] = {}
    for b in ranked.get("blocked_candidates") or []:
        for reason in b.get("block_reasons") or []:
            counts[reason] = counts.get(reason, 0) + 1
    return {
        "top5_qualified": len(ranked.get("candidates") or []),
        "top5_blocked": len(ranked.get("blocked_candidates") or []),
        "defensive_mode": ranked.get("defensive_mode"),
        "no_candidates_message": ranked.get("no_candidates_message"),
        "block_reason_counts": sorted(counts.items(), key=lambda x: -x[1])[:15],
        "blocked_candidates": ranked.get("blocked_candidates") or [],
    }
