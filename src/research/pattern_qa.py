"""Phase 10 — deterministic pattern QA checks."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from src.research.chart_cache import load_patterns_by_timeframe, patterns_by_timeframe_path
from src.research.timeframes import get_timeframe_spec, normalize_timeframe


def _check_pattern(p: Dict[str, Any], bars: int) -> Tuple[List[str], List[str]]:
    errors: List[str] = []
    warns: List[str] = []
    name = p.get("pattern_name", "unknown")
    pid = p.get("pattern_id", name)

    if p.get("status") == "insufficient_data":
        warns.append(f"{pid}: insufficient data — expected")
        return errors, warns

    if bars and p.get("end_index") is not None and int(p["end_index"]) >= bars:
        errors.append(f"{pid}: end_index beyond loaded bars")
    if p.get("start_index") is not None and int(p["start_index"]) < 0:
        errors.append(f"{pid}: negative start_index")

    conf = float(p.get("confidence") or 0)
    evidence = p.get("evidence_points") or []
    if conf >= 0.7 and len(evidence) < 2:
        errors.append(f"{pid}: high confidence with weak evidence")
    if conf >= 0.8:
        errors.append(f"{pid}: confidence too high for research-only detection")

    conf_level = p.get("confirmation_level")
    inv_level = p.get("invalidation_level")
    if conf_level is None:
        errors.append(f"{pid}: missing confirmation_level")
    if inv_level is None:
        errors.append(f"{pid}: missing invalidation_level")
    if conf_level is not None and inv_level is not None:
        if conf_level == inv_level:
            errors.append(f"{pid}: confirmation equals invalidation")

    if "target" in str(p.get("reason", "")).lower() and "candidate" not in name:
        warns.append(f"{pid}: target language in reason — review wording")

    if p.get("status") == "confirmed" and float(p.get("strictness_score") or 0) < 0.6:
        errors.append(f"{pid}: confirmed status without strict criteria")

    return errors, warns


def _check_geometry(p: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    pid = p.get("pattern_id", p.get("pattern_name"))
    start = p.get("start_index")
    end = p.get("end_index")
    if start is not None and end is not None and int(start) > int(end):
        errors.append(f"{pid}: impossible geometry start > end")
    levels = p.get("price_levels") or {}
    for k, v in levels.items():
        try:
            if v is not None and float(v) <= 0:
                errors.append(f"{pid}: non-positive price level {k}")
        except (TypeError, ValueError):
            errors.append(f"{pid}: invalid price level {k}")
    return errors


def _dedupe_spam(patterns: List[Dict[str, Any]]) -> List[str]:
    warns: List[str] = []
    names: Dict[str, int] = {}
    for p in patterns:
        key = f"{p.get('pattern_name')}_{p.get('timeframe')}"
        names[key] = names.get(key, 0) + 1
    for key, count in names.items():
        if count > 3:
            warns.append(f"Possible duplicate spam: {key} x{count}")
    return warns


def run_pattern_qa(
    ticker: str,
    *,
    timeframe: Optional[str] = None,
) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    data = load_patterns_by_timeframe(sym)
    if not data:
        return {
            "ticker": sym,
            "result": "FAIL",
            "errors": ["patterns_by_timeframe.json missing — run pattern-scan first"],
            "warnings": [],
            "patterns_checked": 0,
            "artifact_path": str(patterns_by_timeframe_path(sym)),
            "research_only": True,
        }

    tf_filter = normalize_timeframe(timeframe) if timeframe else None
    all_errors: List[str] = []
    all_warns: List[str] = []
    checked = 0

    timeframes = data.get("timeframes") or {}
    if tf_filter and tf_filter in timeframes:
        scan_targets = {tf_filter: timeframes[tf_filter]}
    elif tf_filter:
        scan_targets = {}
        all_errors.append(f"Timeframe {tf_filter} not in artifact")
    else:
        scan_targets = timeframes

    for tf, block in scan_targets.items():
        spec = get_timeframe_spec(tf)
        min_bars = spec["min_bars"] if spec else 20
        bars = int(block.get("bars_scanned") or 0)
        if bars < min_bars:
            all_warns.append(f"{tf}: bars_scanned ({bars}) below min_bars ({min_bars})")

        patterns = block.get("patterns") or []
        all_warns.extend(_dedupe_spam(patterns))
        for p in patterns:
            checked += 1
            errs, warns = _check_pattern(p, bars)
            all_errors.extend(errs)
            all_warns.extend(warns)
            all_errors.extend(_check_geometry(p))

    if all_errors:
        result = "FAIL"
    elif all_warns:
        result = "PASS_WITH_WARNINGS"
    else:
        result = "PASS"

    return {
        "ticker": sym,
        "timeframe_filter": tf_filter,
        "result": result,
        "errors": all_errors,
        "warnings": all_warns,
        "patterns_checked": checked,
        "artifact_path": str(patterns_by_timeframe_path(sym)),
        "research_only": True,
    }
