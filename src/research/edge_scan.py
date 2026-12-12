"""Phase 12C — universe-aware edge scan with four output buckets."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.confidence_score import compute_confidence_score
from src.research.ticker_data import load_artifact
from src.research.universe_edge import (
    ACTIVE_TRADING_LABEL,
    CORE_RESEARCH_LABEL,
    SANDBOX_LABEL,
    apply_sandbox_label_safety,
    resolve_edge_scan_tickers,
    sandbox_warnings,
    universe_primary_label,
)

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

BUCKET_WORTH = "worth_reviewing_today"
BUCKET_WATCHLIST = "watchlist_waiting"
BUCKET_SANDBOX = "volatility_sandbox_only"
BUCKET_BLOCKED = "blocked_missing_data"

BUCKET_LABELS = {
    BUCKET_WORTH: "Worth Reviewing Today",
    BUCKET_WATCHLIST: "Watchlist / Waiting for Confirmation",
    BUCKET_SANDBOX: "Volatility Sandbox Only",
    BUCKET_BLOCKED: "Blocked or Missing Data",
}


def _load_record(ticker: str) -> Optional[Dict[str, Any]]:
    try:
        from src.app.ticker_terminal import load_ticker_record

        return load_ticker_record(ticker)
    except Exception:
        return None


def _journal_stats(ticker: str) -> Dict[str, Any]:
    try:
        from src.research.edge_journal import journal_confidence_for_ticker

        return journal_confidence_for_ticker(ticker)
    except Exception:
        return {}


def _evidence_completeness(record: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not record:
        return {}
    try:
        from src.opportunity.evidence_completeness_gate import evaluate_evidence_completeness

        return evaluate_evidence_completeness(record)
    except Exception:
        return {}


def _setup_type(record: Optional[Dict[str, Any]]) -> str:
    if not record:
        return "—"
    return (
        record.get("setup_label")
        or (record.get("analyst_reports") or {}).get("technical", {}).get("technical_grade")
        or record.get("pattern_type")
        or "—"
    )


def _technical_structure(record: Optional[Dict[str, Any]]) -> str:
    if not record:
        return "missing"
    tech = (record.get("analyst_reports") or {}).get("technical") or {}
    trend = record.get("trend") or tech.get("trend") or tech.get("structure_label")
    return str(trend or "unknown")


def _options_status(sym: str, record: Optional[Dict[str, Any]]) -> str:
    opt = load_artifact(sym, "options_research.json") or {}
    if not opt:
        return "not loaded"
    label = opt.get("strategy_label") or opt.get("liquidity_label") or "research artifact present"
    dte = opt.get("primary_dte_bucket") or opt.get("dte_bucket")
    if dte:
        return f"{label} · {dte} bucket"
    return str(label)


def _backtest_stats(sym: str, record: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    cached = load_artifact(sym, "strategy_backtests.json") or {}
    if cached:
        return cached
    bt = ((record or {}).get("analyst_reports") or {}).get("backtest") or {}
    return bt if isinstance(bt, dict) else {}


def _propose_status(
    *,
    universe: str,
    gate: Dict[str, Any],
    confidence: Dict[str, Any],
) -> str:
    final = str(gate.get("final_status") or "")
    if "Data Missing" in final or gate.get("missing_data_gates"):
        return "Data Missing"
    if "Blocked" in final or gate.get("failed_gates"):
        return "Blocked Candidate"
    conf_label = confidence.get("confidence_label") or ""
    if universe == "volatility_sandbox":
        if conf_label == "Insufficient Evidence":
            return "Manual Review Required"
        return SANDBOX_LABEL
    primary = universe_primary_label(universe)
    if conf_label == "High Confidence Research Setup":
        return primary
    if conf_label == "Medium Confidence Research Setup":
        return primary if universe != "volatility_sandbox" else SANDBOX_LABEL
    if "Watchlist" in final or "Study" in final:
        return "Study Candidate"
    if conf_label == "Low Confidence / Study Only":
        return "Study Candidate"
    return "Manual Review Required"


def _assign_bucket(*, status: str, universe: str, confidence: Dict[str, Any], gate: Dict[str, Any]) -> str:
    if status in ("Data Missing", "Blocked Candidate") or gate.get("data_missing"):
        return BUCKET_BLOCKED
    if universe == "volatility_sandbox" or status == SANDBOX_LABEL:
        if status in (SANDBOX_LABEL, "Study Candidate", "Manual Review Required"):
            return BUCKET_SANDBOX if status != "Study Candidate" or universe == "volatility_sandbox" else BUCKET_WATCHLIST
        return BUCKET_SANDBOX
    conf_label = confidence.get("confidence_label") or ""
    if conf_label == "High Confidence Research Setup" and status in (
        CORE_RESEARCH_LABEL,
        ACTIVE_TRADING_LABEL,
    ):
        return BUCKET_WORTH
    if conf_label in ("Medium Confidence Research Setup", "Low Confidence / Study Only"):
        return BUCKET_WATCHLIST
    if status in ("Study Candidate", "Manual Review Required"):
        return BUCKET_WATCHLIST
    if status in (CORE_RESEARCH_LABEL, ACTIVE_TRADING_LABEL):
        return BUCKET_WORTH if conf_label == "High Confidence Research Setup" else BUCKET_WATCHLIST
    return BUCKET_BLOCKED


def build_edge_row(ticker: str, universe: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    record = _load_record(sym)

    if not record:
        return {
            "ticker": sym,
            "universe": universe,
            "status": "Data Missing",
            "bucket": BUCKET_BLOCKED,
            "setup_type": "—",
            "confluence": "—",
            "technical_structure": "missing",
            "pattern_qa": "—",
            "risk_plan_status": "missing",
            "options_status": "not loaded",
            "backtest_confidence": "requires validation",
            "journal_confidence": "no validation sample",
            "confidence_score": 0,
            "confidence_label": "Insufficient Evidence",
            "top_blocker": "board record missing",
            "next_command": f"python main.py ticker-refresh --ticker {sym} --safe",
            "sandbox_warnings": sandbox_warnings(universe, sym),
            "research_only": True,
        }

    freshness = {}
    try:
        from src.research.freshness import ticker_freshness

        freshness = ticker_freshness(sym)
    except Exception:
        pass

    confluence = load_artifact(sym, "confluence.json") or {}
    risk_plan = load_artifact(sym, "risk_plan.json") or (record or {}).get("risk_plan") or {}
    options_research = load_artifact(sym, "options_research.json") or {}
    backtest = _backtest_stats(sym, record)

    pattern_qa = {"result": "UNKNOWN"}
    try:
        from src.research.pattern_qa import run_pattern_qa

        pattern_qa = run_pattern_qa(sym)
    except Exception:
        pass

    gate = {}
    try:
        from src.research.gate_explain import explain_gate

        gate = explain_gate(sym, record=record)
    except Exception:
        gate = {"top_blocker": record.get("watch_reason") if record else "board record missing"}

    journal_stats = _journal_stats(sym)
    evidence = _evidence_completeness(record)
    confidence = compute_confidence_score(
        record,
        confluence=confluence,
        risk_plan=risk_plan,
        backtest=backtest,
        pattern_qa=pattern_qa,
        freshness=freshness,
        journal_stats=journal_stats,
        options_research=options_research,
        evidence_completeness=evidence,
    )

    raw_status = _propose_status(universe=universe, gate=gate, confidence=confidence)
    status = apply_sandbox_label_safety(sym, universe=universe, proposed_label=raw_status)
    bucket = _assign_bucket(status=status, universe=universe, confidence=confidence, gate=gate)

    top_blocker = gate.get("top_blocker") or (freshness.get("summary_status") if freshness else None)

    next_cmd = gate.get("exact_refresh_command") or f"python main.py ticker-refresh --ticker {sym} --safe"
    if bucket == BUCKET_BLOCKED:
        next_cmd = gate.get("next_action") or next_cmd

    row = {
        "ticker": sym,
        "universe": universe,
        "status": status,
        "bucket": bucket,
        "setup_type": _setup_type(record),
        "confluence": confluence.get("confluence_label") or confluence.get("confluence_score") or "—",
        "technical_structure": _technical_structure(record),
        "pattern_qa": pattern_qa.get("result") or "—",
        "risk_plan_status": risk_plan.get("risk_label") or ("missing" if not risk_plan else "present"),
        "options_status": _options_status(sym, record),
        "backtest_confidence": confidence.get("sample_size_warning")
        or backtest.get("dependability_label")
        or backtest.get("backtest_edge_label")
        or "requires validation",
        "journal_confidence": journal_stats.get("journal_confidence_label") or "no validation sample",
        "confidence_score": confidence.get("confidence_score"),
        "confidence_label": confidence.get("confidence_label"),
        "top_blocker": top_blocker or "—",
        "next_command": next_cmd,
        "sandbox_warnings": sandbox_warnings(universe, sym),
        "research_only": True,
    }
    return row


def run_edge_scan(
    *,
    universe: Optional[str] = None,
    all_universes: bool = False,
    extra_tickers: Optional[List[str]] = None,
) -> Dict[str, Any]:
    pairs = resolve_edge_scan_tickers(
        universe=universe,
        all_universes=all_universes,
        extra_tickers=extra_tickers,
    )
    rows = [build_edge_row(p["ticker"], p["universe"]) for p in pairs]
    buckets: Dict[str, List[Dict[str, Any]]] = {k: [] for k in BUCKET_LABELS}
    for row in rows:
        buckets[row["bucket"]].append(row)

    blocker_counts = Counter(
        str(r.get("top_blocker") or "unknown") for r in rows if r.get("bucket") == BUCKET_BLOCKED
    )

    return {
        "title": "Edge Scan — Universe Workflow",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "universe": universe or ("all" if all_universes else "active_trading"),
        "ticker_count": len(rows),
        "buckets": {BUCKET_LABELS[k]: buckets[k] for k in BUCKET_LABELS},
        "bucket_keys": buckets,
        "rows": rows,
        "top_blockers": [{"blocker": k, "count": v} for k, v in blocker_counts.most_common(8)],
        "research_only": True,
        "summary": _summarize(buckets),
    }


def _summarize(buckets: Dict[str, List[Dict[str, Any]]]) -> str:
    w = len(buckets.get(BUCKET_WORTH) or [])
    wl = len(buckets.get(BUCKET_WATCHLIST) or [])
    sb = len(buckets.get(BUCKET_SANDBOX) or [])
    bl = len(buckets.get(BUCKET_BLOCKED) or [])
    return (
        f"{w} worth reviewing today · {wl} waiting for confirmation · "
        f"{sb} volatility sandbox only · {bl} blocked or missing data"
    )


def format_edge_scan_console(payload: Dict[str, Any]) -> str:
    lines = [
        f"📊 {payload.get('title')}",
        payload.get("summary") or "",
        "",
    ]
    for key, label in BUCKET_LABELS.items():
        items = (payload.get("bucket_keys") or {}).get(key) or []
        lines.append(f"── {label} ({len(items)}) ──")
        if not items:
            lines.append("  (none — populate workspace or refresh tickers with missing desks)")
        for row in items[:12]:
            lines.append(
                f"  · {row.get('ticker')} [{row.get('universe')}] "
                f"{row.get('status')} · conf={row.get('confidence_score')} · "
                f"blocker={row.get('top_blocker')}"
            )
        lines.append("")
    return "\n".join(lines)


def write_edge_scan_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"edge_scan_{ts}.json"
    md_path = REPORTS / f"edge_scan_{ts}.md"
    latest = REPORTS / "edge_scan_latest.json"
    text = json.dumps(payload, indent=2, default=str)
    json_path.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")
    md_lines = [
        f"# {payload.get('title')}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Summary:** {payload.get('summary')}",
        "",
    ]
    for label, items in (payload.get("buckets") or {}).items():
        md_lines.append(f"## {label}")
        md_lines.append("")
        if not items:
            md_lines.append("_No tickers in this bucket._")
        for row in items:
            md_lines.append(
                f"- **{row.get('ticker')}** ({row.get('universe')}) — "
                f"{row.get('status')} · confidence {row.get('confidence_score')} · "
                f"blocker: {row.get('top_blocker')}"
            )
        md_lines.append("")
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "latest": str(latest)}
