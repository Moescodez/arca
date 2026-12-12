"""Phase 10 — rules-only and optional LLM chart/pattern review."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.ai.provider_registry import is_llm_enabled
from src.research.chart_cache import (
    chart_status_summary,
    load_patterns_by_timeframe,
    load_technicals_by_timeframe,
    patterns_by_timeframe_path,
    technicals_by_timeframe_path,
)
from src.research.pattern_qa import run_pattern_qa


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _forbidden(text: str) -> bool:
    bad = ("buy now", "sell now", "trade now", "must enter", "guaranteed profit")
    low = text.lower()
    return any(b in low for b in bad)


def review_chart_rules_only(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    tech = load_technicals_by_timeframe(sym) or {}
    pat = load_patterns_by_timeframe(sym) or {}
    qa = run_pattern_qa(sym)
    chart = chart_status_summary(sym)

    strongest = tech.get("strongest_timeframe")
    missing_tfs = [r["timeframe"] for r in chart.get("timeframes", []) if r.get("status") == "missing"]
    pattern_count = pat.get("pattern_count", 0)

    lines = [
        f"Chart review for {sym} (rules-only, research-only).",
        f"Strongest technical timeframe: {strongest or 'unknown — refresh technicals'}",
        f"Pattern QA: {qa.get('result')} ({qa.get('patterns_checked')} patterns checked)",
        f"Patterns detected: {pattern_count}",
    ]
    if missing_tfs:
        lines.append(f"Missing chart data: {', '.join(missing_tfs[:5])}")
    if qa.get("errors"):
        lines.append("QA errors: " + "; ".join(qa["errors"][:3]))
    if qa.get("warnings"):
        lines.append("QA warnings: " + "; ".join(qa["warnings"][:3]))

    suggested = [
        f"python main.py chart-refresh --ticker {sym} --timeframe 1D",
        f"python main.py technicals-refresh --ticker {sym} --all-timeframes",
        f"python main.py pattern-scan --ticker {sym} --timeframe 1D",
        f"python main.py pattern-qa --ticker {sym}",
    ]

    summary = "\n".join(lines)
    if _forbidden(summary):
        summary = summary.replace("buy", "structure-up").replace("sell", "structure-down")

    return {
        "ticker": sym,
        "mode": "rules_only",
        "summary": summary,
        "strongest_timeframe": strongest,
        "pattern_qa_result": qa.get("result"),
        "pattern_count": pattern_count,
        "missing_timeframes": missing_tfs,
        "citations": [
            str(technicals_by_timeframe_path(sym)),
            str(patterns_by_timeframe_path(sym)),
        ],
        "suggested_commands": suggested,
        "manual_review_required": True,
        "research_only": True,
        "generated_at": _now(),
    }


def review_chart_llm(ticker: str) -> Dict[str, Any]:
    if not is_llm_enabled():
        return {
            "ticker": ticker.upper(),
            "mode": "llm",
            "summary": "LLM_DISABLED_RULES_ONLY_AVAILABLE",
            "suggested_commands": [
                "python main.py ai-status",
                f"python main.py ai-chart-review --ticker {ticker.upper()} --mode rules-only",
            ],
            "manual_review_required": True,
            "research_only": True,
        }

    base = review_chart_rules_only(ticker)
    # LLM polish would go here via src.ai.pipeline — keep rules-only payload as guardrailed input
    base["mode"] = "llm"
    base["summary"] = base["summary"] + "\n\n[LLM polish skipped in safe implementation — validated deterministic summary above.]"
    return base


def run_chart_loop(
    ticker: str,
    *,
    mode: str = "rules-only",
    max_iterations: int = 1,
    safe: bool = True,
    timeframes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    from src.research.chart_timeframe_loader import refresh_timeframes
    from src.research.pattern_engine import scan_patterns
    from src.research.technicals_by_timeframe import refresh_technicals

    sym = ticker.upper().strip()
    max_iter = min(max(1, max_iterations), 3)
    tfs = timeframes or ["1D"]
    history: List[Dict[str, Any]] = []
    final_qa = None

    for i in range(max_iter):
        refresh_timeframes(sym, tfs, safe=safe)
        refresh_technicals(sym, timeframe=tfs[0] if len(tfs) == 1 else None, all_timeframes=len(tfs) > 1, safe=safe)
        scan_patterns(sym, timeframe=tfs[0] if len(tfs) == 1 else None, all_timeframes=len(tfs) > 1, safe=safe)
        final_qa = run_pattern_qa(sym, timeframe=tfs[0] if len(tfs) == 1 else None)
        review = review_chart_rules_only(sym) if mode != "llm" else review_chart_llm(sym)
        history.append({"iteration": i + 1, "qa_result": final_qa.get("result"), "review_summary": review.get("summary")})
        if final_qa.get("result") == "PASS":
            break

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    report_dir = Path(__file__).resolve().parents[2] / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    md_path = report_dir / f"chart_loop_{sym}_{ts}.md"
    json_path = report_dir / f"chart_loop_{sym}_{ts}.json"

    payload = {
        "ticker": sym,
        "iterations_run": len(history),
        "max_iterations": max_iter,
        "final_qa": final_qa,
        "history": history,
        "mode": mode,
        "research_only": True,
        "generated_at": _now(),
    }

    import json

    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    md_path.write_text(
        f"# Chart loop — {sym}\n\n"
        f"- Iterations: {len(history)}/{max_iter}\n"
        f"- Final QA: {final_qa.get('result') if final_qa else 'unknown'}\n\n"
        + "\n".join(f"## Iteration {h['iteration']}\n{h['review_summary']}\n" for h in history),
        encoding="utf-8",
    )
    payload["report_md"] = str(md_path)
    payload["report_json"] = str(json_path)
    return payload
