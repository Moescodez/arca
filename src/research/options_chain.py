"""TERMINAL-3 — options chain fetch, persist, and research orchestration."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.data.options_provider import fetch_options_chain, load_options_config
from src.research.options_liquidity import score_chain_liquidity
from src.research.options_risk_research import enrich_contracts_with_risk
from src.research.options_strategy_match import evaluate_options_strategy_match
from src.research.ticker_data import load_artifact, save_artifact

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def run_options_chain(
    ticker: str,
    *,
    min_dte: int = 60,
    max_dte: int = 180,
    persist: bool = True,
    fixture: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    chain = fetch_options_chain(sym, min_dte=min_dte, max_dte=max_dte, fixture=fixture)
    payload = {
        **chain,
        "min_dte": min_dte,
        "max_dte": max_dte,
        "fetched_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "research_only": True,
    }
    if persist and chain.get("contracts") is not None:
        save_artifact(sym, "options_chain.json", payload)
    return payload


def run_options_liquidity(ticker: str, *, persist: bool = True) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    chain = load_artifact(sym, "options_chain.json") or run_options_chain(sym, persist=True)
    contracts = chain.get("contracts") or []
    if not contracts:
        return {
            "ticker": sym,
            "status": "missing",
            "message": "Options chain data is not loaded for this ticker.",
            "load_command": f"python main.py options-chain --ticker {sym}",
            "research_only": True,
        }
    result = score_chain_liquidity(contracts)
    payload = {"ticker": sym, **result, "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat()}
    if persist:
        save_artifact(sym, "options_liquidity.json", payload)
    return payload


def run_options_research(
    ticker: str,
    *,
    min_dte: int = 90,
    max_dte: int = 180,
    persist: bool = True,
    record: Optional[Dict[str, Any]] = None,
    fixture: Optional[List[Dict[str, Any]]] = None,
    include_short_dte: bool = False,
) -> Dict[str, Any]:
    """Full options research pipeline for one ticker."""
    from src.app.ticker_terminal import load_ticker_record
    from configs.options_research import load_dte_policy
    from src.research.options_dte_policy import evaluate_options_dte_fit
    from src.research.options_opportunity_ranker import rank_options_opportunities

    sym = ticker.upper().strip()
    rec = record or load_ticker_record(sym) or {"ticker": sym}
    policy = load_dte_policy()
    fetch_min = policy.get("fetch_dte_min") or min(policy["short_dte_min"], min_dte)
    fetch_max = policy.get("fetch_dte_max") or max(policy["long_dte_max"], max_dte)
    if include_short_dte:
        fetch_min = policy.get("fetch_dte_min") or min(policy["short_dte_min"], min_dte)
        fetch_max = policy.get("fetch_dte_max") or max(policy["long_dte_max"], max_dte)
    chain = run_options_chain(sym, min_dte=fetch_min, max_dte=fetch_max, persist=persist, fixture=fixture)
    provider_status = chain.get("provider_status") or "NOT_AVAILABLE"

    if not chain.get("contracts"):
        payload = {
            "ticker": sym,
            "status": "missing",
            "provider_status": provider_status,
            "message": chain.get("message") or "Options chain data is not loaded for this ticker.",
            "preferred_dte_range": f"{min_dte}-{max_dte}",
            "load_command": f"python main.py options-chain --ticker {sym} --min-dte {fetch_min} --max-dte {fetch_max}",
            "refresh_command": f"python main.py options-research --ticker {sym} --min-dte {min_dte} --max-dte {max_dte}",
            "contracts_evaluated": 0,
            "research_only": True,
        }
        if persist:
            save_artifact(sym, "options_research.json", payload)
            save_artifact(sym, "options_strategy_match.json", {"ticker": sym, "strategy_label": "NO_VALID_OPTIONS_RESEARCH", **payload})
        return payload

    dte_fit = evaluate_options_dte_fit(
        sym, rec, contracts=chain["contracts"], include_short=include_short_dte
    )
    long_min = policy["long_dte_min"]
    long_max = policy["long_dte_max"]
    long_pool = [c for c in chain["contracts"] if long_min <= (c.get("days_to_expiration") or 0) <= long_max]

    liquidity = score_chain_liquidity(long_pool or chain["contracts"])
    if persist:
        save_artifact(sym, "options_liquidity.json", {"ticker": sym, **liquidity})

    strategy = evaluate_options_strategy_match(rec, long_pool or chain["contracts"], min_dte=long_min, max_dte=long_max)
    if persist:
        save_artifact(sym, "options_strategy_match.json", strategy)

    enriched = enrich_contracts_with_risk(liquidity.get("scored_contracts") or [], record=rec)
    bt = (rec.get("analyst_reports") or {}).get("backtest") or {}

    payload = {
        "ticker": sym,
        "status": "ok",
        "provider_status": provider_status,
        "preferred_dte_range": f"{long_min}-{long_max}",
        "underlying_price": chain.get("underlying_price"),
        "contract_count": chain.get("contract_count") or len(chain.get("contracts") or []),
        "liquidity_summary": {
            "high": liquidity.get("high_liquidity_count"),
            "acceptable": liquidity.get("acceptable_count"),
            "avoid": liquidity.get("avoid_count"),
        },
        "strategy_match": strategy,
        "best_research_contracts": dte_fit.get("long_term_candidates") or strategy.get("best_contracts_by_research_quality") or [],
        "rejected_contracts": strategy.get("rejected_contracts_with_reasons") or [],
        "dte_policy": dte_fit,
        "long_term_candidates": dte_fit.get("long_term_candidates") or [],
        "short_term_candidates": dte_fit.get("short_term_candidates") or [],
        "short_term_recommended": dte_fit.get("short_term_recommended", False),
        "short_term_badge": dte_fit.get("short_term_badge"),
        "short_term_pass_reasons": dte_fit.get("short_term_pass_reasons") or [],
        "short_dte_rejection_reasons": dte_fit.get("rejection_reasons") or [],
        "backtest_context": {
            "underlying_strategy_win_rate": bt.get("historical_win_rate"),
            "pattern_history": rec.get("support_pattern_evidence"),
            "average_time_to_target": bt.get("average_time_to_target"),
            "historical_options_data_available": False,
            "note": "Historical options pricing unavailable — using underlying strategy backtest only.",
        },
        "refresh_command": f"python main.py options-research --ticker {sym} --min-dte {min_dte} --max-dte {max_dte}",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "research_only": True,
    }
    if include_short_dte:
        payload["refresh_command"] += " --include-short-dte"

    try:
        from src.research.ticker_data import resolve_universe_tickers

        peers = [t for t in resolve_universe_tickers("custom_watchlist") if t != sym][:24]
        opp_rank = rank_options_opportunities(sym, rec, watchlist_tickers=peers, contracts=chain["contracts"])
        payload["opportunity_ranking"] = opp_rank
        if persist:
            save_artifact(sym, "options_opportunity_rank.json", opp_rank)
    except Exception:
        payload["opportunity_ranking"] = {"status": "unavailable"}

    if persist:
        save_artifact(sym, "options_dte_policy.json", dte_fit)
        save_artifact(sym, "options_research.json", payload)
    return payload


def run_options_watchlist(ticker: str, *, min_dte: int = 90, max_dte: int = 180) -> Dict[str, Any]:
    research = run_options_research(ticker, min_dte=min_dte, max_dte=max_dte)
    best = research.get("best_research_contracts") or []
    watch = [c for c in best if c.get("liquidity_label") in ("HIGH_LIQUIDITY", "ACCEPTABLE_LIQUIDITY")][:5]
    return {
        "ticker": ticker.upper(),
        "contract_watchlist": watch,
        "count": len(watch),
        "label": "Contract Watchlist — manual review required",
        "research_only": True,
    }


def run_options_report(tickers: List[str], *, min_dte: int = 90, max_dte: int = 180) -> Dict[str, Any]:
    rows = []
    for sym in tickers:
        r = run_options_research(sym, min_dte=min_dte, max_dte=max_dte, persist=False)
        sm = (r.get("strategy_match") or r) if r.get("status") == "ok" else r
        rows.append(
            {
                "ticker": sym.upper(),
                "status": r.get("status"),
                "strategy_label": sm.get("strategy_label") if isinstance(sm, dict) else "NO_VALID_OPTIONS_RESEARCH",
                "match_score": sm.get("options_strategy_match_score") if isinstance(sm, dict) else 0,
                "blocker": sm.get("blocker_reason"),
            }
        )
    payload = {
        "title": "Options Research Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "min_dte": min_dte,
        "max_dte": max_dte,
        "tickers": rows,
        "research_only": True,
    }
    paths = _write_report(payload, "options_report")
    payload["report_paths"] = paths
    return payload


def build_options_tab_payload(ticker: str, record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    sym = ticker.upper()
    research = load_artifact(sym, "options_research.json")
    strategy = load_artifact(sym, "options_strategy_match.json")
    liquidity = load_artifact(sym, "options_liquidity.json")
    dte_policy = load_artifact(sym, "options_dte_policy.json")
    cfg = load_options_config()
    dte = cfg.get("dte") or {}
    short = cfg.get("short_dte") or {}

    if not research and not strategy:
        return {
            "source_status": "missing",
            "message": "Options chain data is not loaded for this ticker.",
            "preferred_dte_range": f"{dte.get('ideal_min', 90)}-{dte.get('ideal_max', 180)}",
            "short_dte_range": f"{short.get('min', 7)}-{short.get('max', 30)}",
            "load_command": f"python main.py options-chain --ticker {sym}",
            "refresh_command": f"python main.py options-research --ticker {sym} --min-dte 90 --max-dte 180 --include-short-dte",
            "note": "Contracts will not be evaluated until verified data is available.",
            "research_only": True,
        }

    sm = strategy or (research.get("strategy_match") if research else {}) or {}
    dp = dte_policy or (research.get("dte_policy") if research else {}) or {}
    opp = load_artifact(sym, "options_opportunity_rank.json") or (research or {}).get("opportunity_ranking") or {}
    return {
        "source_status": "verified" if research and research.get("status") == "ok" else "partial",
        "provider_status": (research or {}).get("provider_status"),
        "preferred_dte_range": (research or {}).get("preferred_dte_range") or f"90-180",
        "short_dte_range": (dp.get("policy") or {}).get("short_dte_range") or f"{short.get('min', 7)}-{short.get('max', 30)}",
        "best_research_contracts": (research or {}).get("best_research_contracts") or sm.get("best_contracts_by_research_quality") or [],
        "long_term_candidates": (research or {}).get("long_term_candidates") or dp.get("long_term_candidates") or [],
        "short_term_candidates": (research or {}).get("short_term_candidates") or dp.get("short_term_candidates") or [],
        "short_term_recommended": (research or {}).get("short_term_recommended", dp.get("short_term_recommended", False)),
        "short_term_badge": (research or {}).get("short_term_badge") or dp.get("short_term_badge"),
        "short_term_pass_reasons": (research or {}).get("short_term_pass_reasons") or dp.get("short_term_pass_reasons") or [],
        "short_dte_rejection_reasons": (research or {}).get("short_dte_rejection_reasons") or dp.get("rejection_reasons") or [],
        "liquidity_summary": (research or {}).get("liquidity_summary") or {},
        "strategy_label": sm.get("strategy_label"),
        "options_strategy_match_score": sm.get("options_strategy_match_score"),
        "suggested_research_structure": sm.get("suggested_research_structure"),
        "rejected_contracts": (research or {}).get("rejected_contracts") or sm.get("rejected_contracts_with_reasons") or [],
        "explanation": sm.get("explanation"),
        "manual_review_required": sm.get("manual_review_required", True),
        "backtest_context": (research or {}).get("backtest_context"),
        "data_gaps": _data_gaps(sm, liquidity),
        "refresh_command": (research or {}).get("refresh_command") or f"python main.py options-research --ticker {sym} --min-dte 90 --max-dte 180 --include-short-dte",
        "disclaimer": "Options Research Candidate — research-only, not financial advice, no broker execution.",
        "opportunity_ranking": opp,
        "best_opportunity": opp.get("best_opportunity"),
        "ranked_buckets": opp.get("ranked_buckets") or [],
        "vs_watchlist": opp.get("vs_watchlist") or {},
        "why_not_other_timeframes": opp.get("why_not_other_timeframes") or [],
        "research_only": True,
    }


def _data_gaps(strategy: Dict[str, Any], liquidity: Optional[Dict[str, Any]]) -> List[str]:
    gaps = []
    if strategy.get("blocker_reason"):
        gaps.append(strategy["blocker_reason"])
    best = strategy.get("best_contracts_by_research_quality") or []
    if any(c.get("missing_iv") for c in best):
        gaps.append("missing_IV")
    if not liquidity and not best:
        gaps.append("no_options_data")
    return gaps


def _write_report(payload: Dict[str, Any], prefix: str) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"{prefix}_{ts}.json"
    md_path = REPORTS / f"{prefix}_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [f"# {payload.get('title')}", ""]
    for row in payload.get("tickers") or []:
        lines.append(f"- **{row.get('ticker')}**: {row.get('strategy_label')} ({row.get('match_score')})")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
