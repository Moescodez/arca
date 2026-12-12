"""DATAFILL1 — fundamentals normalization and multi-source refresh."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.data.datafill.report_utils import write_report

ROOT = Path(__file__).resolve().parents[3]
FUND_CACHE = ROOT / "data" / "cache" / "fundamentals"

NORMALIZED_FIELDS = (
    "revenue",
    "revenue_growth",
    "eps",
    "eps_growth",
    "net_income",
    "gross_margin",
    "operating_margin",
    "net_margin",
    "free_cash_flow",
    "cash",
    "debt",
    "debt_to_equity",
    "trailing_pe",
    "forward_pe",
    "price_to_sales",
    "market_cap",
    "sector",
    "industry",
    "company_description",
)


def _normalize_merged(merged: Dict[str, Any]) -> Dict[str, Any]:
    """Map company_evaluation merged payload to normalized field names."""
    return {
        "revenue": merged.get("revenue") or merged.get("total_revenue"),
        "revenue_growth": merged.get("revenue_growth"),
        "eps": merged.get("eps") or merged.get("trailing_eps"),
        "eps_growth": merged.get("eps_growth", merged.get("earnings_growth")),
        "net_income": merged.get("net_income"),
        "gross_margin": merged.get("gross_margin"),
        "operating_margin": merged.get("operating_margin"),
        "net_margin": merged.get("profit_margin"),
        "free_cash_flow": merged.get("free_cashflow") or merged.get("free_cash_flow"),
        "cash": merged.get("total_cash") or merged.get("cash"),
        "debt": merged.get("total_debt") or merged.get("debt"),
        "debt_to_equity": merged.get("debt_to_equity"),
        "trailing_pe": merged.get("trailing_pe"),
        "forward_pe": merged.get("forward_pe"),
        "price_to_sales": merged.get("price_to_sales"),
        "market_cap": merged.get("market_cap"),
        "sector": merged.get("sector"),
        "industry": merged.get("industry"),
        "company_description": (merged.get("description") or merged.get("short_name") or "")[:500] or None,
    }


def _normalize_alpha(av: Dict[str, Any]) -> Dict[str, Any]:
    if not av.get("available"):
        return {}
    return {
        "revenue": av.get("revenue"),
        "revenue_growth": av.get("revenue_growth"),
        "eps": av.get("eps"),
        "net_income": av.get("net_income"),
        "gross_margin": av.get("gross_margin"),
        "operating_margin": av.get("operating_margin"),
        "net_margin": av.get("profit_margin"),
        "trailing_pe": av.get("pe_ratio"),
        "forward_pe": av.get("forward_pe"),
        "price_to_sales": av.get("price_to_sales"),
        "market_cap": av.get("market_cap"),
        "sector": av.get("sector"),
        "industry": av.get("industry"),
        "company_description": (av.get("description") or "")[:500] or None,
    }


def _compare_sources(sources: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    conflicts = []
    single_source = []
    for field in NORMALIZED_FIELDS:
        vals = {}
        for src, data in sources.items():
            v = data.get(field)
            if v is not None:
                vals[src] = v
        if len(vals) == 1:
            single_source.append(field)
        elif len(vals) >= 2:
            nums = [float(v) for v in vals.values() if isinstance(v, (int, float))]
            if len(nums) >= 2:
                base = nums[0]
                if base and any(abs(n - base) / abs(base) > 0.05 for n in nums[1:]):
                    conflicts.append(field)
    return {
        "conflicting_fields": conflicts,
        "single_source_fields": single_source,
        "source_count": len(sources),
        "manual_review_required": bool(conflicts),
        "single_source_warning": bool(single_source),
    }


def refresh_fundamentals_for_ticker(ticker: str, *, safe: bool = True) -> Dict[str, Any]:
    FUND_CACHE.mkdir(parents=True, exist_ok=True)
    sym = ticker.upper().strip()
    sources: Dict[str, Dict[str, Any]] = {}
    failed: List[str] = []

    try:
        from src.strategy.company_evaluation import fetch_yahoo_fundamentals, fetch_alpha_vantage_fundamentals

        yahoo_raw = fetch_yahoo_fundamentals(sym)
        if yahoo_raw.get("available"):
            sources["yahoo_finance"] = _normalize_merged(yahoo_raw)
        else:
            failed.append("yahoo_finance")
        if safe:
            alpha_raw = fetch_alpha_vantage_fundamentals(sym)
            alpha_norm = _normalize_alpha(alpha_raw)
            if alpha_norm:
                sources["alpha_vantage"] = alpha_norm
            elif not alpha_raw.get("available"):
                failed.append("alpha_vantage")
    except Exception as exc:
        failed.append(f"error:{str(exc)[:80]}")

    merged = {f: None for f in NORMALIZED_FIELDS}
    for src_data in sources.values():
        for k, v in src_data.items():
            if merged.get(k) is None and v is not None:
                merged[k] = v

    agreement = _compare_sources(sources)
    payload = {
        "ticker": sym,
        "normalized": merged,
        "sources": sources,
        "failed_sources": failed,
        "agreement": agreement,
        "fetched_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "fields_present": sum(1 for v in merged.values() if v is not None),
        "fields_total": len(NORMALIZED_FIELDS),
    }
    path = FUND_CACHE / f"{sym}_fundamentals_normalized.json"
    payload["status"] = "OK" if payload["fields_present"] else "UNAVAILABLE"
    if payload["fields_present"]:
        path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    else:
        payload["cache_preserved"] = path.exists()
        attempt = path.with_name(f"{sym}_fundamentals_attempt.json")
        attempt.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    payload["cache_path"] = str(path)
    return payload


def refresh_fundamentals(tickers: List[str], *, safe: bool = True) -> Dict[str, Any]:
    rows = []
    for t in tickers:
        try:
            rows.append(refresh_fundamentals_for_ticker(t, safe=safe))
        except Exception as exc:
            rows.append({"ticker": t.upper(), "status": "ERROR", "error": str(exc)[:120]})
    return {
        "title": "Fundamentals Refresh (DATAFILL1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": rows,
        "summary": f"{sum(r.get('fields_present', 0) for r in rows)} fields filled across {len(rows)} tickers",
    }


def load_fundamentals_cache(ticker: str) -> Optional[Dict[str, Any]]:
    path = FUND_CACHE / f"{ticker.upper()}_fundamentals_normalized.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def write_fundamentals_report(payload: Dict[str, Any]) -> Dict[str, str]:
    md = [f"# {payload.get('title')}", "", f"**Generated:** {payload.get('generated_at')}", ""]
    for r in payload.get("tickers") or []:
        md.append(
            f"- **{r.get('ticker')}** | fields={r.get('fields_present', 0)}/{r.get('fields_total', 0)} | "
            f"conflicts={len((r.get('agreement') or {}).get('conflicting_fields') or [])}"
        )
    return write_report("fundamentals_refresh", payload, md_lines=md)
