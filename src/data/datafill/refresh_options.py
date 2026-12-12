"""DATAFILL1 — options chain refresh or manual checklist fallback."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.data.datafill.report_utils import write_report

ROOT = Path(__file__).resolve().parents[3]
OPTIONS_CACHE = ROOT / "data" / "cache" / "options"
MANUAL_OPTIONS = ROOT / "data" / "manual" / "options"
BACKTEST_CACHE = ROOT / "data" / "cache" / "backtests"


def _options_api_configured() -> bool:
    return bool(os.getenv("POLYGON_API_KEY", "").strip() or os.getenv("MASSIVE_API_KEY", "").strip())


def _liquidity_label(spread_pct: Optional[float], oi: Optional[int], vol: Optional[int]) -> str:
    if spread_pct is not None and spread_pct > 15:
        return "Wide Spread — Manual Review Required"
    if oi is not None and oi < 100:
        return "Low Open Interest — Manual Review Required"
    if vol is not None and vol < 10:
        return "Low Volume — Manual Review Required"
    return "Needs Chain Check"


def _write_manual_checklist(ticker: str) -> str:
    MANUAL_OPTIONS.mkdir(parents=True, exist_ok=True)
    sym = ticker.upper()
    path = MANUAL_OPTIONS / f"{sym}_manual_chain_checklist.md"
    content = f"""# {sym} — Manual Options Chain Checklist

Research only — not financial advice. No automatic execution.

## Manual Contract Review Required

Options API not configured or chain unavailable. Review broker chain manually:

- [ ] Acceptable bid/ask spread (< 10–15% of mid)
- [ ] Open interest supports liquidity
- [ ] Volume confirms activity
- [ ] IV not extreme vs historical range
- [ ] DTE aligns with swing thesis (2–6 weeks typical research window)
- [ ] Earnings/event risk reviewed
- [ ] Invalidation level defined before sizing

**Candidate Options Structure:** Manual chain review required — no specific strike/expiration without live chain data.
"""
    path.write_text(content, encoding="utf-8")
    return str(path)


def refresh_options_for_ticker(ticker: str, *, safe: bool = True) -> Dict[str, Any]:
    OPTIONS_CACHE.mkdir(parents=True, exist_ok=True)
    sym = ticker.upper().strip()
    payload: Dict[str, Any] = {
        "ticker": sym,
        "options_data_status": "MANUAL_REVIEW_REQUIRED",
        "manual_contract_review_required": True,
        "fetched_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }

    try:
        from src.data.multi_source_fetcher import fetch_options_multi_source

        opts = fetch_options_multi_source(sym, refresh=safe)
        expirations = list(opts.get("expirations") or [])
        chain_available = bool(opts.get("chain_available"))
        payload["chain_available"] = chain_available
        payload["expirations"] = expirations[:8]
        payload["expiration_count"] = len(expirations)
        payload["nearest_expiration"] = expirations[0] if expirations else None
        payload["manual_contract_review_required"] = True
        if chain_available:
            payload["options_data_status"] = "PARTIAL_CHAIN"
            payload["liquidity_label"] = "Needs Chain Check"
            payload["preferred_dte_window"] = "21-45 days (research swing window)"
            path = OPTIONS_CACHE / f"{sym}_options_chain_normalized.json"
            path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
            payload["cache_path"] = str(path)
        else:
            payload["manual_checklist_path"] = _write_manual_checklist(sym)
    except Exception as exc:
        payload["error"] = str(exc)[:120]
        payload["manual_checklist_path"] = _write_manual_checklist(sym)

    if payload.get("options_data_status") == "MANUAL_REVIEW_REQUIRED":
        payload["manual_checklist_path"] = payload.get("manual_checklist_path") or _write_manual_checklist(sym)
    return payload


def refresh_options_data(tickers: List[str], *, safe: bool = True) -> Dict[str, Any]:
    rows = []
    for t in tickers:
        try:
            rows.append(refresh_options_for_ticker(t, safe=safe))
        except Exception as exc:
            rows.append({"ticker": t.upper(), "options_data_status": "ERROR", "error": str(exc)[:120]})
    return {
        "title": "Options Data Refresh (DATAFILL1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "api_configured": _options_api_configured(),
        "tickers": rows,
        "summary": f"{sum(1 for r in rows if r.get('chain_available'))} chains partial; "
        f"{sum(1 for r in rows if r.get('options_data_status') == 'MANUAL_REVIEW_REQUIRED')} manual-only",
    }


def write_options_report(payload: Dict[str, Any]) -> Dict[str, str]:
    md = [f"# {payload.get('title')}", "", f"**Generated:** {payload.get('generated_at')}", ""]
    for r in payload.get("tickers") or []:
        md.append(f"- **{r.get('ticker')}** | status={r.get('options_data_status')} | chain={r.get('chain_available', False)}")
    return write_report("options_data_refresh", payload, md_lines=md)
