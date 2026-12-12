"""Phase 12B — per-ticker strategy gate explanation (research-only)."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from src.research.strategy_gate_profiles import classify_with_profile, get_profile

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

DATA_GATE_PREFIXES = (
    "price_missing",
    "price_non_positive",
    "price_data_status_",
    "data_status_",
    "missing_desks",
    "missing_target",
    "missing_invalidation",
    "missing_rr",
    "no_valid_target",
    "evidence_failed",
    "evidence_insufficient",
    "coverage_missing",
    "coverage_weak",
    "missing_options_data",
    "stale_price_data",
    "analyst_not_top5_eligible",
)

STRATEGY_GATE_KEYS = (
    "BAD_RISK",
    "classification_avoid",
    "backtest_AVOID",
    "backtest_INSUFFICIENT",
    "evidence_gate_block",
    "no_valid_risk_plan",
    "poor_liquidity",
    "risk_plan_watchlist_only",
    "risk_plan_diagnostic_only",
    "risk_plan_unavailable",
    "conflicting_trend",
    "invalidated_pattern",
    "analyst_audit_fail",
    "source_agreement_conflict",
)


def _gate_category(key: str) -> str:
    k = str(key).lower()
    if any(k.startswith(p) or p in k for p in DATA_GATE_PREFIXES):
        return "data"
    if k in {s.lower() for s in STRATEGY_GATE_KEYS}:
        return "strategy"
    if "backtest" in k and "insufficient" in k:
        return "data"
    if "backtest" in k:
        return "strategy"
    return "strategy"


def _load_record(ticker: str) -> Optional[Dict[str, Any]]:
    try:
        from src.app.ticker_terminal import load_ticker_record

        return load_ticker_record(ticker.upper().strip())
    except Exception:
        return None


def _evaluate_gates(record: Optional[Dict[str, Any]], ticker: str, *, cached_only: bool = False) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    passed: List[str] = []
    failed: List[str] = []
    warnings: List[str] = []
    missing: List[str] = []

    if not record or record.get("data_status") == "MISSING_DATA":
        missing.extend(["board_record", "price_data", "desk_artifacts"])
        return {
            "passed_gates": passed,
            "failed_gates": failed,
            "warning_gates": warnings,
            "missing_data_gates": missing,
            "top5_qualified": False,
            "strategy_blocked": False,
            "data_missing": True,
            "diagnosis": None,
            "confluence": None,
        }

    data_status = str(record.get("data_status") or "OK").upper()
    if data_status == "OK":
        passed.append("price_data_ok")
    elif data_status == "WARNING":
        warnings.append("price_data_warning")
    else:
        missing.append(f"price_data_{data_status.lower()}")

    diagnosis: Optional[Dict[str, Any]] = None
    try:
        from src.research.diagnose_promotion_path import diagnose_promotion_for_record

        diagnosis = diagnose_promotion_for_record(record, cached_only=True) if cached_only else diagnose_promotion_for_record(record)
    except Exception:
        diagnosis = {"top5_blocks": [], "hard_blocks": [], "gate_warnings": []}

    top5_blocks = list(diagnosis.get("top5_blocks") or [])
    hard_blocks = list(diagnosis.get("hard_blocks") or [])
    gate_warnings = list(diagnosis.get("gate_warnings") or [])

    for b in top5_blocks:
        cat = _gate_category(b)
        if cat == "data":
            missing.append(b)
        else:
            failed.append(b)
    for b in hard_blocks:
        if b not in top5_blocks:
            if _gate_category(b) == "data":
                missing.append(b)
            else:
                failed.append(b)
    warnings.extend(gate_warnings)

    confluence: Optional[Dict[str, Any]] = None
    try:
        from src.research.ticker_data import load_artifact

        confluence = load_artifact(sym, "confluence.json")
        if not confluence:
            missing.append("confluence.json")
        else:
            for b in confluence.get("blockers") or []:
                key = str(b)
                if key not in failed and key not in missing:
                    if _gate_category(key) == "data":
                        missing.append(key)
                    else:
                        failed.append(key)
            for m in confluence.get("missing_data") or []:
                if m not in missing:
                    missing.append(str(m))
    except Exception:
        missing.append("confluence.json")

    try:
        from src.opportunity.evidence_completeness_gate import evaluate_evidence_completeness

        ev = evaluate_evidence_completeness(record)
        label = str(ev.get("evidence_completeness_label") or "")
        if label == "Complete":
            passed.append("evidence_complete")
        elif label in ("Usable With Warnings", "Partial"):
            warnings.append(f"evidence_{label.lower().replace(' ', '_')}")
        elif label in ("Failed", "Insufficient"):
            missing.append(f"evidence_{label.lower()}")
        cov = str(ev.get("data_coverage_label") or "")
        if cov in ("Missing", "Weak"):
            missing.append(f"coverage_{cov.lower()}")
    except Exception:
        warnings.append("evidence_completeness_check_skipped")

    rp = record.get("risk_plan") or {}
    if rp.get("target_price") and (rp.get("invalidation_price") or rp.get("invalidation_level")):
        passed.append("risk_plan_structure")
    else:
        if not rp.get("target_price"):
            missing.append("missing_target")
        if not (rp.get("invalidation_price") or rp.get("invalidation_level")):
            missing.append("missing_invalidation")

    if record.get("trade_allowed"):
        passed.append("risk_gate_passed")
    elif rp.get("risk_label") == "BAD_RISK" or "BAD_RISK" in failed:
        failed.append("BAD_RISK")

    top5_qualified = bool(diagnosis.get("top5_qualified")) if diagnosis else len(top5_blocks) == 0
    if top5_qualified:
        passed.append("top5_qualified")

    data_missing = (
        data_status in ("BAD_DATA", "MISSING_DATA")
        or len(missing) >= 3
        or (not record.get("setup_label") and not rp.get("target_price") and len(missing) >= 2)
    )
    strategy_blocked = bool(failed) and not data_missing

    return {
        "passed_gates": sorted(set(passed)),
        "failed_gates": sorted(set(failed)),
        "warning_gates": sorted(set(warnings)),
        "missing_data_gates": sorted(set(missing)),
        "top5_qualified": top5_qualified,
        "strategy_blocked": strategy_blocked,
        "data_missing": data_missing,
        "diagnosis": diagnosis,
        "confluence": confluence,
    }


def _next_action(record: Optional[Dict[str, Any]], gates: Dict[str, Any], sym: str) -> str:
    if gates.get("data_missing"):
        missing = gates.get("missing_data_gates") or []
        if "board_record" in missing or not record:
            return "Populate board record and desk artifacts before strategy evaluation."
        if any("price" in m for m in missing):
            return "Refresh price data and verify OHLCV sanity."
        if any("evidence" in m or "coverage" in m for m in missing):
            return "Run full-cycle or datafill to populate desk evidence."
        return "Refresh missing artifacts — data population required before classification."

    diag = gates.get("diagnosis") or {}
    steps = diag.get("next_steps") or []
    if steps:
        return str(steps[0])

    failed = gates.get("failed_gates") or []
    if "BAD_RISK" in failed:
        return "Improve structural R/R and invalidation — strategy gate, not missing data."
    if failed:
        return f"Resolve strategy gate: {failed[0].replace('_', ' ')}."
    return "Manual review — gates passed but promotion still requires human confirmation."


def explain_gate(
    ticker: str,
    *,
    profile: str = "strict",
    record: Optional[Dict[str, Any]] = None,
    cached_only: bool = False,
) -> Dict[str, Any]:
    """Build standard gate explanation object for one ticker."""
    sym = ticker.upper().strip()
    rec = record if record is not None else _load_record(sym)
    prof = get_profile(profile)
    gates = _evaluate_gates(rec, sym, cached_only=cached_only)

    confluence = gates.get("confluence") or {}
    confluence_score = float(confluence.get("confluence_score") or 0)
    setup_grade = None
    backtest_edge = None
    if rec:
        setup_grade = rec.get("setup_label") or (rec.get("analyst_reports") or {}).get("technical", {}).get("technical_grade")
        bt = (rec.get("analyst_reports") or {}).get("backtest") or {}
        backtest_edge = bt.get("backtest_edge_label") or rec.get("historical_dependability_label")

    has_partial = bool(
        rec
        and (
            rec.get("setup_label")
            or (rec.get("risk_plan") or {}).get("target_price")
            or (rec.get("analyst_reports") or {})
        )
    )

    final_status = classify_with_profile(
        profile=prof,
        data_missing=bool(gates.get("data_missing")),
        top5_qualified=bool(gates.get("top5_qualified")),
        strategy_blocked=bool(gates.get("strategy_blocked")),
        confluence_score=confluence_score,
        setup_grade=setup_grade,
        backtest_edge=backtest_edge,
        has_partial_evidence=has_partial,
    )

    failed = gates.get("failed_gates") or []
    missing = gates.get("missing_data_gates") or []
    top_blocker = (missing[0] if gates.get("data_missing") and missing else failed[0] if failed else None)

    return {
        "ticker": sym,
        "profile": prof.get("name", "strict"),
        "final_status": final_status,
        "grade": setup_grade or "—",
        "confluence_score": confluence_score if confluence else None,
        "confluence_label": confluence.get("confluence_label") if confluence else None,
        "passed_gates": gates.get("passed_gates") or [],
        "failed_gates": failed,
        "warning_gates": gates.get("warning_gates") or [],
        "missing_data_gates": missing,
        "top_blocker": top_blocker,
        "bottleneck": _bottleneck_hint(gates),
        "next_action": _next_action(rec, gates, sym),
        "exact_refresh_command": f"python main.py ticker-refresh --ticker {sym} --safe",
        "exact_review_command": f"python main.py gate-explain --ticker {sym} --profile {prof.get('name', 'strict')}",
        "research_only": True,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }


def _bottleneck_hint(gates: Dict[str, Any]) -> str:
    missing = gates.get("missing_data_gates") or []
    failed = gates.get("failed_gates") or []
    if gates.get("data_missing") or len(missing) > len(failed):
        return "data"
    if failed:
        return "strategy"
    return "none"


def explain_gates(
    tickers: Sequence[str],
    *,
    profile: str = "strict",
) -> List[Dict[str, Any]]:
    return [explain_gate(t, profile=profile) for t in tickers]


def build_gate_summary_for_tickers(tickers: Sequence[str]) -> Dict[str, Any]:
    """Aggregate gate explanation counts for dashboard Gate Summary card."""
    results = [explain_gate(t, profile="strict", cached_only=True) for t in tickers]
    counts = {
        "research_candidates": 0,
        "watchlist_candidates": 0,
        "study_candidates": 0,
        "blocked": 0,
        "data_missing": 0,
        "manual_review": 0,
    }
    blocker_counter: Counter[str] = Counter()
    for r in results:
        st = str(r.get("final_status") or "")
        if st == "Research Candidate":
            counts["research_candidates"] += 1
        elif st == "Watchlist Candidate":
            counts["watchlist_candidates"] += 1
        elif st == "Study Candidate":
            counts["study_candidates"] += 1
        elif st == "Blocked Candidate":
            counts["blocked"] += 1
        elif st == "Data Missing / Not Evaluated":
            counts["data_missing"] += 1
        else:
            counts["manual_review"] += 1
        tb = r.get("top_blocker")
        if tb:
            blocker_counter[str(tb)] += 1
    top_blockers = [{"blocker": k, "count": v} for k, v in blocker_counter.most_common(3)]
    data_gates = sum(len(r.get("missing_data_gates") or []) for r in results)
    strategy_gates = sum(len(r.get("failed_gates") or []) for r in results)
    if counts["data_missing"] >= counts["blocked"] and data_gates >= strategy_gates:
        bottleneck = "Data population is the bottleneck, not strategy strictness."
    elif counts["blocked"] > counts["data_missing"]:
        bottleneck = "Strategy strictness is the bottleneck."
    else:
        bottleneck = "Mixed — review data and strategy gates."
    return {
        "counts": counts,
        "top_blockers": top_blockers,
        "bottleneck_verdict": bottleneck,
        "gate_explain_command": "python main.py gate-explain --watchlist core",
        "calibration_command": "python main.py strategy-calibration --watchlist core --save-report",
        "ticker_count": len(results),
        "research_only": True,
    }


def _resolve_tickers(
    *,
    ticker: Optional[str] = None,
    tickers: Optional[Sequence[str]] = None,
    watchlist: Optional[str] = None,
) -> List[str]:
    if tickers:
        return [t.upper().strip() for t in tickers if t and str(t).strip()]
    if ticker:
        return [ticker.upper().strip()]
    if watchlist:
        from src.research.ticker_data import resolve_universe_tickers

        return resolve_universe_tickers(watchlist)
    return []


def run_gate_explain(
    *,
    ticker: Optional[str] = None,
    tickers: Optional[Sequence[str]] = None,
    watchlist: Optional[str] = None,
    profile: str = "strict",
    save_report: bool = False,
) -> Dict[str, Any]:
    syms = _resolve_tickers(ticker=ticker, tickers=tickers, watchlist=watchlist)
    if not syms:
        syms = ["AMD", "PLTR"]

    results = explain_gates(syms, profile=profile)
    payload = {
        "title": "Strategy Gate Explanation",
        "profile": profile,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": syms,
        "results": results,
        "summary": _summarize_results(results),
        "research_only": True,
    }
    if save_report:
        paths = write_gate_explain_report(payload)
        payload["report_paths"] = paths
    return payload


def _summarize_results(results: List[Dict[str, Any]]) -> str:
    counts: Dict[str, int] = {}
    for r in results:
        st = r.get("final_status") or "Unknown"
        counts[st] = counts.get(st, 0) + 1
    parts = [f"{k}: {v}" for k, v in sorted(counts.items())]
    return "; ".join(parts) if parts else "No tickers evaluated"


def write_gate_explain_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"gate_explain_{ts}.json"
    md_path = REPORTS / f"gate_explain_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        f"# {payload.get('title')}",
        "",
        f"Profile: **{payload.get('profile')}**",
        "",
        payload.get("summary", ""),
        "",
    ]
    for r in payload.get("results") or []:
        lines.extend(
            [
                f"## {r.get('ticker')} — {r.get('final_status')}",
                f"- Grade: {r.get('grade')} · Confluence: {r.get('confluence_score')}",
                f"- Top blocker: {r.get('top_blocker') or 'none'}",
                f"- Failed: {', '.join(r.get('failed_gates') or []) or 'none'}",
                f"- Missing: {', '.join(r.get('missing_data_gates') or []) or 'none'}",
                f"- Next: {r.get('next_action')}",
                f"- Refresh: `{r.get('exact_refresh_command')}`",
                "",
            ]
        )
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
