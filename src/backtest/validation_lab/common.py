"""
Professional validation lab — shared utilities (no lookahead, horizons, regimes).
"""

from __future__ import annotations

import json
import hashlib
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
REPORTS = ROOT / "reports"

DEFAULT_HORIZONS = [1, 3, 5, 10, 20, 60]
MIN_ROBUST_SAMPLES = 30
MIN_DEVELOPING_SAMPLES = 15
MIN_VALIDATED_EDGE_SAMPLES = 30
MIN_ROBUST_EDGE_SAMPLES = 60
MIN_SOURCE_CONFIDENCE_SCORE = 40.0

RESEARCH_BOARD_SCHEMA_VERSION = "research_board_backtest_v2"
WALK_FORWARD_SCHEMA_VERSION = "validation_lab_walk_forward_v2"
STRATEGY_CONTRACT_ID = "research_board_rules_costed_v2"

# Hash the executable evidence path itself as well as feature, classification,
# cost, and point-in-time dependencies. Reading this file's bytes does not
# create a recursive hash: the digest is emitted only into reports, never back
# into source.
VALIDATION_STRATEGY_DEPENDENCY_PATHS = (
    "src/backtest/validation_lab/common.py",
    "src/backtest/validation_lab/research_board_backtest.py",
    "src/backtest/validation_lab/walk_forward.py",
    "src/backtest/validation_lab/edge_discovery.py",
    "src/backtest/transaction_costs.py",
    "src/processors/indicators.py",
    "src/processors/patterns.py",
    "src/scoring/rules_grader.py",
    "src/journal/records.py",
    "src/data/point_in_time_fundamentals.py",
    "src/data/multi_source_market_data.py",
    "src/data_fetchers/price_verification.py",
    "src/scoring/phase_classifier.py",
)

RobustnessLabel = Literal[
    "insufficient",
    "developing",
    "promising",
    "validated",
    "robust",
    "overfit",
    "unstable",
]

EdgeLabel = Literal[
    "insufficient evidence",
    "candidate edge",
    "developing edge",
    "validated edge",
    "robust edge",
]


@dataclass
class ValidationLabConfig:
    tickers: List[str]
    period: str = "6mo"
    start: Optional[str] = None
    end: Optional[str] = None
    horizons: List[int] = field(default_factory=lambda: list(DEFAULT_HORIZONS))
    timeframes: List[str] = field(default_factory=lambda: ["1d"])
    fast: bool = False
    skip_news: bool = True
    max_samples: Optional[int] = None
    step_bars: int = 5


def parse_horizons(raw: Optional[List[str]]) -> List[int]:
    if not raw:
        return list(DEFAULT_HORIZONS)
    out: List[int] = []
    for item in raw:
        item = item.strip().lower().replace("d", "")
        try:
            out.append(int(item))
        except ValueError:
            continue
    return out or list(DEFAULT_HORIZONS)


