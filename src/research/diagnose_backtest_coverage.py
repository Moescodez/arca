"""FIX-READINESS1 — Explain backtest_INSUFFICIENT blockers."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
REQUIRED_SAMPLE = 5


def _resolve_tickers(tickers: Optional[List[str]], *, latest: bool) -> List[str]:
    if tickers:
        return [t.upper().strip() for t in tickers if t.strip()]
    if latest:
        from src.app.research_dashboard import load_latest_research_records

        records, _, _ = load_latest_research_records()
        return [str(r.get("ticker") or "").upper() for r in records if r.get("ticker")][:20]
    return []


def diagnose_ticker_backtest(ticker: str, record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    if record is None:
        from src.app.research_dashboard import load_latest_research_records

        records, _, _ = load_latest_research_records()
        record = next((r for r in records if str(r.get("ticker", "")).upper() == sym), {})

    bt = (record.get("analyst_reports") or {}).get("backtest") or {}
    patterns = record.get("patterns_detected") or record.get("pattern_names") or []
    if isinstance(patterns, dict):
        patterns = list(patterns.keys())
    pattern_name = bt.get("primary_pattern") or (patterns[0] if patterns else None)

    sample_size = bt.get("sample_size") or record.get("backtest_sample_size")
    try:
        sample_size = int(sample_size) if sample_size is not None else None
    except (TypeError, ValueError):
        sample_size = None

    label = str(
        bt.get("backtest_edge_label")
        or record.get("historical_dependability_label")
        or "INSUFFICIENT"
    )
    win_rate = bt.get("win_rate") or record.get("pattern_win_rate")
    false_breakout = bt.get("false_breakout_rate")

    why: List[str] = []
    if not pattern_name:
        why.append("No pattern detected on current scan — not a system failure.")
    if sample_size is not None and sample_size < REQUIRED_SAMPLE:
        why.append(f"Sample size {sample_size} < required {REQUIRED_SAMPLE}.")
    elif sample_size is None:
        why.append("Backtest sample size not attached to record.")
    if label.upper() == "INSUFFICIENT":
        why.append("Dependability label INSUFFICIENT — blocks Top 5 only.")

    return {
        "ticker": sym,
        "pattern_detected": pattern_name or "none",
        "backtest_sample_size": sample_size,
        "required_sample_size": REQUIRED_SAMPLE,
        "dependability_label": label,
        "win_rate": win_rate,
        "false_breakout_rate": false_breakout,
        "insufficient": label.upper() == "INSUFFICIENT",
        "why_insufficient": why,
        "refresh_command": f"python main.py refresh-pattern-backtests --tickers {sym} --safe",
        "full_cycle_command": f"python main.py full-cycle-run --tickers {sym} --safe --fast",
    }


def run_diagnose_backtest_coverage(
    tickers: Optional[List[str]] = None,
    *,
    latest: bool = False,
) -> Dict[str, Any]:
    from src.app.research_dashboard import load_latest_research_records

    syms = _resolve_tickers(tickers, latest=latest)
    records, source, _ = load_latest_research_records()
    by_ticker = {str(r.get("ticker", "")).upper(): r for r in records}
    results = [diagnose_ticker_backtest(t, by_ticker.get(t.upper())) for t in syms]
    insufficient = sum(1 for r in results if r.get("insufficient"))

    payload = {
        "title": "Backtest Coverage Diagnosis (FIX-READINESS1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": source,
        "tickers": syms,
        "insufficient_count": insufficient,
        "results": results,
        "summary": f"{insufficient}/{len(results)} tickers with INSUFFICIENT backtest label",
    }
    paths = write_diagnose_backtest_report(payload)
    payload["report_paths"] = paths
    return payload


def write_diagnose_backtest_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"diagnose_backtest_coverage_{ts}.json"
    md_path = REPORTS / f"diagnose_backtest_coverage_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [f"# {payload.get('title')}", "", payload.get("summary", ""), ""]
    for r in payload.get("results") or []:
        lines.append(f"## {r.get('ticker')}")
        lines.append(f"- Pattern: {r.get('pattern_detected')}")
        lines.append(
            f"- Sample: {r.get('backtest_sample_size')} / required {r.get('required_sample_size')}"
        )
        lines.append(f"- Label: {r.get('dependability_label')}")
        lines.append(f"- Why: {'; '.join(r.get('why_insufficient') or [])}")
        lines.append(f"- Next: `{r.get('refresh_command')}`")
        lines.append("")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
