"""DATAFILL1 — pattern/backtest coverage refresh."""

from __future__ import annotations

import json
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from src.data.datafill.report_utils import write_report

ROOT = Path(__file__).resolve().parents[3]
BACKTEST_CACHE = ROOT / "data" / "cache" / "backtests"

# These files define the rules, feature calculations, execution semantics, and
# validation contract of a pattern backtest.  Persist their byte hashes with
# every refreshed artifact so a prospective experiment cannot silently keep the
# same strategy identity after implementation code changes.
STRATEGY_IMPLEMENTATION_PATHS = (
    "src/data/datafill/refresh_pattern_backtests.py",
    "src/backtest/pattern_backtester.py",
    "src/backtest/execution.py",
    "src/backtest/evidence_validation.py",
    "src/backtest/rr_sanity.py",
    "src/processors/indicators.py",
    "src/processors/patterns.py",
    "configs/settings.py",
    "requirements.txt",
)


def strategy_implementation_hashes(*, root: Path = ROOT) -> Dict[str, str]:
    """Return byte-level SHA-256 hashes for the frozen strategy dependency set.

    Missing dependencies are an integrity error rather than a reason to emit a
    partial manifest marked complete.
    """
    hashes: Dict[str, str] = {}
    for relative in STRATEGY_IMPLEMENTATION_PATHS:
        path = (root / relative).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            raise FileNotFoundError(f"strategy implementation dependency missing: {relative}")
        hashes[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def _write_backtest_cache(ticker: str, payload: Dict[str, Any]) -> str:
    BACKTEST_CACHE.mkdir(parents=True, exist_ok=True)
    path = BACKTEST_CACHE / f"{ticker.upper()}_pattern_backtest.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return str(path)


def refresh_pattern_backtests_for_ticker(ticker: str, *, safe: bool = True, period: str = "5y") -> Dict[str, Any]:
    sym = ticker.upper().strip()
    result: Dict[str, Any] = {
        "ticker": sym,
        "dependability_label": "INSUFFICIENT",
        "insufficient_sample_warning": True,
    }
    try:
        from src.backtest.pattern_backtester import (
            PatternBacktestConfig,
            PatternBacktestEngine,
            summarize_pattern_accuracy,
            write_pattern_reports,
        )

        config = PatternBacktestConfig(tickers=[sym], timeframes=["1d"], period=period, lookback_bars=200)
        engine = PatternBacktestEngine()
        trades, missing = engine.run(config)
        report = summarize_pattern_accuracy(trades, config, missing_data=missing)
        result["missing_data"] = list(missing)
        result["status"] = "UNAVAILABLE" if missing else "OK"
        from src.backtest.evidence_validation import validate_pattern_evidence, trade_metrics
        from src.backtest.execution import METHOD_VERSION

        valid = [t for t in trades if t.valid_for_summary]
        frame = getattr(engine, "frames", {}).get(f"{sym}:1d")
        metrics = trade_metrics(valid)
        validation = validate_pattern_evidence(valid, frame, config) if frame is not None else {
            "validation_status": "missing_data_provenance", "promotion_eligible": False,
            "dependability_label": "INSUFFICIENT", "windows": {},
        }
        implementation_hashes = strategy_implementation_hashes()
        validation["implementation_hashes"] = implementation_hashes
        validation["implementation_hashes_complete"] = True
        validation["implementation_manifest_version"] = "pattern_strategy_sources_v1"
        result.update({"methodology_version": METHOD_VERSION,
                       "sample_size": len(valid), "historical_sample_size": len(valid),
                       "raw_sample_size": len(trades), "invalid_sample_size": len(trades)-len(valid),
                       "historical_win_rate": metrics["win_rate"],
                       "avg_realized_rr": metrics["expectancy_r"], "expectancy": metrics["expectancy_r"],
                       "false_breakout_rate": report.false_breakout_rate,
                       "max_drawdown": metrics["closed_trade_drawdown_pct"],
                       "drawdown_basis": "closed_trades_only",
                       "validation": validation, "validation_status": validation["validation_status"],
                       "dependability_label": validation["dependability_label"],
                       "insufficient_sample_warning": not validation["promotion_eligible"],
                       "asset_scope": "underlying_stock_etf_only",
                       "data_provenance": getattr(engine, "data_provenance", {})})
        if frame is not None:
            frozen_csv = frame.to_csv(float_format="%.17g")
            checksum = hashlib.sha256(frozen_csv.encode()).hexdigest()
            input_dir = ROOT / "reports" / "backtests" / sym / "inputs"
            input_dir.mkdir(parents=True, exist_ok=True)
            input_path = input_dir / f"{checksum}.csv"
            if not input_path.exists():
                input_path.write_text(frozen_csv, encoding="utf-8")
            result["input_snapshot"] = {"path": str(input_path), "sha256": checksum,
                                        "index_timezone": str(frame.index.tz) if frame.index.tz is not None else None,
                                        "data_hash_scheme": "canonical_utc_csv_10g_v1",
                                        "read_csv_float_precision": "round_trip"}
        if safe:
            try:
                result["report_paths"] = write_pattern_reports(trades, report, output_dir=str(ROOT / "reports" / "backtests" / sym))
            except Exception:
                pass
    except Exception as exc:
        result["status"] = "ERROR"
        result["error"] = str(exc)[:120]
    result["fetched_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    if result.get("status") in ("ERROR", "UNAVAILABLE"):
        BACKTEST_CACHE.mkdir(parents=True, exist_ok=True)
        result["cache_preserved"] = (BACKTEST_CACHE / f"{sym}_pattern_backtest.json").exists()
        attempt = BACKTEST_CACHE / f"{sym}_pattern_backtest_attempt.json"
        attempt.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
        result["attempt_path"] = str(attempt)
    else:
        result["cache_path"] = _write_backtest_cache(sym, result)
        from src.research.ticker_data import save_artifact
        result["canonical_path"] = str(save_artifact(sym, "strategy_backtests.json", dict(result)))
    return result


def refresh_pattern_backtests(tickers: List[str], *, safe: bool = True, period: str = "5y") -> Dict[str, Any]:
    rows = []
    for t in tickers:
        try:
            rows.append(refresh_pattern_backtests_for_ticker(t, safe=safe, period=period))
        except Exception as exc:
            rows.append({"ticker": t.upper(), "status": "ERROR", "error": str(exc)[:120]})
    return {
        "title": "Pattern Backtest Refresh (DATAFILL1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": rows,
        "summary": f"{sum(1 for r in rows if not r.get('insufficient_sample_warning', True))} tickers with usable samples",
    }


def write_pattern_backtest_report(payload: Dict[str, Any]) -> Dict[str, str]:
    md = [f"# {payload.get('title')}", "", f"**Generated:** {payload.get('generated_at')}", ""]
    for r in payload.get("tickers") or []:
        md.append(
            f"- **{r.get('ticker')}** | label={r.get('dependability_label', 'INSUFFICIENT')} | "
            f"sample={r.get('sample_size', r.get('historical_sample_size', '—'))}"
        )
    return write_report("pattern_backtest_refresh", payload, md_lines=md)