def find_latest_report(prefix: str) -> Optional[Path]:
    if not REPORTS.exists():
        return None
    files = sorted(REPORTS.glob(f"{prefix}_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def canonical_payload_sha256(payload: Mapping[str, Any]) -> str:
    """Hash a JSON evidence payload using one deterministic representation."""
    encoded = json.dumps(
        dict(payload),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validation_strategy_identity_hash(*, root: Path = ROOT) -> str:
    """Return the frozen identity for the validation-lab strategy contract."""
    resolved_root = root.resolve()
    implementation_hashes: Dict[str, str] = {}
    for relative in VALIDATION_STRATEGY_DEPENDENCY_PATHS:
        path = (resolved_root / relative).resolve()
        if not path.is_relative_to(resolved_root) or not path.is_file():
            raise FileNotFoundError(
                f"validation strategy dependency missing: {relative}"
            )
        implementation_hashes[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return canonical_payload_sha256(
        {
            "backtest_schema_version": RESEARCH_BOARD_SCHEMA_VERSION,
            "walk_forward_schema_version": WALK_FORWARD_SCHEMA_VERSION,
            "strategy_contract_id": STRATEGY_CONTRACT_ID,
            "implementation_hashes": implementation_hashes,
        }
    )


def validation_subject_hash(config: Any) -> str:
    """Hash the stable validation cohort while excluding fold/run controls."""

    def value(name: str, default: Any) -> Any:
        if isinstance(config, Mapping):
            return config.get(name, default)
        return getattr(config, name, default)

    tickers = sorted(
        {
            str(ticker).strip().upper()
            for ticker in (value("tickers", []) or [])
            if str(ticker).strip()
        }
    )
    horizons = sorted(
        {
            int(horizon)
            for horizon in (value("horizons", []) or [])
            if isinstance(horizon, int) and not isinstance(horizon, bool) and horizon > 0
        }
    )
    timeframes = sorted(
        {
            str(timeframe).strip().lower()
            for timeframe in (value("timeframes", []) or [])
            if str(timeframe).strip()
        }
    )
    payload = {
        "strategy_contract_id": STRATEGY_CONTRACT_ID,
        "tickers": tickers,
        "horizons": horizons,
        "timeframes": timeframes,
        "period": str(value("period", "")).strip().lower(),
        "skip_news": value("skip_news", None)
        if isinstance(value("skip_news", None), bool)
        else None,
    }
    return canonical_payload_sha256(payload)


def _aware_datetime(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _positive_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) > 0
    )


def validate_walk_forward_receipt(
    backtest: Mapping[str, Any] | None,
    walk_forward: Mapping[str, Any] | None,
    *,
    now: datetime | None = None,
) -> Dict[str, Any]:
    """Verify that walk-forward evidence is current and bound to ``backtest``.

    This is intentionally stricter than accepting a ``validation_gate`` boolean.
    Unknown schemas, a stale strategy identity, a malformed receipt hash, gross-only
    metrics, overlapping forward labels, and non-positive validation evidence all
    fail closed.
    """
    failures: List[str] = []
    if not isinstance(backtest, Mapping):
        failures.append("backtest_missing")
        backtest = {}
    if not isinstance(walk_forward, Mapping):
        failures.append("walk_forward_receipt_missing")
        walk_forward = {}

    backtest_schema = backtest.get("schema_version")
    if backtest_schema != RESEARCH_BOARD_SCHEMA_VERSION:
        failures.append("backtest_schema_unknown_or_legacy")
    if walk_forward.get("schema_version") != WALK_FORWARD_SCHEMA_VERSION:
        failures.append("walk_forward_schema_unknown_or_legacy")
    if walk_forward.get("backtest_schema_version") != RESEARCH_BOARD_SCHEMA_VERSION:
        failures.append("walk_forward_backtest_schema_mismatch")

    backtest_contract = backtest.get("strategy_contract_id")
    walk_forward_contract = walk_forward.get("strategy_contract_id")
    if (
        backtest_contract != STRATEGY_CONTRACT_ID
        or walk_forward_contract != STRATEGY_CONTRACT_ID
        or backtest_contract != walk_forward_contract
    ):
        failures.append("strategy_contract_mismatch")

    backtest_identity = backtest.get("strategy_identity_hash")
    walk_forward_identity = walk_forward.get("strategy_identity_hash")
    try:
        current_strategy_identity = validation_strategy_identity_hash()
    except (OSError, TypeError, ValueError):
        current_strategy_identity = None
    identity_valid = bool(
        isinstance(backtest_identity, str)
        and re.fullmatch(r"[0-9a-f]{64}", backtest_identity)
        and backtest_identity == walk_forward_identity
        and backtest_identity == current_strategy_identity
    )
    if not identity_valid:
        failures.append("strategy_identity_mismatch")

    backtest_subject = backtest.get("validation_subject_hash")
    walk_forward_subject = walk_forward.get("validation_subject_hash")
    subject_valid = bool(
        isinstance(backtest_subject, str)
        and re.fullmatch(r"[0-9a-f]{64}", backtest_subject)
        and backtest_subject == walk_forward_subject
    )
    if not subject_valid:
        failures.append("validation_subject_mismatch")

    report_receipt_hash = backtest.get("report_receipt_hash")
    report_receipt_payload = dict(backtest)
    report_receipt_payload.pop("report_receipt_hash", None)
    try:
        observed_report_receipt_hash = canonical_payload_sha256(report_receipt_payload)
    except (TypeError, ValueError):
        observed_report_receipt_hash = None
    report_receipt_valid = bool(
        isinstance(report_receipt_hash, str)
        and re.fullmatch(r"[0-9a-f]{64}", report_receipt_hash)
        and report_receipt_hash == observed_report_receipt_hash
    )
    if not report_receipt_valid:
        failures.append("backtest_report_receipt_hash_invalid")

    receipt_hash = walk_forward.get("receipt_hash")
    receipt_payload = dict(walk_forward)
    receipt_payload.pop("receipt_hash", None)
    try:
        observed_receipt_hash = canonical_payload_sha256(receipt_payload)
    except (TypeError, ValueError):
        observed_receipt_hash = None
    if not (
        isinstance(receipt_hash, str)
        and re.fullmatch(r"[0-9a-f]{64}", receipt_hash)
        and receipt_hash == observed_receipt_hash
    ):
        failures.append("walk_forward_receipt_hash_invalid")

    backtest_generated = _aware_datetime(backtest.get("generated_at"))
    walk_forward_generated = _aware_datetime(walk_forward.get("generated_at"))
    evaluated_at = now or datetime.now(timezone.utc)
    if evaluated_at.tzinfo is None or evaluated_at.utcoffset() is None:
        evaluated_at = evaluated_at.replace(tzinfo=timezone.utc)
    else:
        evaluated_at = evaluated_at.astimezone(timezone.utc)
    if backtest_generated is None:
        failures.append("backtest_generated_at_invalid")
    if walk_forward_generated is None:
        failures.append("walk_forward_generated_at_invalid")
    elif walk_forward_generated > evaluated_at:
        failures.append("walk_forward_future_dated")
    if (
        backtest_generated is not None
        and walk_forward_generated is not None
        and walk_forward_generated < backtest_generated
    ):
        failures.append("walk_forward_older_than_backtest")

    gate = walk_forward.get("validation_gate")
    if not isinstance(gate, Mapping) or gate.get("passed") is not True:
        failures.append("walk_forward_validation_gate_failed")
        gate = {}
    elif gate.get("failure_reasons") not in (None, []):
        failures.append("walk_forward_validation_gate_contradictory")
    if walk_forward.get("validation_status") != "complete":
        failures.append("walk_forward_validation_incomplete")
    if walk_forward.get("promotion_allowed") is not False:
        failures.append("walk_forward_research_only_flag_invalid")
    if gate.get("requires_positive_costed_validation_and_oos_return") is not True:
        failures.append("walk_forward_costed_return_policy_unverified")
    if gate.get("requires_positive_validation_and_oos_ci95_lower_bound") is not True:
        failures.append("walk_forward_ci_policy_unverified")

    for key in ("validation_performance", "out_of_sample_performance"):
        if not _positive_finite_number(walk_forward.get(key)):
            failures.append(f"{key}_not_positive_costed")

    windows = walk_forward.get("windows")
    windows = windows if isinstance(windows, Mapping) else {}
    for fold in ("train", "validation", "out_of_sample"):
        row = windows.get(fold)
        row = row if isinstance(row, Mapping) else {}
        fold_sample_count = row.get("sample_count")
        costed_sample_count = row.get("costed_return_sample_count")
        if not (
            isinstance(fold_sample_count, int)
            and not isinstance(fold_sample_count, bool)
            and fold_sample_count > 0
            and isinstance(costed_sample_count, int)
            and not isinstance(costed_sample_count, bool)
            and costed_sample_count == fold_sample_count
        ):
            failures.append(f"{fold}_costed_sample_coverage_incomplete")

    for fold, performance_key in (
        ("validation", "validation_performance"),
        ("out_of_sample", "out_of_sample_performance"),
    ):
        row = windows.get(fold)
        row = row if isinstance(row, Mapping) else {}
        fold_average = row.get("avg_forward_return")
        published_average = walk_forward.get(performance_key)
        if not (
            _positive_finite_number(fold_average)
            and _positive_finite_number(published_average)
            and math.isclose(
                float(fold_average),
                float(published_average),
                rel_tol=0,
                abs_tol=1e-9,
            )
        ):
            failures.append(f"{fold}_costed_performance_mismatch")
        interval = row.get("net_return_ci95")
        valid_interval = bool(
            isinstance(interval, (list, tuple))
            and len(interval) == 2
            and _positive_finite_number(interval[0])
            and isinstance(interval[1], (int, float))
            and not isinstance(interval[1], bool)
            and math.isfinite(float(interval[1]))
            and float(interval[1]) >= float(interval[0])
        )
        if not valid_interval:
            failures.append(f"{fold}_costed_ci_invalid_or_nonpositive")

    max_horizon = gate.get("maximum_forward_horizon_bars")
    sample_step = gate.get("effective_sample_step_bars")
    observed_counts = gate.get("observed_fold_samples")
    observed_counts = observed_counts if isinstance(observed_counts, Mapping) else {}
    observed_total = gate.get("observed_total_samples")
    minimum_total = gate.get("minimum_total_samples")
    minimum_oos = gate.get("minimum_out_of_sample_samples")
    fold_counts_valid = bool(
        all(
            isinstance(observed_counts.get(fold), int)
            and not isinstance(observed_counts.get(fold), bool)
            and observed_counts[fold] > 0
            and observed_counts[fold]
            == (windows.get(fold) or {}).get("sample_count")
            for fold in ("train", "validation", "out_of_sample")
        )
        and isinstance(observed_total, int)
        and not isinstance(observed_total, bool)
        and observed_total
        == sum(observed_counts[fold] for fold in ("train", "validation", "out_of_sample"))
        and isinstance(minimum_total, int)
        and not isinstance(minimum_total, bool)
        and observed_total >= minimum_total > 0
        and isinstance(minimum_oos, int)
        and not isinstance(minimum_oos, bool)
        and observed_counts.get("out_of_sample", 0) >= minimum_oos > 0
    )
    if not fold_counts_valid:
        failures.append("walk_forward_fold_sample_contract_invalid")
    non_overlapping = bool(
        gate.get("forward_labels_non_overlapping") is True
        and _positive_finite_number(max_horizon)
        and _positive_finite_number(sample_step)
        and float(sample_step) >= float(max_horizon)
    )
    if not non_overlapping:
        failures.append("forward_labels_overlap_or_unverified")

    failures = list(dict.fromkeys(failures))
    return {
        "valid": not failures,
        "failure_reasons": failures,
        "schema_version": walk_forward.get("schema_version"),
        "receipt_hash": receipt_hash if isinstance(receipt_hash, str) else None,
        "receipt_hash_verified": receipt_hash == observed_receipt_hash,
        "strategy_contract_id": walk_forward_contract,
        "strategy_identity_hash": walk_forward_identity,
        "backtest_identity_matches": identity_valid,
        "validation_subject_hash": walk_forward_subject,
        "validation_subject_matches": subject_valid,
        "backtest_report_receipt_hash": report_receipt_hash,
        "backtest_report_receipt_verified": report_receipt_valid,
        "generated_at": walk_forward.get("generated_at"),
        "validation_performance": walk_forward.get("validation_performance"),
        "out_of_sample_performance": walk_forward.get("out_of_sample_performance"),
        "forward_labels_non_overlapping": non_overlapping,
    }


def load_latest_backtest() -> Optional[Dict[str, Any]]:
    path = find_latest_report("research_board_backtest")
    if not path:
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def timestamp_slug() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def sample_size_label(n: int) -> RobustnessLabel:
    if n < 5:
        return "insufficient"
    if n < MIN_DEVELOPING_SAMPLES:
        return "developing"
    if n < MIN_ROBUST_SAMPLES:
        return "promising"
    return "validated"


def edge_label(
    n: int,
    *,
    outlier_flag: bool = False,
    median_agrees: bool = True,
    net_expectancy: Optional[float] = None,
    validation_evidence_passed: bool = False,
) -> EdgeLabel:
    if n < 5:
        return "insufficient evidence"
    if outlier_flag or not median_agrees:
        return "candidate edge"
    if n < MIN_VALIDATED_EDGE_SAMPLES:
        return "developing edge"
    if not _positive_finite_number(net_expectancy) or not validation_evidence_passed:
        return "candidate edge"
    if n < MIN_ROBUST_EDGE_SAMPLES:
        return "validated edge"
    return "robust edge"


def detect_regime(indicators, *, vix: Optional[float] = None) -> Dict[str, str]:
    """Point-in-time regime tags from indicator snapshot."""
    price = float(getattr(indicators, "price", 0) or 1)
    atr = float(getattr(indicators, "atr", 0) or 0)
    atr_pct = (atr / price * 100) if price else 0
    trend = str(getattr(indicators, "trend", "neutral"))
    market_regime = "bullish" if "bull" in trend else "bearish" if "bear" in trend else "neutral"
    vol_regime = "high_volatility" if atr_pct >= 2.5 else "low_volatility"
    return {
        "market_regime": market_regime,
        "volatility_regime": vol_regime,
        "volume_regime": str(getattr(indicators, "volume_regime", "normal")),
    }


def compute_forward_metrics(
    df: pd.DataFrame,
    entry_idx: int,
    entry_price: float,
    bias: str,
    horizons: Sequence[int],
) -> Dict[str, Any]:
    """Forward outcomes using only bars AFTER entry_idx (no lookahead at entry)."""
    direction = 1.0 if bias != "short" else -1.0
    metrics: Dict[str, Any] = {}
    n = len(df)
    for h in horizons:
        exit_idx = entry_idx + h
        if exit_idx >= n:
            metrics[f"return_{h}d"] = None
            metrics[f"win_{h}d"] = None
            continue
        window = df.iloc[entry_idx + 1 : exit_idx + 1]
        if window.empty:
            metrics[f"return_{h}d"] = None
            metrics[f"win_{h}d"] = None
            continue
        exit_price = float(window["Close"].iloc[-1])
        ret = (exit_price - entry_price) / entry_price * 100.0 * direction
        highs = window["High"].astype(float)
        lows = window["Low"].astype(float)
        mfe = float((highs.max() - entry_price) / entry_price * 100.0 * direction)
        mae = float((entry_price - lows.min()) / entry_price * 100.0 * direction)
        if bias == "short":
            mfe = float((entry_price - lows.min()) / entry_price * 100.0)
            mae = float((highs.max() - entry_price) / entry_price * 100.0)
        metrics[f"return_{h}d"] = round(ret, 3)
        metrics[f"win_{h}d"] = ret > 0
        metrics[f"mfe_{h}d"] = round(mfe, 3)
        metrics[f"mae_{h}d"] = round(mae, 3)
    return metrics


def aggregate_dimension(
    samples: List[Dict[str, Any]],
    dimension: str,
    horizon: int = 5,
) -> List[Dict[str, Any]]:
    """Aggregate forward returns by a classification dimension."""
    key = f"return_{horizon}d"
    groups: Dict[str, List[float]] = {}
    for s in samples:
        val = s.get(dimension) or "unknown"
        ret = s.get(key)
        if ret is None:
            continue
        groups.setdefault(str(val), []).append(float(ret))
    rows = []
    for label, returns in sorted(groups.items()):
        if not returns:
            continue
        arr = np.array(returns)
        rows.append(
            {
                "dimension": dimension,
                "label": label,
                "count": len(returns),
                "avg_return": round(float(arr.mean()), 3),
                "median_return": round(float(np.median(arr)), 3),
                "win_rate": round(float((arr > 0).mean()) * 100, 1),
                "robustness": sample_size_label(len(returns)),
            }
        )
    return rows


def outlier_check(returns: List[float]) -> bool:
    if len(returns) < 3:
        return False
    arr = np.array(returns)
    med = float(np.median(arr))
    avg = float(arr.mean())
    return abs(avg - med) > max(2.0, abs(med) * 0.5)


def map_research_classification(record: Dict[str, Any]) -> str:
    tier = record.get("opportunity_tier") or "unknown"
    grade = record.get("setup_label") or "No Trade"
    mapping = {
        "Trade-Ready Opportunities": "Trade-Ready Research Candidate",
        "Watchlist Candidates": "Watchlist Research Candidate",
        "Blocked But Interesting": "Blocked — Manual Review",
        "Options Ideas To Monitor": "Options Research Monitor",
        "Avoid / Weak Setups": "Avoid / Poor Evidence",
    }
    base = mapping.get(tier, tier)
    if grade == "No Trade" and "Avoid" not in base:
        return "Weak Evidence — No Trade Grade"
    return base


_FORBIDDEN = ("buy now", "sell now", "take this trade", "guaranteed profit")


def assert_research_wording(text: str) -> None:
    low = text.lower()
    for w in _FORBIDDEN:
        if w in low:
            raise ValueError(f"Forbidden wording in validation output: {w}")
