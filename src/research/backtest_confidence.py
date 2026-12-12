"""Phase 12C — backtest confidence workflow using existing backtest engine."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.confidence_score import MIN_SAMPLE_HIGH, MIN_SAMPLE_MEDIUM
from src.research.ticker_data import load_artifact
from src.research.universe_edge import resolve_edge_scan_tickers

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def _confidence_label(sample: int, dependability: str) -> str:
    if sample < MIN_SAMPLE_MEDIUM:
        return "Insufficient sample"
    if sample < MIN_SAMPLE_HIGH:
        return "Backtest evidence weak"
    dep = str(dependability or "").upper()
    if dep in ("DEPENDABLE", "DEVELOPING", "PROMISING"):
        return "Backtest evidence available"
    return "Backtest evidence weak"


def _load_or_run_backtest(sym: str, *, period: str = "5y", safe: bool = True) -> Dict[str, Any]:
    cached = load_artifact(sym, "strategy_backtests.json")
    from src.backtest.execution import METHOD_VERSION
    if cached and cached.get("sample_size") is not None and cached.get("methodology_version") == METHOD_VERSION:
        return cached
    cache_path = ROOT / "data" / "cache" / "backtests" / f"{sym}_pattern_backtest.json"
    if cache_path.exists():
        try:
            stored = json.loads(cache_path.read_text(encoding="utf-8"))
            if stored.get("methodology_version") == METHOD_VERSION:
                return stored
        except Exception:
            pass
    try:
        from src.data.datafill.refresh_pattern_backtests import refresh_pattern_backtests_for_ticker

        return refresh_pattern_backtests_for_ticker(sym, safe=safe, period=period)
    except Exception as exc:
        return {"ticker": sym, "status": "ERROR", "error": str(exc)[:120], "sample_size": 0}


def build_backtest_confidence_row(
    ticker: str,
    universe: str,
    *,
    period: str = "5y",
    safe: bool = True,
) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    bt = _load_or_run_backtest(sym, period=period, safe=safe)
    sample = int(bt.get("sample_size") or bt.get("historical_sample_size") or 0)
    dependability = str(bt.get("dependability_label") or bt.get("backtest_edge_label") or "INSUFFICIENT")
    label = _confidence_label(sample, dependability)
    if bt.get("validation_status") != "passed":
        label = "Insufficient sample" if sample < MIN_SAMPLE_MEDIUM else "Backtest evidence weak"
    caveats: List[str] = []
    if sample < MIN_SAMPLE_MEDIUM:
        caveats.append("Insufficient sample — no promotion")
    elif sample < MIN_SAMPLE_HIGH:
        caveats.append("Requires journal validation")
    if bt.get("insufficient_sample_warning"):
        caveats.append("Observed edge requires validation")
    if bt.get("status") == "ERROR":
        caveats.append(str(bt.get("error") or "backtest error"))

    return {
        "ticker": sym,
        "universe": universe,
        "sample_size": sample,
        "win_rate": bt.get("historical_win_rate") if bt.get("historical_win_rate") is not None else bt.get("win_rate"),
        "average_return": bt.get("avg_realized_rr") or bt.get("average_return"),
        "max_drawdown": bt.get("max_drawdown"),
        "false_breakout_rate": bt.get("false_breakout_rate"),
        "expectancy": bt.get("expectancy") or bt.get("avg_realized_rr"),
        "dependability_label": dependability,
        "confidence_label": label,
        "caveats": caveats,
        "requires_journal_validation": True,
        "research_only": True,
        "validation_status": bt.get("validation_status", "legacy_unverified"),
        "validation": bt.get("validation") or {},
    }


def run_backtest_confidence(
    *,
    ticker: Optional[str] = None,
    universe: Optional[str] = None,
    all_universes: bool = False,
    period: str = "5y",
    safe: bool = True,
) -> Dict[str, Any]:
    if ticker:
        pairs = [{"ticker": ticker.upper(), "universe": universe or "active_trading"}]
    else:
        pairs = resolve_edge_scan_tickers(universe=universe, all_universes=all_universes)

    rows = [
        build_backtest_confidence_row(p["ticker"], p["universe"], period=period, safe=safe)
        for p in pairs
    ]
    available = sum(1 for r in rows if r["confidence_label"] == "Backtest evidence available")
    weak = sum(1 for r in rows if r["confidence_label"] == "Backtest evidence weak")
    insufficient = sum(1 for r in rows if r["confidence_label"] == "Insufficient sample")

    return {
        "title": "Backtest Confidence Workflow",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "universe": universe or (ticker or ("all" if all_universes else "active_trading")),
        "period": period,
        "rows": rows,
        "summary": {
            "backtest_evidence_available": available,
            "backtest_evidence_weak": weak,
            "insufficient_sample": insufficient,
        },
        "research_only": True,
    }


def format_backtest_confidence_console(payload: Dict[str, Any]) -> str:
    s = payload.get("summary") or {}
    lines = [
        f"📊 {payload.get('title')}",
        (
            f"Available: {s.get('backtest_evidence_available', 0)} · "
            f"Weak: {s.get('backtest_evidence_weak', 0)} · "
            f"Insufficient sample: {s.get('insufficient_sample', 0)}"
        ),
        "",
    ]
    for row in payload.get("rows") or []:
        lines.append(
            f"  · {row.get('ticker')} n={row.get('sample_size')} "
            f"{row.get('confidence_label')} · {row.get('dependability_label')}"
        )
        for c in row.get("caveats") or []:
            lines.append(f"      ⚠️  {c}")
    return "\n".join(lines)


def write_backtest_confidence_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"backtest_confidence_{ts}.json"
    latest = REPORTS / "backtest_confidence_latest.json"
    md_path = REPORTS / f"backtest_confidence_{ts}.md"
    text = json.dumps(payload, indent=2, default=str)
    json_path.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")
    md_lines = [
        f"# {payload.get('title')}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        "",
        "| Ticker | Sample | Label | Dependability | Caveats |",
        "|--------|--------|-------|---------------|---------|",
    ]
    for row in payload.get("rows") or []:
        md_lines.append(
            f"| {row.get('ticker')} | {row.get('sample_size')} | "
            f"{row.get('confidence_label')} | {row.get('dependability_label')} | "
            f"{'; '.join(row.get('caveats') or [])} |"
        )
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "latest": str(latest)}
