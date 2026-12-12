"""
FULL-CYCLE1 / RISKPLAN1 — Build and persist risk plans from scan records.

Research-only. Never invents target/invalidation — syncs enriched price and field aliases only.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.research_packet import company_dir

ROOT = Path(__file__).resolve().parents[2]


def normalize_scan_record(record: Dict[str, Any]) -> Dict[str, Any]:
    """Flatten nested desk fields used by Top 5, watchlist, and readiness handoff."""
    rec = dict(record)
    reports = rec.get("analyst_reports") or {}
    board = rec.get("research_board_summary") or reports.get("research_board") or {}
    if board.get("research_classification") and not rec.get("research_classification"):
        rec["research_classification"] = board["research_classification"]
    bt = reports.get("backtest") or {}
    if bt.get("backtest_edge_label") and not rec.get("historical_dependability_label"):
        rec["historical_dependability_label"] = bt["backtest_edge_label"]
    tech = reports.get("technical") or {}
    if tech.get("technical_bias") and not rec.get("technical_bias"):
        rec["technical_bias"] = tech["technical_bias"]
    rp = rec.get("risk_plan") or {}
    if rp.get("target_price") is not None and rec.get("target_price") is None:
        rec["target_price"] = rp["target_price"]
    if rp.get("invalidation_price") is not None and rec.get("invalidation_price") is None:
        rec["invalidation_price"] = rp["invalidation_price"]
    if rp.get("estimated_rr") is not None and rec.get("estimated_rr") is None:
        rec["estimated_rr"] = rp["estimated_rr"]
    if rp.get("risk_plan_type") and not rec.get("risk_plan_type"):
        rec["risk_plan_type"] = rp["risk_plan_type"]
    if rp.get("risk_label"):
        rec["risk_label"] = rp["risk_label"]
        reports = dict(rec.get("analyst_reports") or {})
        risk_desk = dict(reports.get("risk") or {})
        risk_desk["risk_label"] = rp["risk_label"]
        reports["risk"] = risk_desk
        rec["analyst_reports"] = reports
    return rec


def _safe_float(val: Any) -> Optional[float]:
    try:
        if val is None:
            return None
        f = float(val)
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def load_risk_plan_file(ticker: str) -> Optional[Dict[str, Any]]:
    path = risk_plan_path(ticker)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data.get("risk_plan") or data
    except Exception:
        return None


def merge_risk_plan_into_record(record: Dict[str, Any]) -> Dict[str, Any]:
    """Load persisted risk_plan.json into scan record if fields missing."""
    rec = normalize_scan_record(record)
    sym = str(rec.get("ticker") or "").upper()
    if not sym:
        return rec
    file_rp = load_risk_plan_file(sym)
    if not file_rp:
        return rec
    existing = dict(rec.get("risk_plan") or {})
    merged = {**file_rp, **{k: v for k, v in existing.items() if v is not None}}
    rec["risk_plan"] = merged
    if merged.get("target_price") is not None:
        rec["target_price"] = merged["target_price"]
    if merged.get("invalidation_price") is not None:
        rec["invalidation_price"] = merged["invalidation_price"]
    if merged.get("estimated_rr") is not None:
        rec["estimated_rr"] = merged["estimated_rr"]
    return rec


def recompute_risk_plan_from_record(record: Dict[str, Any], *, refresh_ohlcv: bool = False) -> Dict[str, Any]:
    """Re-run RISKPLAN1-DEEP engine from OHLCV + structure."""
    from src.data.market_data_service import refresh_record_live_price
    from src.data_fetchers.ohlcv_cache import fetch_with_cache
    from src.processors.indicators import IndicatorEngine
    from src.processors.patterns import PatternEngine
    from src.processors.price_sanity import apply_price_gate_to_record, validate_ticker_price
    from src.research.risk_plan_engine import apply_deep_risk_plan_to_record, build_deep_risk_plan

    rec = refresh_record_live_price(merge_risk_plan_into_record(dict(record)))
    sym = str(rec.get("ticker") or "").upper()
    from src.research.ticker_data import load_artifact

    current_technicals = load_artifact(sym, "technicals.json") or {}
    if current_technicals:
        reports = dict(rec.get("analyst_reports") or {})
        reports["technical"] = {**(reports.get("technical") or {}), **current_technicals}
        rec["analyst_reports"] = reports
    df, fetch_meta = fetch_with_cache(sym, "2y", "1d", prefer_cache=not refresh_ohlcv)
    from src.supervisor.evidence_freshness import daily_chart_freshness

    if df is not None and not df.empty and daily_chart_freshness({"bars": len(df), "end_timestamp": str(df.index[-1])}) != "current":
        df, fetch_meta = fetch_with_cache(sym, "2y", "1d", prefer_cache=False)
    engine = IndicatorEngine()
    patterns: list = []
    live_price = _safe_float(rec.get("current_price"))
    if df is not None and not df.empty and len(df) >= 50:
        indicators = engine.calculate(df, sym)
        if live_price and live_price > 0:
            from dataclasses import replace

            indicators = replace(indicators, price=live_price)
        patterns = PatternEngine().detect(df, sym)
    elif df is not None and not df.empty:
        from dataclasses import replace

        price = live_price or float(df["Close"].iloc[-1])
        indicators = replace(
            engine._default_snapshot(sym, "1D"),
            price=price,
            date=str(df.index[-1])[:10],
        )
    else:
        indicators = engine._default_snapshot(sym, "1D")

    if df is not None and not df.empty:
        gate = validate_ticker_price(
            df,
            indicators,
            ticker=sym,
            quote_price=live_price or rec.get("current_price"),
            quote_source=rec.get("price_basis"),
        )
        apply_price_gate_to_record(rec, gate)

    plan = build_deep_risk_plan(rec, indicators, df=df, patterns=patterns)
    apply_deep_risk_plan_to_record(rec, plan)
    return rec


def refresh_record_risk_plan(record: Dict[str, Any], *, recompute: bool = False) -> Dict[str, Any]:
    """
    Apply enriched price to risk_plan and normalize alias fields.
    Recalculates R/R only when target, invalidation, and price already exist.
    When recompute=True, runs compute_risk_plan from OHLCV (no invented levels).
    """
    if recompute:
        return recompute_risk_plan_from_record(record)
    rec = merge_risk_plan_into_record(record)
    rp = dict(rec.get("risk_plan") or {})
    price = _safe_float(rec.get("current_price") or rec.get("latest_close"))
    if price:
        rp["current_price"] = price

    inv = _safe_float(rp.get("invalidation_price") or rp.get("invalidation_level"))
    tgt = _safe_float(rp.get("target_price"))
    entry = _safe_float(rp.get("current_price") or price)

    if inv is not None:
        rp["invalidation_price"] = inv
        rp["invalidation_level"] = inv
    if tgt is not None and entry and inv is not None and entry != inv:
        reward = abs(tgt - entry)
        risk = abs(entry - inv)
        if risk > 0:
            rr = round(reward / risk, 2)
            rp["risk_reward_ratio"] = rr
            rp["rr_ratio"] = rr
            rp["estimated_rr"] = rr

    if rp.get("risk_reward_ratio") is not None:
        rp.setdefault("rr_ratio", rp["risk_reward_ratio"])
        rp.setdefault("estimated_rr", rp["risk_reward_ratio"])

    rec["risk_plan"] = rp
    if rp.get("target_price") is not None:
        rec["target_price"] = rp["target_price"]
    if rp.get("invalidation_price") is not None:
        rec["invalidation_price"] = rp["invalidation_price"]
    if rp.get("estimated_rr") is not None:
        rec["estimated_rr"] = rp["estimated_rr"]
    return normalize_scan_record(rec)


def risk_plan_path(ticker: str) -> Path:
    return company_dir(ticker) / "risk_plan.json"


def save_risk_plan_file(ticker: str, risk_plan: Dict[str, Any]) -> Path:
    sym = ticker.upper().strip()
    d = company_dir(sym)
    d.mkdir(parents=True, exist_ok=True)
    payload = {
        "ticker": sym,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "research_only": True,
        "risk_plan": risk_plan,
    }
    path = risk_plan_path(sym)
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return path


def build_risk_plans(
    tickers: Optional[List[str]] = None,
    *,
    enrich: bool = True,
    recompute: bool = True,
) -> Dict[str, Any]:
    from src.app.research_dashboard import load_latest_research_records
    from src.data.datafill.enrichment_bridge import enrich_records_full_cycle

    records, source, generated_at = load_latest_research_records()
    sym_set = {t.upper() for t in tickers} if tickers else None
    results: List[Dict[str, Any]] = []
    updated: List[Dict[str, Any]] = []

    if enrich:
        records = enrich_records_full_cycle(list(records), force=True)

    for rec in records:
        sym = str(rec.get("ticker") or "").upper()
        if not sym or (sym_set and sym not in sym_set):
            continue
        refreshed = refresh_record_risk_plan(rec, recompute=recompute)
        rp = refreshed.get("risk_plan") or {}
        missing_reason: List[str] = []
        if rp.get("unavailable_reason"):
            missing_reason.append(str(rp.get("unavailable_reason")))
        if not rp.get("target_price"):
            missing_reason.append("no valid resistance/pattern/ATR target")
        if not (rp.get("invalidation_price") or rp.get("invalidation_level")):
            missing_reason.append("no valid support/pattern failure/ATR invalidation")
        path = save_risk_plan_file(sym, rp)
        status = "ok"
        missing: List[str] = []
        if not rp.get("target_price"):
            missing.append("target_price")
        if not (rp.get("invalidation_price") or rp.get("invalidation_level")):
            missing.append("invalidation_price")
        if rp.get("risk_reward_ratio") is None and rp.get("rr_ratio") is None:
            missing.append("estimated_rr")
        if missing:
            status = "warn"
        results.append(
            {
                "ticker": sym,
                "status": status,
                "missing": missing,
                "missing_reason": missing_reason,
                "risk_plan_type": rp.get("risk_plan_type"),
                "risk_label": rp.get("risk_label"),
                "unavailable_reason": rp.get("unavailable_reason"),
                "risk_plan_path": str(path),
                "target_price": rp.get("target_price"),
                "target_source": rp.get("target_source"),
                "invalidation_price": rp.get("invalidation_price"),
                "invalidation_source": rp.get("invalidation_source"),
                "estimated_rr": rp.get("estimated_rr") or rp.get("risk_reward_ratio"),
                "next_command": f"python main.py diagnose-risk-plan --tickers {sym} --latest"
                if missing
                else None,
            }
        )
        updated.append(refreshed)

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": source,
        "research_generated_at": generated_at,
        "tickers_processed": len(results),
        "results": results,
        "records": updated,
        "status": "ok" if results else "warn",
    }
