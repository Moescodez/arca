"""FIX-READINESS1 — Diagnose price_data_status BAD_DATA root causes."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def _resolve_tickers(tickers: Optional[List[str]], *, latest: bool) -> List[str]:
    if tickers:
        return [t.upper().strip() for t in tickers if t.strip()]
    if latest:
        from src.app.research_dashboard import load_latest_research_records

        records, _, _ = load_latest_research_records()
        return [str(r.get("ticker") or "").upper() for r in records if r.get("ticker")][:20]
    return []


def diagnose_ticker_price_data(ticker: str) -> Dict[str, Any]:
    from src.data_fetchers.ohlcv_cache import fetch_with_cache, read_cache, is_stale
    from src.processors.indicators import IndicatorEngine
    from src.processors.price_sanity import validate_ticker_price

    sym = ticker.upper().strip()
    df, fetch_info = fetch_with_cache(sym, "6mo", "1d", prefer_cache=True)
    _, meta = read_cache(sym, "6mo", "1d")
    engine = IndicatorEngine()
    indicators = engine.calculate(df, sym) if df is not None and not df.empty else engine._default_snapshot(sym, "1D")

    quote_price = None
    try:
        from src.data.multi_source_fetcher import fetch_price_multi_source

        pq = fetch_price_multi_source(sym, refresh=False)
        corr = pq.get("corroborated") or {}
        quote_price = corr.get("value")
    except Exception:
        pass

    gate = validate_ticker_price(
        df if df is not None else __import__("pandas").DataFrame(),
        indicators,
        ticker=sym,
        quote_price=quote_price,
    )

    latest_close = gate.latest_close
    current = gate.current_price
    mismatch_pct = gate.close_price_delta_pct
    stale = is_stale(meta) if meta else True

    bad_reasons = [w for w in gate.warnings if gate.status == "BAD_DATA" or "BAD" in w.upper()]
    if gate.status == "BAD_DATA" and not bad_reasons:
        bad_reasons = list(gate.warnings) or ["status BAD_DATA"]

    refresh_cmd = f"python main.py datafill-run --tickers {sym} --safe --fast"
    return {
        "ticker": sym,
        "data_status": gate.status,
        "current_price": current,
        "latest_close": latest_close,
        "price_source": gate.price_source,
        "ohlcv_source": fetch_info.get("source"),
        "ohlcv_cache_path": str(ROOT / "data" / "cache" / "ohlcv" / f"{sym}_6mo_1d.csv"),
        "cache_hit": fetch_info.get("cache_hit"),
        "cache_stale": stale or fetch_info.get("cache_stale"),
        "latest_bar_date": gate.latest_bar_date,
        "close_price_mismatch_pct": mismatch_pct,
        "bad_data_reasons": bad_reasons,
        "warnings": gate.warnings,
        "is_false_bad_data_candidate": gate.status == "BAD_DATA"
        and mismatch_pct is not None
        and mismatch_pct > 5
        and any("match latest close" in w for w in gate.warnings),
        "refresh_command": refresh_cmd,
        "diagnose_command": f"python main.py diagnose-price-data --tickers {sym} --latest",
    }


def run_diagnose_price_data(
    tickers: Optional[List[str]] = None,
    *,
    latest: bool = False,
) -> Dict[str, Any]:
    syms = _resolve_tickers(tickers, latest=latest)
    results = [diagnose_ticker_price_data(t) for t in syms]
    bad_count = sum(1 for r in results if r.get("data_status") == "BAD_DATA")
    warn_count = sum(1 for r in results if r.get("data_status") == "WARNING")
    payload = {
        "title": "Price Data Diagnosis (FIX-READINESS1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": syms,
        "bad_data_count": bad_count,
        "warning_count": warn_count,
        "ok_count": sum(1 for r in results if r.get("data_status") == "OK"),
        "results": results,
        "summary": f"{bad_count} BAD_DATA · {warn_count} WARNING · {len(results) - bad_count - warn_count} OK",
    }
    paths = write_diagnose_price_report(payload)
    payload["report_paths"] = paths
    return payload


def write_diagnose_price_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"diagnose_price_data_{ts}.json"
    md_path = REPORTS / f"diagnose_price_data_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [
        f"# {payload.get('title')}",
        "",
        f"**{payload.get('summary')}**",
        "",
    ]
    for r in payload.get("results") or []:
        lines.extend(
            [
                f"## {r.get('ticker')}",
                f"- Status: **{r.get('data_status')}**",
                f"- Current: {r.get('current_price')} · Close: {r.get('latest_close')} · Mismatch: {r.get('close_price_mismatch_pct')}%",
                f"- OHLCV: {r.get('ohlcv_source')} · Stale: {r.get('cache_stale')}",
                f"- Reasons: {'; '.join(r.get('bad_data_reasons') or r.get('warnings') or [])}",
                f"- Next: `{r.get('refresh_command')}`",
                "",
            ]
        )
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
