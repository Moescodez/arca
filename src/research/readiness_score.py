"""FIX-READINESS1 — Research readiness scoring."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def _desk(record: Dict[str, Any], name: str) -> Dict[str, Any]:
    return (record.get("analyst_reports") or {}).get(name) or {}


def _score_label(score: float) -> str:
    if score >= 85:
        return "PR Ready"
    if score >= 70:
        return "Portfolio Ready"
    if score >= 55:
        return "Research Usable"
    if score >= 35:
        return "Diagnostic Only"
    return "Not Ready"


def compute_readiness_scores() -> Dict[str, Any]:
    from src.app.research_dashboard import load_latest_research_records
    from src.research.build_risk_plans import merge_risk_plan_into_record
    from src.research.market_context_panel import build_market_context_panel
    from src.data.datafill.refresh_market_context import load_market_context_cache
    from src.research.watchlist_candidates import partition_candidates
    from src.opportunity.backtest_first_ranker import rank_top_candidates_from_latest

    records, source, generated_at = load_latest_research_records()
    records = [merge_risk_plan_into_record(dict(r)) for r in records]
    mc_panel = build_market_context_panel(load_market_context_cache())
    ranked = rank_top_candidates_from_latest(top_n=5)
    top5 = ranked.get("candidates") or []
    parts = partition_candidates(records, top5=top5)

    from src.utils.market_session import get_market_session

    session = get_market_session()
    mc_ok = mc_panel.get("overall_status") == "ok"
    if not mc_ok and session.uses_last_close:
        spy_ok = mc_panel.get("spy_detail", {}).get("status") == "ok"
        qqq_ok = mc_panel.get("qqq_detail", {}).get("status") == "ok"
        if spy_ok and qqq_ok:
            mc_ok = True
    market_context_readiness = 90 if mc_ok else 40 if mc_panel.get("overall_status") == "warning" else 15

    if not records:
        price_data_readiness = 0
        bad = 0
    else:
        ok = sum(1 for r in records if str(r.get("data_status") or "") == "OK")
        warn = sum(1 for r in records if str(r.get("data_status") or "") == "WARNING")
        bad = sum(1 for r in records if str(r.get("data_status") or "") == "BAD_DATA")
        n = len(records)
        price_data_readiness = round((ok * 100 + warn * 60) / max(n, 1), 1)

    fund_ok = sum(
        1
        for r in records
        if str(_desk(r, "fundamentals").get("foundation_label") or "") not in ("", "Missing Data")
    )
    fundamentals_readiness = round(fund_ok / max(len(records), 1) * 100, 1)

    tech_ok = sum(1 for r in records if _desk(r, "technical").get("technical_grade"))
    technical_readiness = round(tech_ok / max(len(records), 1) * 100, 1)

    rp_ok = sum(
        1
        for r in records
        if (r.get("risk_plan") or {}).get("target_price")
        and ((r.get("risk_plan") or {}).get("invalidation_price") or (r.get("risk_plan") or {}).get("invalidation_level"))
    )
    rp_promotable = sum(1 for r in records if (r.get("risk_plan") or {}).get("risk_plan_type") == "promotable")
    risk_plan_readiness = round(rp_ok / max(len(records), 1) * 100, 1)

    bt_ok = sum(
        1
        for r in records
        if str(r.get("historical_dependability_label") or "").upper() not in ("", "INSUFFICIENT", "AVOID")
    )
    backtest_readiness = round(bt_ok / max(len(records), 1) * 100, 1)

    ai_root = ROOT / "data" / "research" / "companies"
    ai_count = sum(1 for r in records if (ai_root / str(r.get("ticker", "")).upper() / "ai_evaluation.json").exists())
    ai_review_readiness = round(ai_count / max(len(records), 1) * 100, 1)

    watchlist_count = len(parts.get("watchlist") or [])
    dashboard_readiness = 50.0
    if mc_ok:
        dashboard_readiness += 15
    if len(top5) > 0:
        dashboard_readiness += 20
    elif watchlist_count > 0:
        dashboard_readiness += 15
    if price_data_readiness >= 50:
        dashboard_readiness += 10
    dashboard_readiness = min(100, dashboard_readiness)

    scores = {
        "market_context_readiness": market_context_readiness,
        "price_data_readiness": price_data_readiness,
        "fundamentals_readiness": fundamentals_readiness,
        "technical_readiness": technical_readiness,
        "risk_plan_readiness": risk_plan_readiness,
        "backtest_readiness": backtest_readiness,
        "AI_review_readiness": ai_review_readiness,
        "dashboard_readiness": dashboard_readiness,
    }
    overall = round(sum(scores.values()) / len(scores), 1)
    label = _score_label(overall)

    blockers: List[str] = []
    if not mc_ok:
        msg = "Market context SPY/QQQ missing or stale — run refresh-market-context"
        if session.uses_last_close:
            msg += f" (market {session.phase.value}; last close expected)"
        blockers.append(msg)
    if bad > 0:
        blockers.append(f"{bad} tickers BAD_DATA — run diagnose-price-data")
    if not top5 and not watchlist_count:
        blockers.append("No Top 5 or Watchlist candidates — run full-cycle-run")
    elif not top5 and watchlist_count > 0 and rp_promotable == 0 and rp_ok > 0:
        blockers.append(
            f"{watchlist_count} watchlist candidates — no promotable risk plans yet (actionable bias + R/R + backtest)"
        )
    elif risk_plan_readiness < 30:
        blockers.append("Risk plans mostly missing — run build-risk-plans")
    elif rp_ok > 0 and rp_promotable == 0 and watchlist_count == 0:
        blockers.append(
            f"{rp_ok} diagnostic/watchlist risk plans — no promotable plans yet (needs actionable bias + R/R + backtest)"
        )

    return {
        "title": "Research Readiness Report (FIX-READINESS1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": source,
        "research_generated_at": generated_at,
        "scores": scores,
        "overall_readiness": overall,
        "readiness_label": label,
        "top5_count": len(top5),
        "watchlist_count": watchlist_count,
        "blocked_count": len(parts.get("blocked") or []),
        "remaining_blockers": blockers,
        "next_highest_impact_fix": blockers[0] if blockers else "Run full-cycle-run to refresh all layers",
        "dashboard_usable": label in ("Research Usable", "Portfolio Ready", "PR Ready")
        or (watchlist_count > 0 and mc_ok),
        "market_session_phase": session.phase.value,
        "market_session_label": session.label,
        "news_fetch_ok": session.news_fetch_ok,
    }


def run_readiness_report() -> Dict[str, Any]:
    payload = compute_readiness_scores()
    paths = write_readiness_report(payload)
    payload["report_paths"] = paths
    return payload


def write_readiness_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"readiness_report_{ts}.json"
    md_path = REPORTS / f"readiness_report_{ts}.md"
    latest = REPORTS / "readiness_report_latest.json"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    latest.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [
        f"# {payload.get('title')}",
        "",
        f"**Overall:** {payload.get('overall_readiness')} — **{payload.get('readiness_label')}**",
        "",
        "## Scores",
        "",
    ]
    for k, v in (payload.get("scores") or {}).items():
        lines.append(f"- {k}: {v}")
    lines.extend(["", "## Remaining blockers", ""])
    for b in payload.get("remaining_blockers") or []:
        lines.append(f"- {b}")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "latest": str(latest)}
