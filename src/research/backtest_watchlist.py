"""
Batch pattern/strategy backtest for watchlist universes — research-only, 8GB-safe.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.ticker_data import load_universes_config, resolve_universe_tickers

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def resolve_backtest_tickers(
    *,
    universe_keys: Optional[List[str]] = None,
    extra_tickers: Optional[List[str]] = None,
) -> List[str]:
    """Merge tickers from custom_watchlist + optional universe keys (deduped)."""
    keys = list(universe_keys or [])
    if "custom_watchlist" not in keys:
        keys.insert(0, "custom_watchlist")

    seen: set[str] = set()
    ordered: List[str] = []
    for key in keys:
        for sym in resolve_universe_tickers(key):
            u = str(sym).upper().strip()
            if u and u not in seen:
                seen.add(u)
                ordered.append(u)
    for sym in extra_tickers or []:
        u = str(sym).upper().strip()
        if u and u not in seen:
            seen.add(u)
            ordered.append(u)
    return ordered


def _batch_config() -> Dict[str, Any]:
    cfg = load_universes_config()
    return cfg.get("batching") or {}


def run_backtest_watchlist(
    *,
    universe_keys: Optional[List[str]] = None,
    extra_tickers: Optional[List[str]] = None,
    safe: bool = True,
    period: str = "5y",
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Run pattern backtest + strategy match for each watchlist ticker.
    Skips tickers with bad data gracefully; never fabricates results.
    """
    from src.app.ticker_terminal import load_ticker_record
    from src.data.datafill.refresh_pattern_backtests import refresh_pattern_backtests_for_ticker
    from src.research.strategy_match_engine import evaluate_strategy_match

    tickers = resolve_backtest_tickers(universe_keys=universe_keys, extra_tickers=extra_tickers)
    batch_cfg = _batch_config()
    max_safe = int(batch_cfg.get("max_tickers_per_safe_scan") or 25)
    if safe and len(tickers) > max_safe:
        tickers = tickers[:max_safe]
    if limit:
        tickers = tickers[:limit]

    batch_size = int(batch_cfg.get("default_batch_size") or 5)
    delay = float(batch_cfg.get("delay_seconds_between_batches") or 1.5)

    rows: List[Dict[str, Any]] = []
    total = len(tickers)
    ok_count = 0
    skip_count = 0
    error_count = 0

    for i, sym in enumerate(tickers):
        row: Dict[str, Any] = {
            "ticker": sym,
            "progress": f"{i + 1}/{total}",
        }
        try:
            rec = load_ticker_record(sym)
            if not rec:
                row["status"] = "skipped"
                row["reason"] = "no_board_record"
                skip_count += 1
                rows.append(row)
                continue

            if str(rec.get("data_status") or "") in ("BAD_DATA", "MISSING_DATA"):
                row["status"] = "skipped"
                row["reason"] = f"data_status_{rec.get('data_status')}"
                skip_count += 1
                rows.append(row)
                continue

            bt = refresh_pattern_backtests_for_ticker(sym, safe=safe, period=period)
            rec = load_ticker_record(sym) or rec
            match = evaluate_strategy_match(rec)
            row["status"] = "error" if bt.get("status") == "ERROR" else "unavailable" if bt.get("status") == "UNAVAILABLE" else "ok"
            row["pattern_backtest"] = {
                "dependability_label": bt.get("dependability_label"),
                "sample_size": bt.get("sample_size") if bt.get("sample_size") is not None else bt.get("historical_sample_size"),
                "insufficient_sample_warning": bt.get("insufficient_sample_warning"),
                "avg_realized_rr": bt.get("avg_realized_rr"),
                "false_breakout_rate": bt.get("false_breakout_rate"),
                "validation_status": bt.get("validation_status"),
                "validation": bt.get("validation"),
            }
            if bt.get("status") == "ERROR":
                row["pattern_backtest"]["error"] = bt.get("error")
            row["strategy_match"] = {
                "score": match.get("strategy_match_score"),
                "confidence": match.get("strategy_confidence"),
                "matched": (match.get("matched_rules") or [])[:6],
                "failed": (match.get("failed_rules") or [])[:6],
            }
            if row["status"] == "ok":
                ok_count += 1
            elif row["status"] == "error":
                error_count += 1
            else:
                skip_count += 1
        except Exception as exc:
            row["status"] = "error"
            row["error"] = str(exc)[:160]
            error_count += 1

        rows.append(row)
        if safe and (i + 1) % batch_size == 0 and i + 1 < total:
            time.sleep(delay)

    payload: Dict[str, Any] = {
        "title": "Watchlist Pattern & Strategy Backtest",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "universe_keys": universe_keys or ["custom_watchlist"],
        "safe_mode": safe,
        "period": period,
        "tickers_requested": total,
        "ok_count": ok_count,
        "skipped_count": skip_count,
        "error_count": error_count,
        "results": rows,
        "summary": (
            f"{ok_count}/{total} tickers backtested · "
            f"{skip_count} skipped · {error_count} errors"
        ),
        "refresh_command": "python main.py backtest-watchlist --safe",
        "research_only": True,
    }
    return payload


def write_backtest_watchlist_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"backtest_watchlist_{ts}.json"
    latest = REPORTS / "backtest_watchlist_latest.json"
    md_path = REPORTS / f"backtest_watchlist_{ts}.md"

    text = json.dumps(payload, indent=2, default=str)
    json_path.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")

    md_lines = [
        f"# {payload.get('title')}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Summary:** {payload.get('summary')}",
        "",
        "| Ticker | Status | Backtest | Sample | Strategy |",
        "|--------|--------|----------|--------|----------|",
    ]
    for r in payload.get("results") or []:
        bt = r.get("pattern_backtest") or {}
        sm = r.get("strategy_match") or {}
        md_lines.append(
            f"| {r.get('ticker')} | {r.get('status')} | "
            f"{bt.get('dependability_label', '—')} | {bt.get('sample_size', '—')} | "
            f"{sm.get('confidence', '—')} ({sm.get('score', '—')}) |"
        )
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "latest": str(latest)}


def format_backtest_watchlist_console(payload: Dict[str, Any]) -> str:
    lines = [
        f"📊 {payload.get('title')}",
        payload.get("summary") or "",
        "",
    ]
    for r in payload.get("results") or []:
        mark = "✅" if r.get("status") == "ok" else "⏭️" if r.get("status") == "skipped" else "❌"
        bt = r.get("pattern_backtest") or {}
        sm = r.get("strategy_match") or {}
        detail = ""
        if r.get("status") == "ok":
            detail = (
                f"backtest={bt.get('dependability_label')} n={bt.get('sample_size')} · "
                f"strategy={sm.get('confidence')} ({sm.get('score')})"
            )
        elif r.get("reason"):
            detail = r["reason"]
        elif r.get("error"):
            detail = r["error"]
        lines.append(f"  {mark} {r.get('ticker')}: {detail}")
    paths = payload.get("report_paths") or {}
    if paths.get("latest"):
        lines.append(f"\n📄 Latest: {paths['latest']}")
    return "\n".join(lines)
