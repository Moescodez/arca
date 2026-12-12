"""ThesisIQ options opportunity ranker — ROI proxy vs DTE buckets and watchlist (research-only)."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from configs.options_research import LEAPS_LABEL, load_dte_buckets, load_dte_policy
from src.data.options_provider import load_options_config
from src.opportunity.options_scoring import compute_options_opportunity_score
from src.research.options_dte_policy import FORBIDDEN_OUTPUT, _evaluate_short_term, _label_long_term
from src.research.options_liquidity import score_contract_liquidity
from src.research.options_risk_research import compute_option_risk_research
from src.research.options_strategy_match import evaluate_options_strategy_match
from src.research.strategy_match_engine import evaluate_strategy_match

BUCKET_ORDER = ("daily", "weekly", "short", "swing", "long")


def rank_options_opportunities(
    ticker: str,
    record: Dict[str, Any],
    *,
    watchlist_tickers: Optional[List[str]] = None,
    contracts: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Rank options opportunities across DTE buckets by estimated research score.

    Primary sort: opportunity score (ROI proxy) — timeframe is secondary.
    Returns research labels only — never trade instructions.
    """
    sym = str(ticker or record.get("ticker") or "").upper().strip()
    rec = {**record, "ticker": sym}
    policy = load_dte_policy()
    buckets = policy["buckets"]
    cfg = load_options_config()
    underlying = evaluate_strategy_match(rec)
    u_score = float(underlying.get("strategy_match_score") or 0)
    underlying_options_score = compute_options_opportunity_score(rec)
    historical_edge = _historical_edge(rec)

    raw = list(contracts or [])
    bucket_candidates = _evaluate_all_buckets(rec, raw, buckets, policy, cfg, u_score)

    ranked: List[Dict[str, Any]] = []
    for key in BUCKET_ORDER:
        spec = buckets.get(key) or {}
        candidates = bucket_candidates.get(key) or []
        if not candidates:
            continue
        best = candidates[0]
        opp_score = _opportunity_score(best, rec, key, u_score, underlying_options_score, historical_edge)
        ranked.append(
            {
                "dte_bucket": key,
                "dte_range": f"{spec.get('min')}-{spec.get('max')}",
                "research_dte_label": best.get("research_dte_label"),
                "contract": _slim_contract(best),
                "estimated_opportunity_score": opp_score,
                "liquidity_label": best.get("liquidity_label"),
                "liquidity_score": best.get("liquidity_score"),
                "relative_rank": 0,
                "score_components": _score_breakdown(best, rec, key, u_score, underlying_options_score, historical_edge),
                "score_version": SCORE_VERSION,
                "score_assumptions": _score_assumptions(best),
            }
        )

    ranked.sort(key=lambda x: -float(x.get("estimated_opportunity_score") or 0))
    for i, row in enumerate(ranked, start=1):
        row["relative_rank"] = i

    best = ranked[0] if ranked else None
    alternatives = ranked[1:6] if len(ranked) > 1 else []
    why_not = _why_not_other_timeframes(best, ranked)

    vs_watchlist = _compare_watchlist(
        sym,
        best.get("estimated_opportunity_score") if best else 0.0,
        watchlist_tickers,
        rec,
    )

    payload = {
        "ticker": sym,
        "best_opportunity": best,
        "alternatives": alternatives,
        "ranked_buckets": ranked,
        "why_not_other_timeframes": why_not,
        "vs_watchlist": vs_watchlist,
        "underlying_options_score": underlying_options_score,
        "underlying_match_score": u_score,
        "bucket_summary": {k: len(v) for k, v in bucket_candidates.items()},
        "research_only": True,
        "disclaimer": "Estimated research score — relative opportunity rank only. Manual review required.",
    }
    _assert_research_language(payload)
    return payload


