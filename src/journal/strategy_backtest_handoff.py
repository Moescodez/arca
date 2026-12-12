"""Merge per-ticker backtest artifacts when pattern-accuracy lookup has no match."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
BACKTEST_CACHE = ROOT / "data" / "cache" / "backtests"

LABEL_RANK = {
    "DEPENDABLE": 5,
    "DEVELOPING": 4,
    "PROMISING": 3,
    "WEAK": 2,
    "AVOID": 1,
    "INSUFFICIENT": 0,
}


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _label_from_strategy_rules(artifact: Dict[str, Any]) -> Optional[str]:
    for rule in artifact.get("matched_rules") or []:
        text = str(rule)
        if text.startswith("backtest_"):
            return text.replace("backtest_", "", 1).upper()
    label = artifact.get("dependability_label")
    return str(label).upper() if label else None


def _win_rate_pct(artifact: Dict[str, Any]) -> Optional[float]:
    if artifact.get("historical_win_rate") is not None:
        val = float(artifact["historical_win_rate"])
        return round(val * 100.0, 2) if val <= 1.0 else round(val, 2)
    if artifact.get("historical_success_rate") is not None:
        val = float(artifact["historical_success_rate"])
        return round(val * 100.0, 2) if val <= 1.0 else round(val, 2)
    return None


def _sample_size(artifact: Dict[str, Any]) -> Optional[int]:
    for key in ("sample_size", "historical_sample_size"):
        if artifact.get(key) is not None:
            try:
                return int(artifact[key])
            except (TypeError, ValueError):
                continue
    return None


def _normalize_artifact(artifact: Dict[str, Any], source: str) -> Optional[Dict[str, Any]]:
    label = _label_from_strategy_rules(artifact) or str(artifact.get("dependability_label") or "INSUFFICIENT").upper()
    sample = _sample_size(artifact)
    if sample is None or sample <= 0:
        return None
    win_rate = _win_rate_pct(artifact)
    false_breakout = artifact.get("false_breakout_rate")
    avg_rr = artifact.get("avg_realized_rr") or artifact.get("historical_avg_realized_rr")
    return {
        "source": source,
        "dependability_label": label,
        "historical_sample_size": sample,
        "historical_win_rate": win_rate,
        "historical_false_breakout_rate": false_breakout,
        "historical_avg_realized_rr": avg_rr,
        "methodology_version": artifact.get("methodology_version"),
        "validation_status": artifact.get("validation_status", "legacy_unverified"),
        "backtest_context_note": (
            f"Backtest handoff from {source}: {label} "
            f"(n={sample}, win={win_rate if win_rate is not None else '—'}%)"
        ),
    }


def load_ticker_backtest_artifacts(ticker: str) -> List[Dict[str, Any]]:
    sym = ticker.upper().strip()
    out: List[Dict[str, Any]] = []

    cache = _read_json(BACKTEST_CACHE / f"{sym}_pattern_backtest.json")
    if cache:
        normalized = _normalize_artifact(cache, "pattern_backtest_cache")
        if normalized:
            out.append(normalized)

    try:
        from src.research.ticker_data import load_artifact

        strategy = load_artifact(sym, "strategy_backtests.json")
        if strategy:
            normalized = _normalize_artifact(strategy, "strategy_backtests.json")
            if normalized:
                out.append(normalized)
    except Exception:
        pass

    return out


def _pick_best(candidates: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not candidates:
        return None

    def sort_key(item: Dict[str, Any]) -> Tuple[bool, int, int, float]:
        label = str(item.get("dependability_label") or "INSUFFICIENT")
        sample = int(item.get("historical_sample_size") or 0)
        win = float(item.get("historical_win_rate") or 0.0)
        from src.backtest.execution import METHOD_VERSION

        return (item.get("methodology_version") == METHOD_VERSION, LABEL_RANK.get(label, 0), sample, win)

    return sorted(candidates, key=sort_key, reverse=True)[0]


def _should_apply_handoff(record: Dict[str, Any]) -> bool:
    if not record.get("backtest_context_available"):
        return True
    label = str(record.get("historical_dependability_label") or "INSUFFICIENT").upper()
    sample = record.get("historical_sample_size")
    if label in ("", "INSUFFICIENT", "NONE") or sample in (None, 0):
        return True
    if label in ("WEAK", "AVOID") and not record.get("matched_pattern_stats"):
        return True
    return False


def apply_strategy_backtest_handoff(record: Dict[str, Any]) -> Dict[str, Any]:
    """Fill scan record backtest fields from cached ticker artifacts when lookup missed."""
    ticker = str(record.get("ticker") or "").upper().strip()
    if not ticker or not _should_apply_handoff(record):
        return record

    best = _pick_best(load_ticker_backtest_artifacts(ticker))
    if not best:
        return record

    record["backtest_context_available"] = True
    record["backtest_handoff_source"] = best["source"]
    record["backtest_validation_status"] = best.get("validation_status", "legacy_unverified")
    record["historical_dependability_label"] = best["dependability_label"]
    record["dependability_label"] = best["dependability_label"]
    record["historical_sample_size"] = best["historical_sample_size"]
    if best.get("historical_win_rate") is not None:
        record["historical_win_rate"] = best["historical_win_rate"]
    if best.get("historical_false_breakout_rate") is not None:
        record["historical_false_breakout_rate"] = best["historical_false_breakout_rate"]
    if best.get("historical_avg_realized_rr") is not None:
        record["historical_avg_realized_rr"] = best["historical_avg_realized_rr"]
    record["backtest_context_note"] = best["backtest_context_note"]
    record.setdefault("backtest_context", {})
    record["backtest_context"].update(
        {
            "historical_dependability_label": best["dependability_label"],
            "historical_sample_size": best["historical_sample_size"],
            "historical_win_rate": best.get("historical_win_rate"),
            "historical_false_breakout_rate": best.get("historical_false_breakout_rate"),
            "historical_avg_realized_rr": best.get("historical_avg_realized_rr"),
            "backtest_context_note": best["backtest_context_note"],
            "handoff_source": best["source"],
        }
    )
    return record
