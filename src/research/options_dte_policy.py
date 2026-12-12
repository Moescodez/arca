"""ThesisIQ dual-track options DTE policy — research-only, no execution."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from configs.options_research import (
    LEAPS_LABEL,
    LONG_TERM_LABEL,
    SHORT_TERM_BLOCKED,
    SHORT_TERM_LABEL,
    SHORT_TERM_WORTH_REVIEW,
    load_dte_buckets,
    load_dte_policy,
)
from src.data.options_provider import load_options_config
from src.research.options_liquidity import score_contract_liquidity
from src.research.options_risk_research import compute_option_risk_research
from src.research.options_strategy_match import evaluate_options_strategy_match
from src.research.strategy_match_engine import evaluate_strategy_match

FORBIDDEN_OUTPUT = (
    "buy calls",
    "buy puts",
    "buy now",
    "sell now",
    "place order",
    "execute trade",
)


def evaluate_options_dte_fit(
    ticker: str,
    record: Dict[str, Any],
    *,
    contracts: Optional[List[Dict[str, Any]]] = None,
    include_short: bool = True,
) -> Dict[str, Any]:
    """
    Dual-track DTE evaluation: long-term (primary) + conditional short-term (<30 DTE).

    Returns research candidates only — never trade instructions.
    """
    sym = str(ticker or record.get("ticker") or "").upper().strip()
    policy = load_dte_policy()
    cfg = load_options_config()
    rec = {**record, "ticker": sym}
    underlying = evaluate_strategy_match(rec)
    u_score = float(underlying.get("strategy_match_score") or 0)

    long_min = policy["long_dte_min"]
    long_max = policy["long_dte_max"]
    leaps_min = policy["leaps_dte_min"]
    short_min = policy["short_dte_min"]
    short_max = policy["short_dte_max"]
    gates = policy["short_gates"]

    raw = list(contracts or [])
    long_pool = [c for c in raw if long_min <= (c.get("days_to_expiration") or 0) <= long_max]
    short_pool = [c for c in raw if short_min <= (c.get("days_to_expiration") or 0) <= short_max]

    long_match = evaluate_options_strategy_match(rec, long_pool, min_dte=long_min, max_dte=long_max)
    long_candidates = _label_long_term(long_match.get("best_contracts_by_research_quality") or [], leaps_min)

    short_candidates: List[Dict[str, Any]] = []
    rejection_reasons: List[str] = []
    short_term_recommended = False
    short_badge = SHORT_TERM_BLOCKED
    short_reasons: List[str] = []

    if not include_short:
        rejection_reasons.append("short_dte_track_disabled")
    elif u_score < float(gates.get("min_underlying_match_score") or 45):
        rejection_reasons.append("underlying_thesis_too_weak_for_short_dte")
    elif any((c.get("days_to_expiration") or 0) < short_min for c in raw):
        rejection_reasons.append("0dte_or_sub_min_dte_blocked")
    elif not short_pool:
        rejection_reasons.append("no_contracts_in_short_dte_window")
    else:
        short_candidates, gate_failures = _evaluate_short_term(rec, short_pool, gates, cfg, u_score)
        if short_candidates:
            short_term_recommended = True
            short_badge = SHORT_TERM_WORTH_REVIEW
            short_reasons = _short_pass_reasons(short_candidates[0], u_score)
        else:
            rejection_reasons.extend(gate_failures or ["no_short_dte_candidates_passed_gates"])

    payload = {
        "ticker": sym,
        "long_term_candidates": long_candidates,
        "short_term_candidates": short_candidates[:5],
        "short_term_recommended": short_term_recommended,
        "short_term_badge": short_badge,
        "short_term_pass_reasons": short_reasons,
        "rejection_reasons": rejection_reasons,
        "long_term_match": {
            "strategy_label": long_match.get("strategy_label"),
            "options_strategy_match_score": long_match.get("options_strategy_match_score"),
            "preferred_dte_range": f"{long_min}-{long_max}",
            "leaps_tier_min_dte": leaps_min,
        },
        "policy": {
            "long_dte_range": f"{long_min}-{long_max}",
            "leaps_dte_min": leaps_min,
            "short_dte_range": f"{short_min}-{short_max}",
            "short_gates": gates,
        },
        "research_only": True,
        "disclaimer": "Research candidate — manual review required. Not financial advice.",
    }
    _assert_research_language(payload)
    return payload


def evaluate_dte_buckets(
    ticker: str,
    record: Dict[str, Any],
    *,
    contracts: Optional[List[Dict[str, Any]]] = None,
    include_gated: bool = True,
) -> Dict[str, Any]:
    """Evaluate all DTE buckets (daily → long) for research candidates."""
    from src.research.options_opportunity_ranker import _evaluate_all_buckets

    sym = str(ticker or record.get("ticker") or "").upper().strip()
    policy = load_dte_policy()
    cfg = load_options_config()
    rec = {**record, "ticker": sym}
    underlying = evaluate_strategy_match(rec)
    u_score = float(underlying.get("strategy_match_score") or 0)
    buckets = load_dte_buckets()

    if not include_gated:
        buckets = {k: v for k, v in buckets.items() if not v.get("requires_gates")}

    bucket_candidates = _evaluate_all_buckets(rec, list(contracts or []), buckets, policy, cfg, u_score)
    bucket_summary: Dict[str, Any] = {}
    for key, spec in buckets.items():
        cands = bucket_candidates.get(key) or []
        bucket_summary[key] = {
            "dte_range": f"{spec['min']}-{spec['max']}",
            "label": spec["label"],
            "candidate_count": len(cands),
            "candidates": cands[:3],
            "requires_gates": spec.get("requires_gates", False),
            "gate_status": SHORT_TERM_WORTH_REVIEW if cands else SHORT_TERM_BLOCKED,
        }

    return {
        "ticker": sym,
        "buckets": bucket_summary,
        "bucket_order": list(buckets.keys()),
        "underlying_match_score": u_score,
        "research_only": True,
    }


def run_options_dte_review(
    ticker: str,
    *,
    record: Optional[Dict[str, Any]] = None,
    include_short: bool = True,
    include_all_buckets: bool = True,
    fixture: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """CLI helper: fetch chain across DTE window and run dual-track + multi-bucket policy."""
    from src.app.ticker_terminal import load_ticker_record
    from src.data.options_provider import fetch_options_chain

    sym = ticker.upper().strip()
    rec = record or load_ticker_record(sym) or {"ticker": sym}
    policy = load_dte_policy()
    fetch_min = policy.get("fetch_dte_min") or min(policy["short_dte_min"], policy["long_dte_min"])
    fetch_max = policy.get("fetch_dte_max") or max(policy["short_dte_max"], policy["long_dte_max"])

    chain = fetch_options_chain(sym, min_dte=fetch_min, max_dte=fetch_max, fixture=fixture)
    contracts = chain.get("contracts") or []
    if not contracts:
        return {
            "ticker": sym,
            "status": "missing",
            "provider_status": chain.get("provider_status"),
            "message": chain.get("message") or "Options chain data is not loaded for this ticker.",
            "long_term_candidates": [],
            "short_term_candidates": [],
            "short_term_recommended": False,
            "rejection_reasons": ["no_options_data"],
            "buckets": {},
            "load_command": f"python main.py options-chain --ticker {sym} --min-dte {fetch_min} --max-dte {fetch_max}",
            "research_only": True,
        }

    dte_fit = evaluate_options_dte_fit(sym, rec, contracts=contracts, include_short=include_short)
    payload = {
        "status": "ok",
        "provider_status": chain.get("provider_status"),
        "underlying_price": chain.get("underlying_price"),
        "contracts_evaluated": len(contracts),
        **dte_fit,
    }
    if include_all_buckets:
        multi = evaluate_dte_buckets(sym, rec, contracts=contracts, include_gated=include_short)
        payload["buckets"] = multi.get("buckets") or {}
        payload["bucket_order"] = multi.get("bucket_order") or []
        # Surface daily/weekly for legacy consumers
        payload["daily_candidates"] = (multi.get("buckets") or {}).get("daily", {}).get("candidates") or []
        payload["weekly_candidates"] = (multi.get("buckets") or {}).get("weekly", {}).get("candidates") or []
        payload["swing_candidates"] = (multi.get("buckets") or {}).get("swing", {}).get("candidates") or []
    return payload


def format_dte_review_console(result: Dict[str, Any]) -> str:
    """Human-readable CLI summary."""
    sym = result.get("ticker") or "?"
    lines = [f"Options DTE review — {sym} (research-only)"]
    if result.get("status") == "missing":
        lines.append(f"  Status: missing — {result.get('message')}")
        lines.append(f"  Run: {result.get('load_command')}")
        return "\n".join(lines)

    lm = result.get("long_term_match") or {}
    lines.append(f"  Long-term ({lm.get('preferred_dte_range')} DTE): {lm.get('strategy_label')} · score {lm.get('options_strategy_match_score')}")
    lines.append(f"  Long-term candidates: {len(result.get('long_term_candidates') or [])}")
    for c in (result.get("long_term_candidates") or [])[:3]:
        lines.append(
            f"    · {c.get('research_dte_label')} {c.get('option_type')} {c.get('strike')} "
            f"{c.get('days_to_expiration')}DTE liq={c.get('liquidity_label')}"
        )

    if result.get("short_term_recommended"):
        lines.append(f"  Short-term (<30 DTE): {SHORT_TERM_WORTH_REVIEW}")
        for r in result.get("short_term_pass_reasons") or []:
            lines.append(f"    + {r}")
        for c in (result.get("short_term_candidates") or [])[:3]:
            lines.append(
                f"    · {c.get('option_type')} {c.get('strike')} {c.get('days_to_expiration')}DTE "
                f"match={c.get('short_dte_match_score')} liq={c.get('liquidity_label')}"
            )
    else:
        lines.append(f"  Short-term (<30 DTE): {SHORT_TERM_BLOCKED}")
        for r in result.get("rejection_reasons") or []:
            lines.append(f"    - {r}")

    buckets = result.get("buckets") or {}
    if buckets:
        lines.append("  DTE buckets (daily → long):")
        for key in result.get("bucket_order") or buckets.keys():
            b = buckets.get(key) or {}
            count = b.get("candidate_count") or 0
            gate = b.get("gate_status") or "—"
            lines.append(f"    · {key} ({b.get('dte_range')} DTE): {count} candidates · {gate}")
            for c in (b.get("candidates") or [])[:2]:
                lines.append(
                    f"      - {c.get('option_type')} {c.get('strike')} {c.get('days_to_expiration')}DTE "
                    f"liq={c.get('liquidity_label')}"
                )

    lines.append("  Manual review required — not financial advice.")
    return "\n".join(lines)


def _label_long_term(candidates: List[Dict[str, Any]], leaps_min: int) -> List[Dict[str, Any]]:
    out = []
    for c in candidates:
        dte = c.get("days_to_expiration") or 0
        label = LEAPS_LABEL if dte >= leaps_min else LONG_TERM_LABEL
        out.append({**c, "research_dte_label": label, "research_track": "long_term"})
    return out


def _evaluate_short_term(
    record: Dict[str, Any],
    contracts: List[Dict[str, Any]],
    gates: Dict[str, Any],
    cfg: Dict[str, Any],
    u_score: float,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    failures: List[str] = []
    scored: List[Dict[str, Any]] = []
    min_dte = int(gates.get("min_short_dte") or 7)
    allowed_liq = set(gates.get("allowed_liquidity_labels") or ("HIGH_LIQUIDITY", "ACCEPTABLE_LIQUIDITY"))

    for raw in contracts:
        c = score_contract_liquidity(raw, cfg=cfg, skip_dte_penalty=True)
        dte = c.get("days_to_expiration") or 0
        if gates.get("forbid_0dte") and dte < min_dte:
            failures.append("0dte_or_sub_min_dte_blocked")
            continue

        liq_label = c.get("liquidity_label")
        liq_score = float(c.get("liquidity_score") or 0)
        if liq_label not in allowed_liq:
            failures.append("liquidity_gate_failed")
            continue
        if liq_score < float(gates.get("min_liquidity_score") or 55):
            failures.append("liquidity_score_too_low")
            continue

        spread_pct = c.get("spread_pct")
        if spread_pct is not None and spread_pct > float(gates.get("max_spread_pct") or 10):
            failures.append("spread_too_wide")
            continue
        if "spread_too_wide" in (c.get("liquidity_reasons") or []):
            failures.append("spread_too_wide")
            continue

        oi = c.get("open_interest") or 0
        vol = c.get("volume") or 0
        if oi < int(gates.get("min_open_interest") or 250):
            failures.append("open_interest_too_low")
            continue
        if vol < int(gates.get("min_volume") or 20):
            failures.append("volume_too_low")
            continue

        risk = compute_option_risk_research(c, record=record)
        if risk.get("earnings_before_expiration"):
            if not _earnings_buffer_ok(record, c, int(gates.get("earnings_buffer_days") or 7)):
                failures.append("earnings_too_close")
                continue

        iv_risk = risk.get("iv_risk")
        if gates.get("block_missing_iv") and iv_risk == "missing_iv":
            failures.append("missing_iv")
            continue
        if (
            gates.get("block_elevated_iv_without_confluence")
            and iv_risk == "elevated_iv"
            and u_score < float(gates.get("min_confluence_score") or 55)
        ):
            failures.append("elevated_iv_without_confluence")
            continue

        match_score = _short_match_score(c, u_score, risk)
        if match_score < float(gates.get("min_confluence_score") or 55):
            failures.append("confluence_score_too_low")
            continue

        scored.append(
            {
                **c,
                "research_dte_label": SHORT_TERM_LABEL,
                "research_track": "short_term",
                "short_dte_match_score": match_score,
                "short_dte_badge": SHORT_TERM_WORTH_REVIEW,
                "risk_research": risk,
                "gate_pass_reasons": _short_pass_reasons(c, u_score),
            }
        )

    scored.sort(key=lambda x: -x.get("short_dte_match_score", 0))
    # dedupe failure reasons
    unique_failures = list(dict.fromkeys(failures))
    return scored[:5], unique_failures


def _short_match_score(c: Dict[str, Any], u_score: float, risk: Dict[str, Any]) -> float:
    score = u_score * 0.45 + float(c.get("liquidity_score") or 0) * 0.45
    if c.get("liquidity_label") == "HIGH_LIQUIDITY":
        score += 5
    if not risk.get("earnings_before_expiration"):
        score += 5
    if risk.get("iv_risk") not in ("missing_iv", "elevated_iv"):
        score += 3
    return round(max(0.0, min(100.0, score)), 1)


def _short_pass_reasons(c: Dict[str, Any], u_score: float) -> List[str]:
    reasons = [
        f"liquidity {c.get('liquidity_label')} (score {c.get('liquidity_score')})",
        f"underlying confluence {u_score:.0f}",
    ]
    if c.get("spread_pct") is not None:
        reasons.append(f"spread {c.get('spread_pct')}% within gate")
    iv = c.get("implied_volatility")
    if iv not in (None, "missing"):
        reasons.append("IV context available")
    return reasons


def _earnings_buffer_ok(record: Dict[str, Any], contract: Dict[str, Any], buffer_days: int) -> bool:
    earnings = record.get("next_earnings_date")
    exp = contract.get("expiration")
    if not earnings or not exp:
        return True
    try:
        from datetime import datetime

        ed = datetime.fromisoformat(str(earnings)[:10])
        ex = datetime.fromisoformat(str(exp)[:10])
        return (ex - ed).days >= buffer_days
    except Exception:
        return False


def _assert_research_language(payload: Dict[str, Any]) -> None:
    import json

    text = json.dumps(payload).lower()
    for phrase in FORBIDDEN_OUTPUT:
        if phrase in text:
            raise ValueError(f"Forbidden research language detected: {phrase}")
