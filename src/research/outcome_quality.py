"""DATAFILL1 — outcome legitimacy scoring (research-only)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

LEGITIMACY_LABELS = (
    "Institutional-Grade Evidence",
    "Strong Research Evidence",
    "Usable With Manual Review",
    "Weak / Incomplete",
    "Not Legitimate Yet",
)

TOP5_LEGITIMACY_THRESHOLD = 65.0
HC_LEGITIMACY_THRESHOLD = 75.0


def _score_component(present: bool, weight: float, partial: float = 0.0) -> float:
    if present:
        return weight
    return weight * partial


def evaluate_outcome_legitimacy(record: Dict[str, Any]) -> Dict[str, Any]:
    """Compute research outcome legitimacy from real data coverage signals."""
    from src.opportunity.evidence_completeness_gate import evaluate_evidence_completeness
    from src.opportunity.backtest_first_ranker import _check_price_sanity, _top5_evidence_blocks
    from src.opportunity.target_projection import build_target_projection
    from src.opportunity.research_board_export import research_board_row

    rec = dict(record)
    completeness = evaluate_evidence_completeness(rec)
    export_row = research_board_row(rec, str(rec.get("category") or "Custom Watchlist"))
    projection = build_target_projection(rec)
    price_ok, price_blocks, _ = _check_price_sanity(rec, projection, export_row)
    top5_blocks, _ = _top5_evidence_blocks(
        export_row=export_row,
        projection=projection,
        completeness=completeness,
        backtest_edge=str(rec.get("historical_dependability_label") or "INSUFFICIENT"),
        risk_status=str(rec.get("risk_status") or "WARNING"),
        price_blocks=[] if price_ok else price_blocks,
    )

    ticker = str(rec.get("ticker") or "").upper()
    fund_cache = _load_cache("fundamentals", ticker)
    cat_cache = _load_cache("catalysts", ticker)
    sec_cache = _load_cache("sec", ticker)
    opt_cache = _load_cache("options", ticker)

    data_coverage_score = float(completeness.get("evidence_completeness_score") or 0)
    source_agreement_score = 85.0 if rec.get("source_agreement_status") == "Confirmed" else (
        50.0 if rec.get("source_agreement_status") in ("Single Source", "Minor Difference") else 25.0
    )
    freshness_score = 70.0 if rec.get("data_status") == "OK" else 35.0
    fundamentals_completeness = _cache_field_ratio(fund_cache, 19)
    technical_completeness = 75.0 if rec.get("setup_label") else 40.0
    bt_label = str(rec.get("historical_dependability_label") or "INSUFFICIENT")
    backtest_completeness = {"DEPENDABLE": 90, "DEVELOPING": 75, "PROMISING": 65, "INSUFFICIENT": 30, "AVOID": 10}.get(bt_label, 30)
    catalyst_completeness = 70.0 if cat_cache and cat_cache.get("source_count", 0) >= 2 else 40.0 if cat_cache else 20.0
    opts_status = (opt_cache or {}).get("options_data_status", "MANUAL_REVIEW_REQUIRED")
    options_realism_score = 60.0 if opts_status == "PARTIAL_CHAIN" else 25.0

    manual_burden = 0
    if completeness.get("manual_review_required"):
        manual_burden += 15
    if opts_status == "MANUAL_REVIEW_REQUIRED":
        manual_burden += 10
    if not sec_cache or sec_cache.get("filings_found", 0) == 0:
        manual_burden += 5

    outcome_score = (
        data_coverage_score * 0.20
        + source_agreement_score * 0.15
        + freshness_score * 0.10
        + fundamentals_completeness * 0.15
        + technical_completeness * 0.10
        + backtest_completeness * 0.15
        + catalyst_completeness * 0.08
        + options_realism_score * 0.07
        - manual_burden
    )
    outcome_score = max(0.0, min(100.0, round(outcome_score, 1)))

    if outcome_score >= 85:
        label = LEGITIMACY_LABELS[0]
    elif outcome_score >= 72:
        label = LEGITIMACY_LABELS[1]
    elif outcome_score >= 55:
        label = LEGITIMACY_LABELS[2]
    elif outcome_score >= 35:
        label = LEGITIMACY_LABELS[3]
    else:
        label = LEGITIMACY_LABELS[4]

    top5_allowed = outcome_score >= TOP5_LEGITIMACY_THRESHOLD and not top5_blocks
    hc_allowed = outcome_score >= HC_LEGITIMACY_THRESHOLD and completeness.get("high_conviction_allowed")

    return {
        "ticker": ticker,
        "data_coverage_score": data_coverage_score,
        "source_agreement_score": source_agreement_score,
        "freshness_score": freshness_score,
        "fundamentals_completeness_score": fundamentals_completeness,
        "technical_completeness_score": technical_completeness,
        "backtest_completeness_score": backtest_completeness,
        "catalyst_completeness_score": catalyst_completeness,
        "options_realism_score": options_realism_score,
        "manual_review_burden": manual_burden,
        "outcome_legitimacy_score": outcome_score,
        "outcome_legitimacy_label": label,
        "top5_legitimacy_allowed": top5_allowed,
        "high_conviction_legitimacy_allowed": hc_allowed,
        "top5_block_reasons": top5_blocks,
        "sec_filings_found": (sec_cache or {}).get("filings_found", 0),
        "fundamentals_cache_fields": (fund_cache or {}).get("fields_present", 0),
        "research_only": True,
    }


def _load_cache(kind: str, ticker: str) -> Optional[Dict[str, Any]]:
    try:
        if kind == "fundamentals":
            from src.data.datafill.refresh_fundamentals import load_fundamentals_cache
            return load_fundamentals_cache(ticker)
        if kind == "catalysts":
            from src.data.datafill.refresh_catalysts import load_catalyst_cache
            return load_catalyst_cache(ticker)
        if kind == "sec":
            from pathlib import Path
            import json
            path = Path(__file__).resolve().parents[2] / "data" / "cache" / "sec" / f"{ticker.upper()}_sec_summary.json"
            if path.exists():
                return json.loads(path.read_text(encoding="utf-8"))
        if kind == "options":
            from pathlib import Path
            import json
            path = Path(__file__).resolve().parents[2] / "data" / "cache" / "options" / f"{ticker.upper()}_options_chain_normalized.json"
            if path.exists():
                return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None


def _cache_field_ratio(cache: Optional[Dict[str, Any]], total: int) -> float:
    if not cache:
        return 0.0
    present = cache.get("fields_present")
    if present is not None and total:
        return round(float(present) / total * 100, 1)
    return 30.0 if cache else 0.0