def run_options_opportunity_rank(
    ticker: str,
    *,
    record: Optional[Dict[str, Any]] = None,
    watchlist_tickers: Optional[List[str]] = None,
    fixture: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """CLI helper: fetch chain and rank opportunities."""
    from src.app.ticker_terminal import load_ticker_record
    from src.data.options_provider import fetch_options_chain

    sym = ticker.upper().strip()
    rec = record or load_ticker_record(sym) or {"ticker": sym}
    policy = load_dte_policy()
    chain = fetch_options_chain(
        sym,
        min_dte=policy["fetch_dte_min"],
        max_dte=policy["fetch_dte_max"],
        fixture=fixture,
    )
    contracts = chain.get("contracts") or []
    if not contracts:
        return {
            "ticker": sym,
            "status": "missing",
            "provider_status": chain.get("provider_status"),
            "message": chain.get("message") or "Options chain data is not loaded for this ticker.",
            "best_opportunity": None,
            "alternatives": [],
            "ranked_buckets": [],
            "why_not_other_timeframes": [],
            "vs_watchlist": {"status": "no_data"},
            "load_command": (
                f"python main.py options-chain --ticker {sym} "
                f"--min-dte {policy['fetch_dte_min']} --max-dte {policy['fetch_dte_max']}"
            ),
            "research_only": True,
        }

    rank = rank_options_opportunities(sym, rec, watchlist_tickers=watchlist_tickers, contracts=contracts)
    return {
        "status": "ok",
        "provider_status": chain.get("provider_status"),
        "underlying_price": chain.get("underlying_price"),
        "contracts_evaluated": len(contracts),
        **rank,
    }


def run_options_opportunity_universe(
    universe_key: str,
    *,
    safe: bool = True,
) -> Dict[str, Any]:
    """Batch rank opportunities across a watchlist universe."""
    import time

    from src.app.ticker_terminal import load_ticker_record
    from src.research.ticker_data import load_universes_config, resolve_universe_tickers

    tickers = resolve_universe_tickers(universe_key)
    cfg = load_universes_config()
    batch_cfg = cfg.get("batching") or {}
    max_safe = int(batch_cfg.get("max_tickers_per_safe_scan") or 25)
    if safe:
        tickers = tickers[:max_safe]
    batch_size = int(batch_cfg.get("default_batch_size") or 5)
    delay = float(batch_cfg.get("delay_seconds_between_batches") or 1.5)

    results: List[Dict[str, Any]] = []
    for i, sym in enumerate(tickers):
        try:
            rec = load_ticker_record(sym) or {"ticker": sym}
            peers = [t for t in tickers if t != sym]
            rank = run_options_opportunity_rank(sym, record=rec, watchlist_tickers=peers)
            best = rank.get("best_opportunity") or {}
            results.append(
                {
                    "ticker": sym,
                    "status": rank.get("status"),
                    "best_bucket": best.get("dte_bucket"),
                    "estimated_opportunity_score": best.get("estimated_opportunity_score"),
                    "vs_watchlist": rank.get("vs_watchlist"),
                    "relative_rank_on_ticker": best.get("relative_rank"),
                }
            )
        except Exception as exc:
            results.append({"ticker": sym, "status": "error", "error": str(exc)[:120]})
        if safe and (i + 1) % batch_size == 0 and i + 1 < len(tickers):
            time.sleep(delay)

    ranked_universe = sorted(
        [r for r in results if r.get("estimated_opportunity_score")],
        key=lambda x: -float(x.get("estimated_opportunity_score") or 0),
    )
    return {
        "universe": universe_key,
        "safe_mode": safe,
        "tickers_scanned": len(results),
        "results": results,
        "top_opportunities": ranked_universe[:10],
        "research_only": True,
    }


def format_opportunity_rank_console(result: Dict[str, Any]) -> str:
    """Human-readable CLI summary."""
    sym = result.get("ticker") or "?"
    lines = [f"Options opportunity rank — {sym} (research-only)"]
    if result.get("status") == "missing":
        lines.append(f"  Status: missing — {result.get('message')}")
        lines.append(f"  Run: {result.get('load_command')}")
        return "\n".join(lines)

    best = result.get("best_opportunity") or {}
    if best:
        c = best.get("contract") or {}
        lines.append(
            f"  Best on ticker: {best.get('dte_bucket')} ({best.get('dte_range')} DTE) · "
            f"score {best.get('estimated_opportunity_score')} · "
            f"{c.get('option_type')} {c.get('strike')} {c.get('days_to_expiration')}DTE"
        )
    else:
        lines.append("  No qualifying opportunities across DTE buckets.")

    for alt in (result.get("alternatives") or [])[:3]:
        c = alt.get("contract") or {}
        lines.append(
            f"  Alt #{alt.get('relative_rank')}: {alt.get('dte_bucket')} "
            f"score {alt.get('estimated_opportunity_score')} · "
            f"{c.get('option_type')} {c.get('strike')} {c.get('days_to_expiration')}DTE"
        )

    for note in (result.get("why_not_other_timeframes") or [])[:3]:
        lines.append(f"  · {note}")

    vw = result.get("vs_watchlist") or {}
    if vw.get("better_elsewhere"):
        be = vw["better_elsewhere"]
        lines.append(
            f"  Better opportunity elsewhere (research label): {be.get('ticker')} "
            f"{be.get('dte_bucket')} (score {be.get('estimated_opportunity_score')})"
        )
    elif vw.get("best_on_watchlist"):
        lines.append(f"  Best relative score on watchlist for {sym}")

    lines.append("  Manual review required — not financial advice.")
    return "\n".join(lines)


def _evaluate_all_buckets(
    record: Dict[str, Any],
    contracts: List[Dict[str, Any]],
    buckets: Dict[str, Dict[str, Any]],
    policy: Dict[str, Any],
    cfg: Dict[str, Any],
    u_score: float,
) -> Dict[str, List[Dict[str, Any]]]:
    """Return best candidates per DTE bucket."""
    out: Dict[str, List[Dict[str, Any]]] = {k: [] for k in buckets}
    gates = policy["short_gates"]
    leaps_min = policy["leaps_dte_min"]

    for key in BUCKET_ORDER:
        spec = buckets[key]
        lo, hi = spec["min"], spec["max"]
        pool = [c for c in contracts if lo <= (c.get("days_to_expiration") or 0) <= hi]
        if not pool:
            continue

        if spec.get("requires_gates"):
            if u_score < float(gates.get("min_underlying_match_score") or 45):
                continue
            if any((c.get("days_to_expiration") or 0) < int(gates.get("min_short_dte") or 7) for c in pool):
                if gates.get("forbid_0dte"):
                    pool = [c for c in pool if (c.get("days_to_expiration") or 0) >= int(gates.get("min_short_dte") or 7)]
            candidates, _ = _evaluate_short_term(record, pool, gates, cfg, u_score)
            for c in candidates:
                c["research_dte_label"] = spec["label"]
                c["research_track"] = key
                c["dte_bucket"] = key
            out[key] = candidates[:3]
        elif key == "long":
            long_match = evaluate_options_strategy_match(record, pool, min_dte=lo, max_dte=hi)
            labeled = _label_long_term(long_match.get("best_contracts_by_research_quality") or [], leaps_min)
            for c in labeled:
                c["research_track"] = key
                c["dte_bucket"] = key
            out[key] = labeled[:3]
        else:
            # swing bucket — liquidity scored, no short-DTE gates
            scored = []
            for raw in pool:
                c = score_contract_liquidity(raw, cfg=cfg, skip_dte_penalty=True)
                if c.get("liquidity_label") in ("AVOID_RESEARCH", "INSUFFICIENT_DATA"):
                    continue
                risk = compute_option_risk_research(c, record=record)
                scored.append(
                    {
                        **c,
                        "research_dte_label": spec["label"],
                        "research_track": key,
                        "dte_bucket": key,
                        "risk_research": risk,
                    }
                )
            scored.sort(key=lambda x: -float(x.get("liquidity_score") or 0))
            out[key] = scored[:3]

    return out


def _opportunity_score(
    contract: Dict[str, Any],
    record: Dict[str, Any],
    bucket: str,
    u_score: float,
    underlying_options_score: float,
    historical_edge: float,
) -> float:
    components = _score_breakdown(contract, record, bucket, u_score, underlying_options_score, historical_edge)
    # v2 (2026-11-13): v1 summed every value including "total", doubling the score and clipping all raw scores >= 50 to 100.
    return round(max(0.0, min(100.0, components["total"])), 1)


SCORE_VERSION = "options_opportunity_score_v2"


def _score_assumptions(contract: Dict[str, Any]) -> List[str]:
    """Disclose placeholders the score used; they are never reported as market Greeks or quotes."""
    out = []
    try:
        float(contract.get("delta"))
    except (TypeError, ValueError):
        out.append("delta missing from source: 0.45 placeholder used only inside the delta_leverage score component")
    if contract.get("spread_pct") in (None, ""):
        out.append("spread missing: 15% placeholder used in spread_penalty")
    if contract.get("freshness_status") in ("stale", "closing_snapshot"):
        out.append(f"quote is {contract.get('freshness_status')}: re-quote in session before any entry")
    return out


def _score_breakdown(
    contract: Dict[str, Any],
    record: Dict[str, Any],
    bucket: str,
    u_score: float,
    underlying_options_score: float,
    historical_edge: float,
) -> Dict[str, float]:
    liq = float(contract.get("liquidity_score") or 0)
    spread = float(contract.get("spread_pct") or 15)
    try:
        delta = abs(float(contract.get("delta")))
    except (TypeError, ValueError):  # providers mark absent Greeks "missing"; disclosed by _score_assumptions
        delta = 0.45

    spread_penalty = min(spread * 1.8, 28.0)
    delta_leverage = delta * 22.0
    confluence = u_score * 0.28 + underlying_options_score * 0.12
    liquidity_component = liq * 0.22
    historical_component = historical_edge * 0.12
    match_bonus = float(contract.get("options_strategy_match_score") or contract.get("short_dte_match_score") or 0) * 0.08

    iv_bonus = 0.0
    iv = contract.get("implied_volatility")
    if iv not in (None, "missing"):
        try:
            iv_f = float(iv)
            if iv_f < 0.55:
                iv_bonus = 4.0
            elif iv_f > 0.85:
                iv_bonus = -4.0
        except (TypeError, ValueError):
            pass

    bucket_adj = _bucket_adjustment(bucket, record)
    total = (
        confluence
        + liquidity_component
        + historical_component
        + delta_leverage
        - spread_penalty
        + iv_bonus
        + match_bonus
        + bucket_adj
    )
    return {
        "confluence": round(confluence, 2),
        "liquidity": round(liquidity_component, 2),
        "historical_edge": round(historical_component, 2),
        "delta_leverage": round(delta_leverage, 2),
        "spread_penalty": round(-spread_penalty, 2),
        "iv_context": round(iv_bonus, 2),
        "match_bonus": round(match_bonus, 2),
        "bucket_adjustment": round(bucket_adj, 2),
        "total": round(max(0.0, min(100.0, total)), 2),
    }


def _bucket_adjustment(bucket: str, record: Dict[str, Any]) -> float:
    """Small nudge — thesis window alignment, not a hard filter."""
    from src.opportunity.options_scoring import expected_holding_window

    holding = expected_holding_window(record)
    alignment = {
        "daily": {"intraday": 3.0, "weekly": 1.0},
        "weekly": {"weekly": 4.0, "intraday": 2.0, "swing": 1.0},
        "short": {"weekly": 2.0, "swing": 2.0},
        "swing": {"swing": 4.0, "longer": 2.0},
        "long": {"longer": 5.0, "swing": 2.0},
    }
    return float((alignment.get(bucket) or {}).get(holding, 0.0))


def _historical_edge(record: Dict[str, Any]) -> float:
    bt = (record.get("analyst_reports") or {}).get("backtest") or {}
    wr = bt.get("historical_win_rate")
    if wr is None:
        return 40.0
    try:
        return float(wr) * 100.0
    except (TypeError, ValueError):
        return 40.0


def _why_not_other_timeframes(
    best: Optional[Dict[str, Any]],
    ranked: List[Dict[str, Any]],
) -> List[str]:
    if not best or len(ranked) < 2:
        return []
    notes: List[str] = []
    best_score = float(best.get("estimated_opportunity_score") or 0)
    best_bucket = best.get("dte_bucket")
    for row in ranked:
        if row.get("dte_bucket") == best_bucket:
            continue
        other_score = float(row.get("estimated_opportunity_score") or 0)
        delta = round(best_score - other_score, 1)
        if delta <= 0:
            continue
        reason = f"{row.get('dte_bucket')} ({row.get('dte_range')} DTE) scored {other_score} vs {best_bucket} {best_score}"
        comps = row.get("score_components") or {}
        if comps.get("spread_penalty", 0) < -12:
            reason += " — wider spread friction"
        if comps.get("liquidity", 0) < 10:
            reason += " — thinner liquidity"
        notes.append(reason + " (estimated research score)")
    return notes[:5]


def _compare_watchlist(
    ticker: str,
    best_score: float,
    watchlist_tickers: Optional[List[str]],
    record: Dict[str, Any],
) -> Dict[str, Any]:
    if not watchlist_tickers:
        return {"status": "no_watchlist", "note": "No watchlist peers provided for comparison."}

    from src.app.ticker_terminal import load_ticker_record
    from src.research.ticker_data import load_artifact

    peer_scores: List[Dict[str, Any]] = []
    for sym in watchlist_tickers:
        if sym.upper() == ticker.upper():
            continue
        cached = load_artifact(sym.upper(), "options_opportunity_rank.json")
        if cached and cached.get("best_opportunity"):
            peer_scores.append(
                {
                    "ticker": sym.upper(),
                    "estimated_opportunity_score": (cached["best_opportunity"] or {}).get("estimated_opportunity_score"),
                    "dte_bucket": (cached["best_opportunity"] or {}).get("dte_bucket"),
                }
            )
            continue
        peer_rec = load_ticker_record(sym) or {"ticker": sym}
        peer_u_score = float((evaluate_strategy_match(peer_rec) or {}).get("strategy_match_score") or 0)
        peer_opt = compute_options_opportunity_score(peer_rec)
        proxy = round(peer_u_score * 0.5 + peer_opt * 0.5, 1)
        peer_scores.append({"ticker": sym.upper(), "estimated_opportunity_score": proxy, "dte_bucket": "underlying_proxy"})

    if not peer_scores:
        return {"status": "no_peer_data"}

    top_peer = max(peer_scores, key=lambda x: float(x.get("estimated_opportunity_score") or 0))
    top_score = float(top_peer.get("estimated_opportunity_score") or 0)

    result: Dict[str, Any] = {
        "status": "compared",
        "peer_count": len(peer_scores),
        "this_ticker_score": best_score,
        "watchlist_top": top_peer,
    }
    if top_score > best_score + 2:
        result["better_elsewhere"] = top_peer
        result["label"] = (
            f"Better opportunity elsewhere (research label): "
            f"{top_peer.get('ticker')} {top_peer.get('dte_bucket')} "
            f"(estimated score {top_score} vs {ticker} {best_score})"
        )
    else:
        result["best_on_watchlist"] = True
        result["label"] = f"Best relative estimated score on watchlist among compared tickers"
    return result


def _slim_contract(c: Dict[str, Any]) -> Dict[str, Any]:
    return {
        k: c.get(k)
        for k in (
            "contract_symbol",
            "option_type",
            "strike",
            "expiration",
            "days_to_expiration",
            "bid",
            "ask",
            "mid",
            "liquidity_label",
            "liquidity_score",
            "spread_pct",
            "delta",
            "implied_volatility",
            "open_interest",
            "volume",
        )
    }


def _assert_research_language(payload: Dict[str, Any]) -> None:
    text = json.dumps(payload).lower()
    for phrase in FORBIDDEN_OUTPUT:
        if phrase in text:
            raise ValueError(f"Forbidden research language detected: {phrase}")
