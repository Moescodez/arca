"""Per-desk analysis, reasoning, and backtest-derived probability for UI drill-down."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.research.ticker_data import load_artifact


def _pct(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        val = float(value)
    except (TypeError, ValueError):
        return None
    if val <= 1.0:
        val *= 100.0
    return round(max(0.0, min(100.0, val)), 1)


def _clip_text(text: Any, limit: int = 420) -> str:
    s = str(text or "").strip()
    if len(s) <= limit:
        return s
    return s[: limit - 1].rstrip() + "…"


def _backtest_bundle(record: Dict[str, Any]) -> Dict[str, Any]:
    sym = str(record.get("ticker") or "").upper()
    bt = (record.get("analyst_reports") or {}).get("backtest") or {}
    strat = load_artifact(sym, "strategy_backtests.json") or {}
    merged = {**strat, **{k: v for k, v in bt.items() if v is not None}}
    sample = int(
        merged.get("historical_sample_size")
        or merged.get("sample_size")
        or record.get("historical_sample_size")
        or 0
    )
    win = _pct(
        merged.get("historical_success_rate")
        or merged.get("historical_win_rate")
        or record.get("historical_win_rate")
    )
    return {
        "sample_size": sample,
        "probability_pct": win,
        "edge_label": merged.get("backtest_edge_label")
        or merged.get("dependability_label")
        or merged.get("strategy_confidence")
        or "INSUFFICIENT",
        "false_breakout_rate": merged.get("false_breakout_rate"),
        "matched_rules": merged.get("matched_rules") or [],
        "failed_rules": merged.get("failed_rules") or [],
        "strategy_match_score": merged.get("strategy_match_score"),
        "best_timeframe": merged.get("best_timeframe"),
        "raw": merged,
    }


def _pattern_backtest(sym: str) -> Dict[str, Any]:
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    cache = root / "data" / "cache" / "backtests" / f"{sym}_pattern_backtest.json"
    if cache.exists():
        try:
            import json

            return json.loads(cache.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _detail_shell(
    *,
    key: str,
    label: str,
    ticker: str,
    status: str,
    probability_pct: Optional[float],
    sample_size: Optional[int],
    probability_basis: str,
    analysis: str,
    reasoning: str,
    fix_command: str,
    tab: str,
) -> Dict[str, Any]:
    prob = probability_pct
    if prob is None:
        confidence = "none"
    elif prob >= 55:
        confidence = "high"
    elif prob >= 40:
        confidence = "medium"
    else:
        confidence = "low"
    return {
        "key": key,
        "label": label,
        "status": status,
        "probability_pct": prob,
        "probability_display": f"{prob:.1f}%" if prob is not None else "—",
        "sample_size": sample_size,
        "probability_basis": probability_basis,
        "analysis": analysis,
        "reasoning": reasoning,
        "confidence_tier": confidence,
        "tab_link": f"/research/ticker/{ticker}?tab={tab}",
        "fix_command": fix_command,
        "research_only": True,
    }


def build_desk_detail(key: str, record: Dict[str, Any], *, status: str = "missing") -> Dict[str, Any]:
    sym = str(record.get("ticker") or "TICKER").upper()
    bt = _backtest_bundle(record)
    reports = record.get("analyst_reports") or {}
    base_prob = bt["probability_pct"]
    base_sample = bt["sample_size"] or None
    edge = bt["edge_label"]

    if key == "backtest":
        matched = ", ".join(bt["matched_rules"][:4]) or "none"
        failed = ", ".join(bt["failed_rules"][:4]) or "none"
        analysis = (
            f"Strategy backtest label: {edge}. "
            f"Sample n={base_sample or '—'}. "
            f"Matched rules: {matched}. Failed rules: {failed}."
        )
        reasoning = (
            "Historical success rate is the share of similar setups that reached target before invalidation "
            "in the stored backtest window. Research-only — not a live trading signal."
        )
        if bt.get("false_breakout_rate") is not None:
            reasoning += f" False breakout rate: {bt['false_breakout_rate']}%."
        return _detail_shell(
            key=key,
            label="Backtest",
            ticker=sym,
            status=status,
            probability_pct=base_prob,
            sample_size=base_sample,
            probability_basis="historical_success_rate (strategy backtest)",
            analysis=analysis,
            reasoning=reasoning,
            fix_command=f"python main.py refresh-pattern-backtests --tickers {sym} --safe",
            tab="strategy_backtest",
        )

    if key == "fundamentals":
        fund = reports.get("fundamentals") or load_artifact(sym, "fundamentals.json") or {}
        foundation = fund.get("foundation_label") or fund.get("company_label") or "—"
        summary = _clip_text(fund.get("fundamentals_summary") or fund.get("business_description"))
        prob = base_prob
        basis = "historical_success_rate (fundamentals desk uses setup backtest as context)"
        if prob is None:
            reasoning = "No backtest sample linked yet — fundamentals alone are not probability-scored."
        else:
            reasoning = (
                f"Fundamentals grade: {foundation}. Backtest context suggests {prob:.1f}% historical follow-through "
                f"for comparable setups (n={base_sample or '—'}). Desk quality ≠ trade probability."
            )
        return _detail_shell(
            key=key,
            label="Fundamentals",
            ticker=sym,
            status=status,
            probability_pct=prob,
            sample_size=base_sample,
            probability_basis=basis,
            analysis=summary or f"Foundation label: {foundation}.",
            reasoning=reasoning,
            fix_command=f"python main.py refresh-fundamentals --tickers {sym} --safe",
            tab="company",
        )

    if key == "technicals":
        tech = reports.get("technical") or load_artifact(sym, "technicals.json") or {}
        grade = tech.get("technical_grade") or tech.get("technical_bias") or "—"
        summary = _clip_text(tech.get("technical_summary") or tech.get("trend"))
        pat_bt = _pattern_backtest(sym)
        prob = _pct(pat_bt.get("historical_win_rate")) or base_prob
        sample = int(pat_bt.get("sample_size") or 0) or base_sample
        basis = (
            "pattern_backtest win rate"
            if pat_bt.get("historical_win_rate") is not None
            else "historical_success_rate (strategy backtest)"
        )
        reasoning = (
            f"Technical grade {grade}. Probability reflects how often this ticker's historical patterns "
            f"and structure reached target in backtests (n={sample or '—'})."
        )
        return _detail_shell(
            key=key,
            label="Technicals",
            ticker=sym,
            status=status,
            probability_pct=prob,
            sample_size=sample,
            probability_basis=basis,
            analysis=summary or f"Structure: {grade}.",
            reasoning=reasoning,
            fix_command=f"python main.py chart-refresh --ticker {sym} --timeframe 1D",
            tab="technicals",
        )

    if key == "patterns":
        pat = load_artifact(sym, "patterns.json") or {}
        patterns = list(pat.get("patterns") or []) + list(pat.get("manual_patterns") or [])
        primary = patterns[0] if patterns else {}
        pname = primary.get("pattern_name") or primary.get("name") or "—"
        pat_bt = _pattern_backtest(sym)
        prob = _pct(pat_bt.get("historical_win_rate")) or base_prob
        sample = int(pat_bt.get("sample_size") or 0) or base_sample
        dep = pat_bt.get("dependability_label") or edge
        analysis = (
            f"Primary pattern: {pname}. "
            f"{len(patterns)} pattern(s) on file. Dependability: {dep}."
        )
        if primary.get("reason"):
            analysis += " " + _clip_text(primary.get("reason"), 180)
        reasoning = (
            "Pattern probability uses historical win rate for this ticker's detected setups in the pattern backtest engine. "
            "Manual review required for unvalidated candidates."
        )
        return _detail_shell(
            key=key,
            label="Patterns",
            ticker=sym,
            status=status,
            probability_pct=prob,
            sample_size=sample,
            probability_basis="pattern_backtest win rate",
            analysis=analysis,
            reasoning=reasoning,
            fix_command=f"python main.py chart-patterns --ticker {sym}",
            tab="patterns",
        )

    if key == "risk_plan":
        rp = record.get("risk_plan") or load_artifact(sym, "risk_plan.json") or {}
        rtype = rp.get("risk_plan_type") or rp.get("risk_label") or "—"
        rr = rp.get("estimated_rr") or rp.get("estimated_RR")
        prob = base_prob
        if prob is not None and rr is not None:
            try:
                rr_f = float(rr)
                if rr_f >= 2.5:
                    prob = min(100.0, prob + 5.0)
                elif rr_f < 1.5:
                    prob = max(0.0, prob - 8.0)
            except (TypeError, ValueError):
                pass
        analysis = (
            f"Risk plan: {rtype}. "
            f"Target {rp.get('target_price') or rp.get('target') or '—'} · "
            f"Invalidation {rp.get('invalidation_price') or rp.get('invalidation_level') or '—'} · "
            f"R/R {rr or '—'}."
        )
        reasoning = (
            "Risk-plan probability starts from historical setup success rate, lightly adjusted for estimated R/R "
            "(better R/R slightly raises research confidence; poor R/R lowers it). Not execution advice."
        )
        return _detail_shell(
            key=key,
            label="Risk plan",
            ticker=sym,
            status=status,
            probability_pct=prob,
            sample_size=base_sample,
            probability_basis="historical_success_rate ± R/R adjustment",
            analysis=analysis,
            reasoning=reasoning,
            fix_command=f"python main.py ticker-risk-plan --ticker {sym}",
            tab="risk_plan",
        )

    if key == "news":
        news = load_artifact(sym, "news.json") or {}
        items = news.get("items") or []
        high = int((news.get("impact_summary") or {}).get("high_impact_count") or 0)
        headlines = "; ".join(
            _clip_text(i.get("headline"), 80) for i in items[:3] if isinstance(i, dict) and i.get("headline")
        )
        prob = base_prob
        if prob is not None and high:
            prob = min(100.0, prob + min(6.0, high * 2.0))
        analysis = headlines or "No cached headlines — catalyst desk empty."
        reasoning = (
            "News desk does not have its own trade backtest. Shown probability is setup backtest success rate "
            "with a small boost when high-impact headlines align with the thesis. Catalyst confirmation still manual."
        )
        return _detail_shell(
            key=key,
            label="News",
            ticker=sym,
            status=status,
            probability_pct=prob,
            sample_size=base_sample,
            probability_basis="setup backtest + high-impact news boost",
            analysis=analysis,
            reasoning=reasoning,
            fix_command=f"python main.py refresh-catalysts --tickers {sym} --safe",
            tab="news_catalysts",
        )

    return _detail_shell(
        key=key,
        label=key.replace("_", " ").title(),
        ticker=sym,
        status=status,
        probability_pct=base_prob,
        sample_size=base_sample,
        probability_basis="historical_success_rate",
        analysis="Desk detail unavailable.",
        reasoning="Run ticker refresh to populate desk artifacts.",
        fix_command=f"python main.py ticker-refresh --ticker {sym} --safe",
        tab="overview",
    )


def build_header_stat_details(record: Dict[str, Any], overview: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Detail payloads for ticker header stat boxes."""
    sym = str(record.get("ticker") or "TICKER").upper()
    bt = _backtest_bundle(record)
    base_prob = bt["probability_pct"]
    sample = bt["sample_size"] or None

    status = overview.get("final_research_status") or "—"
    conf_score = overview.get("confluence_score")
    rp_status = overview.get("risk_plan_status") or "—"

    return {
        "research_status": _detail_shell(
            key="research_status",
            label="Research Status",
            ticker=sym,
            status="present",
            probability_pct=base_prob,
            sample_size=sample,
            probability_basis="historical_success_rate for current classification",
            analysis=f"Final status: {status}. Classification: {overview.get('classification') or '—'}.",
            reasoning=(
                "Research status combines evidence gates and desk quality. "
                "Probability shows how often similar setups succeeded in backtests — not promotion odds."
            ),
            fix_command=f"python main.py gate-explain --ticker {sym} --profile strict",
            tab="overview",
        ),
        "confluence": _detail_shell(
            key="confluence",
            label="Confluence",
            ticker=sym,
            status="present" if conf_score not in (None, "—", "") else "missing",
            probability_pct=base_prob if conf_score in (None, "—", "") else _pct(conf_score) or base_prob,
            sample_size=sample,
            probability_basis="confluence score or setup backtest fallback",
            analysis=f"Confluence score: {conf_score or '—'}. Strategy match: {overview.get('strategy_match_score') or '—'}.",
            reasoning=(
                "When confluence score is numeric, it is shown as research alignment %. "
                "Otherwise falls back to historical setup success rate from backtests."
            ),
            fix_command=f"python main.py confluence --ticker {sym}",
            tab="confluence",
        ),
        "risk_plan": build_desk_detail("risk_plan", record, status="present"),
        "ai_review": _detail_shell(
            key="ai_review",
            label="AI Review",
            ticker=sym,
            status="present",
            probability_pct=base_prob,
            sample_size=sample,
            probability_basis="rules-only review uses backtest context",
            analysis="AI mode: Rules-only (LLM disabled). Thesis evaluated against local artifacts and gates.",
            reasoning=(
                "Rules-only review does not invent probabilities. "
                "Backtest success rate is shown as the empirical anchor for manual review."
            ),
            fix_command=f"python main.py ai-research-evaluate --ticker {sym} --mode rules-only",
            tab="ai_thesis",
        ),
    }


def attach_desk_details(inspection: Dict[str, Any], record: Dict[str, Any]) -> Dict[str, Any]:
    """Merge drill-down detail into inspect_ticker_desks() payload."""
    desks: List[Dict[str, Any]] = []
    for desk in inspection.get("desks") or []:
        key = desk.get("key") or ""
        detail = build_desk_detail(key, record, status=desk.get("status") or "missing")
        desks.append({**desk, "detail": detail})
    out = dict(inspection)
    out["desks"] = desks
    return out
