"""Deterministic reliability gate for research strategies.

This module is deliberately pure: it reads no files, calls no data providers, and
places no orders.  Callers provide a snapshot of development, validation,
holdout, friction, regime, stability, and paper-trading evidence.  Missing or
malformed evidence fails closed.

``EVAL_READY`` means only that the supplied research packet is complete enough
to put in front of a human for an evaluation-account decision.  It never means
that live trading, an evaluation account, or capital allocation is authorized.

Expected evidence shape (aliases documented in the normalizers are accepted)::

    {
        "partitions": {
            "development": {
                "start_date": "2023-01-01",
                "end_date": "2023-06-30",
                "start_bar_index": 0,
                "end_bar_index": 99,
                "data_sha256": "<unique SHA-256>",
                "sample_size": 80,
                "net_expectancy_r": 0.24,
                "expectancy_ci95": [0.08, 0.40],
            },
            "validation": {...},
            "holdout": {...},
        },
        "costs": {
            "modeled": True,
            "slippage_stress_tested": True,
            "stress_slippage_bps_per_side": 25,
            "stress_net_expectancy_r": 0.09,
            "short_costs_complete": True,
        },
        "methodology": {
            "chronological_split": True,
            "no_future_leakage": True,
            "rules_frozen_before_holdout": True,
            "independent_holdout": True,
            "experiment_id": "experiment-001",
            "strategy_version": "strategy-v1",
            "split_manifest_sha256": "<SHA-256>",
            "preregistered_at": "2023-06-30",
            "purge_bars": 5,
            "max_label_horizon_bars": 5,
            "shadow_validation_policy_version": "shadow-policy-v1",
            "shadow_validation_manifest_sha256": "<SHA-256>",
            "shadow_validation_preregistered_at": "2024-07-01",
            "shadow_degradation_tolerance_pct": 25.0,
        },
        "regimes": {
            "results": [
                {"regime": "bull", "sample_size": 25, "net_expectancy_r": 0.2},
                ...
            ]
        },
        "risk": {"max_drawdown_pct": 12.5},
        "stability": {
            "score": 0.82,
            "positive_windows": 8,
            "total_windows": 10,
            "max_degradation_pct": 18.0,
        },
        "shadow_trading": {
            "start_date": "2024-08-01",
            "end_date": "2024-11-01",
            "calendar_days": 92,
            "trading_sessions": 65,
            "observation_count": 55,
            "net_expectancy_r": 0.11,
            "max_drawdown_pct": 8.0,
            "operational_completeness": 0.98,
            "profit_factor": 1.35,
            "calibration_passed": True,
            "prospective": True,
            "immutable_ledger": True,
            "decisions_timestamped_before_entry": True,
            "strategy_frozen": True,
            "strategy_version": "strategy-v1",
            "ledger_sha256": "<SHA-256>",
            "override_count": 0,
        },
        "paper_trading": {
            "start_date": "2026-01-01",
            "end_date": "2026-05-15",
            "calendar_days": 134,
            "trading_sessions": 95,
            "trade_count": 80,
            "net_expectancy_r": 0.12,
            "max_drawdown_pct": 7.0,
            "prospective": True,
            "immutable_ledger": True,
            "decisions_timestamped_before_entry": True,
            "strategy_frozen": True,
            "strategy_version": "strategy-v1",
            "ledger_sha256": "<64 lowercase hexadecimal characters>",
            "override_count": 0,
            "profit_factor": 1.4,
            "risk_breach_count": 0,
            "ledger_agreement": 0.98,
            "max_pnl_concentration_pct": 32.0,
            "independent_reviewer_approved": True,
            "kill_switch_rehearsal_passed": True,
            "outage_procedure_passed": True,
        },
    }

The caller must also supply an explicit trusted ``as_of`` date to prevent
future-dated or stale prospective evidence from passing.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


STATUS_NOT_READY = "NOT_READY"
STATUS_PAPER_ONLY = "PAPER_ONLY"
STATUS_EVAL_READY = "EVAL_READY"

PARTITIONS = ("development", "validation", "holdout")

_CANONICAL_FLOORS = {
    "development_samples": 60,
    "validation_samples": 40,
    "holdout_samples": 30,
    "confidence_level": 0.95,
    "min_ci_lower_bound_r": 0.0,
    "min_stress_slippage_bps_per_side": 25.0,
    "min_samples_per_regime": 15,
    "min_stability_score": 0.70,
    "min_positive_window_ratio": 0.67,
    "min_stability_windows": 5,
    "min_shadow_calendar_days": 84,
    "min_shadow_trading_sessions": 60,
    "min_shadow_observations": 50,
    "min_shadow_operational_completeness": 0.95,
    "min_shadow_profit_factor": 1.20,
    "min_paper_calendar_days": 120,
    "min_paper_trading_sessions": 90,
    "min_paper_trades": 75,
    "min_paper_profit_factor": 1.25,
    "min_paper_ledger_agreement": 0.95,
}
_CANONICAL_CEILINGS = {
    "max_drawdown_pct": 20.0,
    "max_degradation_pct": 35.0,
    "max_shadow_drawdown_pct": 10.0,
    "max_shadow_degradation_pct": 25.0,
    "max_paper_drawdown_pct": 8.0,
    "max_paper_pnl_concentration_pct": 40.0,
    "max_prospective_staleness_days": 7,
}
_CANONICAL_REGIMES = ("bull", "bear", "sideways", "high_volatility")


@dataclass(frozen=True)
class ReliabilityThresholds:
    """Versioned default policy for the research reliability gate.

    These are minimum evidence requirements, not profitability promises.  A
    caller may supply a stricter policy but should persist it with the result so
    that later evaluations remain reproducible.
    """

    policy_version: str = "reliability_gate_v1"
    development_samples: int = _CANONICAL_FLOORS["development_samples"]
    validation_samples: int = _CANONICAL_FLOORS["validation_samples"]
    holdout_samples: int = _CANONICAL_FLOORS["holdout_samples"]
    confidence_level: float = _CANONICAL_FLOORS["confidence_level"]
    min_ci_lower_bound_r: float = _CANONICAL_FLOORS["min_ci_lower_bound_r"]
    min_stress_slippage_bps_per_side: float = _CANONICAL_FLOORS[
        "min_stress_slippage_bps_per_side"
    ]
    max_drawdown_pct: float = _CANONICAL_CEILINGS["max_drawdown_pct"]
    required_regimes: Tuple[str, ...] = _CANONICAL_REGIMES
    min_samples_per_regime: int = _CANONICAL_FLOORS["min_samples_per_regime"]
    min_stability_score: float = _CANONICAL_FLOORS["min_stability_score"]
    min_positive_window_ratio: float = _CANONICAL_FLOORS["min_positive_window_ratio"]
    min_stability_windows: int = _CANONICAL_FLOORS["min_stability_windows"]
    max_degradation_pct: float = _CANONICAL_CEILINGS["max_degradation_pct"]
    min_shadow_calendar_days: int = _CANONICAL_FLOORS["min_shadow_calendar_days"]
    min_shadow_trading_sessions: int = _CANONICAL_FLOORS["min_shadow_trading_sessions"]
    min_shadow_observations: int = _CANONICAL_FLOORS["min_shadow_observations"]
    min_shadow_operational_completeness: float = _CANONICAL_FLOORS[
        "min_shadow_operational_completeness"
    ]
    min_shadow_profit_factor: float = _CANONICAL_FLOORS["min_shadow_profit_factor"]
    max_shadow_drawdown_pct: float = _CANONICAL_CEILINGS["max_shadow_drawdown_pct"]
    max_shadow_degradation_pct: float = _CANONICAL_CEILINGS[
        "max_shadow_degradation_pct"
    ]
    min_paper_calendar_days: int = _CANONICAL_FLOORS["min_paper_calendar_days"]
    min_paper_trading_sessions: int = _CANONICAL_FLOORS["min_paper_trading_sessions"]
    min_paper_trades: int = _CANONICAL_FLOORS["min_paper_trades"]
    min_paper_profit_factor: float = _CANONICAL_FLOORS["min_paper_profit_factor"]
    min_paper_ledger_agreement: float = _CANONICAL_FLOORS["min_paper_ledger_agreement"]
    max_paper_drawdown_pct: float = _CANONICAL_CEILINGS["max_paper_drawdown_pct"]
    max_paper_pnl_concentration_pct: float = _CANONICAL_CEILINGS[
        "max_paper_pnl_concentration_pct"
    ]
    max_prospective_staleness_days: int = _CANONICAL_CEILINGS[
        "max_prospective_staleness_days"
    ]

    def __post_init__(self) -> None:
        positive_ints = (
            "development_samples",
            "validation_samples",
            "holdout_samples",
            "min_samples_per_regime",
            "min_stability_windows",
            "min_shadow_calendar_days",
            "min_shadow_trading_sessions",
            "min_shadow_observations",
            "min_paper_calendar_days",
            "min_paper_trading_sessions",
            "min_paper_trades",
        )
        for name in positive_ints:
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        unit_interval = (
            "confidence_level",
            "min_stability_score",
            "min_positive_window_ratio",
            "min_shadow_operational_completeness",
            "min_paper_ledger_agreement",
        )
        for name in unit_interval:
            value = getattr(self, name)
            if not 0 < value <= 1:
                raise ValueError(f"{name} must be in (0, 1]")
        if (
            self.max_drawdown_pct <= 0
            or self.max_shadow_drawdown_pct <= 0
            or self.max_shadow_degradation_pct < 0
            or self.max_paper_drawdown_pct <= 0
            or self.max_degradation_pct < 0
            or self.max_paper_pnl_concentration_pct <= 0
            or self.max_prospective_staleness_days < 0
        ):
            raise ValueError("drawdown/degradation thresholds must be non-negative")
        if self.min_stress_slippage_bps_per_side <= 0:
            raise ValueError("min_stress_slippage_bps_per_side must be positive")
        if self.min_ci_lower_bound_r < 0:
            raise ValueError("min_ci_lower_bound_r cannot permit an interval below zero")
        if not self.required_regimes:
            raise ValueError("required_regimes cannot be empty")
        normalised_regimes = [name.strip().lower() for name in self.required_regimes]
        if any(not name for name in normalised_regimes) or len(set(normalised_regimes)) != len(
            normalised_regimes
        ):
            raise ValueError("required_regimes must contain unique, non-empty names")
        if not set(_CANONICAL_REGIMES).issubset(normalised_regimes):
            raise ValueError("required_regimes cannot omit a canonical regime")

        for name, floor in _CANONICAL_FLOORS.items():
            if getattr(self, name) < floor:
                raise ValueError(f"{name} cannot be weaker than the canonical floor {floor}")
        for name, ceiling in _CANONICAL_CEILINGS.items():
            if getattr(self, name) > ceiling:
                raise ValueError(f"{name} cannot be weaker than the canonical ceiling {ceiling}")


def _number(value: Any) -> Optional[float]:
    """Return a finite float while rejecting booleans and non-numeric values."""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result or result in (float("inf"), float("-inf")):
        return None
    return result


def _first(mapping: Mapping[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _normalise_ci(row: Mapping[str, Any]) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    raw = _first(row, ("expectancy_ci95", "confidence_interval", "expectancy_ci"))
    level = _number(_first(row, ("confidence_level", "ci_level")))
    if isinstance(raw, Mapping):
        low = _number(_first(raw, ("lower", "low", "lower_bound")))
        high = _number(_first(raw, ("upper", "high", "upper_bound")))
        level = level or _number(_first(raw, ("confidence_level", "level")))
    elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)) and len(raw) == 2:
        low, high = _number(raw[0]), _number(raw[1])
    else:
        low, high = None, None
    if level is None and "expectancy_ci95" in row:
        level = 0.95
    return low, high, level


def _normalise_partitions(evidence: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    raw = _mapping(evidence.get("partitions") or evidence.get("windows"))
    out: Dict[str, Dict[str, Any]] = {}
    for name in PARTITIONS:
        row = _mapping(raw.get(name))
        ci_low, ci_high, confidence = _normalise_ci(row)
        data_hash = str(_first(row, ("data_sha256", "data_hash")) or "").strip().lower()
        out[name] = {
            "start_date": _first(row, ("start_date", "start")),
            "end_date": _first(row, ("end_date", "end")),
            "start_bar_index": _whole_nonnegative(
                _first(row, ("start_bar_index", "start_index"))
            ),
            "end_bar_index": _whole_nonnegative(
                _first(row, ("end_bar_index", "end_index"))
            ),
            "data_sha256": data_hash if re.fullmatch(r"[0-9a-f]{64}", data_hash) else None,
            "sample_size": _number(_first(row, ("sample_size", "trades", "count"))),
            "net_expectancy_r": _number(
                _first(row, ("net_expectancy_r", "expectancy_r", "net_expectancy", "expectancy"))
            ),
            "ci_lower_r": ci_low,
            "ci_upper_r": ci_high,
            "confidence_level": confidence,
        }
    return out


def _normalise_costs(evidence: Mapping[str, Any]) -> Dict[str, Any]:
    costs = _mapping(evidence.get("costs"))
    if costs:
        return {
            "modeled": costs.get("modeled") is True or costs.get("cost_model_applied") is True,
            "slippage_stress_tested": costs.get("slippage_stress_tested") is True,
            "stress_slippage_bps_per_side": _number(
                _first(costs, ("stress_slippage_bps_per_side", "stress_slippage_bps", "slippage_bps_per_side"))
            ),
            "stress_net_expectancy_r": _number(
                _first(costs, ("stress_net_expectancy_r", "stress_expectancy_r", "net_expectancy_r"))
            ),
            "short_costs_complete": costs.get("short_costs_complete") is True,
        }

    # Native output of src.backtest.evidence_validation.validate_pattern_evidence.
    checks = _mapping(evidence.get("checks"))
    sensitivity = evidence.get("cost_sensitivity")
    rows = [row for row in sensitivity or [] if isinstance(row, Mapping)]
    rows = [
        {
            "bps": _number(row.get("cost_bps_per_side")),
            "expectancy": _number(_first(row, ("net_expectancy_r", "expectancy_r"))),
        }
        for row in rows
    ]
    rows = [row for row in rows if row["bps"] is not None]
    stressed = max(rows, key=lambda row: row["bps"], default={})
    return {
        "modeled": any((row.get("bps") or 0) > 0 for row in rows),
        "slippage_stress_tested": len({row.get("bps") for row in rows}) >= 2,
        "stress_slippage_bps_per_side": stressed.get("bps"),
        "stress_net_expectancy_r": stressed.get("expectancy"),
        "short_costs_complete": checks.get("short_costs_complete") is True,
    }


def _normalise_regimes(
    evidence: Mapping[str, Any],
) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    regimes = _mapping(evidence.get("regimes") or evidence.get("regime_coverage"))
    results = regimes.get("results")
    out: Dict[str, Dict[str, Any]] = {}
    duplicates: List[str] = []
    if isinstance(results, Sequence) and not isinstance(results, (str, bytes)):
        for raw in results:
            row = _mapping(raw)
            name = str(_first(row, ("regime", "name", "label")) or "").strip().lower()
            if not name:
                continue
            if name in out:
                duplicates.append(name)
                continue
            exclusion_hash = str(row.get("exclusion_manifest_sha256") or "").strip().lower()
            out[name] = {
                "sample_size": _number(_first(row, ("sample_size", "count", "trades"))),
                "net_expectancy_r": _number(
                    _first(row, ("net_expectancy_r", "expectancy_r", "net_expectancy", "expectancy"))
                ),
                "preregistered_exclusion": row.get("preregistered_exclusion") is True,
                "no_exposure_verified": row.get("no_exposure_verified") is True,
                "actual_trade_count": _whole_nonnegative(row.get("actual_trade_count")),
                "exclusion_manifest_sha256": (
                    exclusion_hash if re.fullmatch(r"[0-9a-f]{64}", exclusion_hash) else None
                ),
                "exclusion_policy_version": str(row.get("exclusion_policy_version") or "").strip()
                or None,
                "exclusion_preregistered_at": row.get("exclusion_preregistered_at"),
                "strategy_version": str(row.get("strategy_version") or "").strip() or None,
            }
        return out, sorted(set(duplicates))

    counts = _mapping(regimes.get("sample_counts") or regimes.get("counts"))
    expectancy = _mapping(regimes.get("expectancy_by_regime") or regimes.get("performance"))
    for name in set(counts) | set(expectancy):
        metric = expectancy.get(name)
        if isinstance(metric, Mapping):
            metric = _first(metric, ("net_expectancy_r", "expectancy_r", "expectancy"))
        out[str(name).strip().lower()] = {
            "sample_size": _number(counts.get(name)),
            "net_expectancy_r": _number(metric),
            "preregistered_exclusion": False,
            "no_exposure_verified": False,
            "actual_trade_count": None,
            "exclusion_manifest_sha256": None,
            "exclusion_policy_version": None,
            "exclusion_preregistered_at": None,
            "strategy_version": None,
        }
    return out, []


def _normalise_drawdown(evidence: Mapping[str, Any], partitions: Mapping[str, Mapping[str, Any]]) -> Optional[float]:
    risk = _mapping(evidence.get("risk"))
    overall = _mapping(evidence.get("overall"))
    values: List[float] = []
    for source in (risk, overall):
        value = _number(
            _first(source, ("max_drawdown_pct", "closed_trade_drawdown_pct", "drawdown_pct"))
        )
        if value is not None:
            values.append(abs(value))
    raw = _mapping(evidence.get("partitions") or evidence.get("windows"))
    for name in partitions:
        value = _number(
            _first(
                _mapping(raw.get(name)),
                ("max_drawdown_pct", "closed_trade_drawdown_pct", "drawdown_pct"),
            )
        )
        if value is not None:
            values.append(abs(value))
    return max(values) if values else None


def _normalise_methodology(evidence: Mapping[str, Any]) -> Dict[str, Any]:
    methodology = _mapping(evidence.get("methodology"))

    def flag(*keys: str) -> bool:
        value = _first(methodology, keys)
        if value is None:
            value = _first(evidence, keys)
        return value is True

    manifest_hash = str(
        _first(methodology, ("split_manifest_sha256", "split_manifest_hash")) or ""
    ).strip().lower()
    return {
        "chronological_split": flag("chronological_split", "chronological_partitions"),
        "no_future_leakage": flag("no_future_leakage", "no_lookahead"),
        "rules_frozen_before_holdout": flag("rules_frozen_before_holdout", "frozen_rules"),
        "independent_holdout": flag("independent_holdout", "holdout_untouched"),
        "experiment_id": str(methodology.get("experiment_id") or "").strip() or None,
        "strategy_version": str(methodology.get("strategy_version") or "").strip() or None,
        "split_manifest_sha256": (
            manifest_hash if re.fullmatch(r"[0-9a-f]{64}", manifest_hash) else None
        ),
        "preregistered_at": methodology.get("preregistered_at"),
        "purge_bars": _whole_nonnegative(methodology.get("purge_bars")),
        "max_label_horizon_bars": _whole_nonnegative(
            _first(methodology, ("max_label_horizon_bars", "max_hold_bars"))
        ),
        "shadow_validation_policy_version": str(
            methodology.get("shadow_validation_policy_version") or ""
        ).strip()
        or None,
        "shadow_validation_manifest_sha256": (
            str(methodology.get("shadow_validation_manifest_sha256") or "").strip().lower()
            if re.fullmatch(
                r"[0-9a-f]{64}",
                str(methodology.get("shadow_validation_manifest_sha256") or "").strip().lower(),
            )
            else None
        ),
        "shadow_validation_preregistered_at": methodology.get(
            "shadow_validation_preregistered_at"
        ),
        "shadow_degradation_tolerance_pct": _number(
            methodology.get("shadow_degradation_tolerance_pct")
        ),
    }


def _whole_nonnegative(value: Any) -> Optional[int]:
    number = _number(value)
    if number is None or number < 0 or not number.is_integer():
        return None
    return int(number)


def _normalise_stability(evidence: Mapping[str, Any]) -> Dict[str, Optional[float]]:
    stability = _mapping(evidence.get("stability"))
    folds_raw = stability.get("folds")
    folds: List[float] = []
    if isinstance(folds_raw, Sequence) and not isinstance(folds_raw, (str, bytes)):
        for raw in folds_raw:
            if isinstance(raw, Mapping):
                value = _number(_first(raw, ("net_expectancy_r", "expectancy_r", "expectancy")))
            else:
                value = _number(raw)
            if value is not None:
                folds.append(value)

    positive = _whole_nonnegative(stability.get("positive_windows"))
    total = _whole_nonnegative(stability.get("total_windows"))
    if folds:
        positive, total = sum(value > 0 for value in folds), len(folds)
    valid_counts = (
        positive is not None
        and total is not None
        and total > 0
        and 0 <= positive <= total
    )
    ratio = positive / total if valid_counts else None
    score = _number(_first(stability, ("score", "stability_score", "consistency_score")))
    if score is not None and 1 < score <= 100:
        score /= 100.0
    if score is not None and not 0 <= score <= 1:
        score = None
    return {
        "score": score,
        "positive_window_ratio": ratio,
        "max_degradation_pct": _number(
            _first(stability, ("max_degradation_pct", "oos_degradation_pct", "degradation_pct"))
        ),
        "positive_windows": positive,
        "total_windows": total,
    }


def _parse_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _normalise_paper(evidence: Mapping[str, Any]) -> Dict[str, Any]:
    paper = _mapping(evidence.get("paper_trading") or evidence.get("paper"))
    integrity = _mapping(paper.get("integrity"))

    def flag(key: str) -> bool:
        value = integrity.get(key) if key in integrity else paper.get(key)
        return value is True

    def integrity_field(*keys: str) -> Any:
        value = _first(integrity, keys)
        return _first(paper, keys) if value is None else value

    start = _parse_date(_first(paper, ("start_date", "started_at")))
    end = _parse_date(_first(paper, ("end_date", "as_of", "ended_at")))
    derived_days = (end - start).days if start and end and end > start else None
    claimed_days = _whole_nonnegative(_first(paper, ("calendar_days", "duration_days")))
    strategy_version = str(integrity_field("strategy_version", "frozen_strategy_version") or "").strip()
    ledger_hash = str(integrity_field("ledger_sha256", "ledger_hash") or "").strip()
    override_count = _whole_nonnegative(integrity_field("override_count", "gate_override_count"))
    drawdown = _number(_first(paper, ("max_drawdown_pct", "drawdown_pct")))
    return {
        "start_date": start.isoformat() if start else None,
        "end_date": end.isoformat() if end else None,
        "calendar_days": derived_days,
        "claimed_calendar_days": claimed_days,
        "duration_matches_dates": derived_days is not None and claimed_days == derived_days,
        "trading_sessions": _whole_nonnegative(
            _first(paper, ("trading_sessions", "sessions"))
        ),
        "trade_count": _whole_nonnegative(
            _first(paper, ("trade_count", "trades", "sample_size"))
        ),
        "net_expectancy_r": _number(
            _first(paper, ("net_expectancy_r", "expectancy_r", "net_expectancy", "expectancy"))
        ),
        "max_drawdown_pct": abs(drawdown) if drawdown is not None else None,
        "prospective": flag("prospective"),
        "immutable_ledger": flag("immutable_ledger"),
        "decisions_timestamped_before_entry": flag("decisions_timestamped_before_entry"),
        "strategy_frozen": flag("strategy_frozen"),
        "strategy_version": strategy_version or None,
        "ledger_sha256": (
            ledger_hash.lower() if re.fullmatch(r"[0-9a-fA-F]{64}", ledger_hash) else None
        ),
        "override_count": override_count,
        "profit_factor": _number(paper.get("profit_factor")),
        "risk_breach_count": _whole_nonnegative(paper.get("risk_breach_count")),
        "ledger_agreement": _number(paper.get("ledger_agreement")),
        "max_pnl_concentration_pct": _number(paper.get("max_pnl_concentration_pct")),
        "independent_reviewer_approved": paper.get("independent_reviewer_approved") is True,
        "kill_switch_rehearsal_passed": paper.get("kill_switch_rehearsal_passed") is True,
        "outage_procedure_passed": paper.get("outage_procedure_passed") is True,
    }


def _normalise_shadow(evidence: Mapping[str, Any]) -> Dict[str, Any]:
    raw = _mapping(evidence.get("shadow_trading") or evidence.get("shadow_research"))
    proxy = dict(raw)
    proxy["trade_count"] = _first(raw, ("observation_count", "closed_observations", "trade_count"))
    base = _normalise_paper({"paper_trading": proxy})
    base["observation_count"] = base.pop("trade_count")
    base["operational_completeness"] = _number(raw.get("operational_completeness"))
    base["calibration_passed"] = raw.get("calibration_passed") is True
    return base


def _gate(
    key: str,
    passed: bool,
    *,
    observed: Any,
    required: str,
    failure_reason: str,
    phase: str = "research",
) -> Dict[str, Any]:
    return {
        "key": key,
        "passed": bool(passed),
        "phase": phase,
        "observed": observed,
        "required": required,
        "reason": "passed" if passed else failure_reason,
    }


def evaluate_reliability(
    evidence: Mapping[str, Any],
    *,
    as_of: Any,
    thresholds: Optional[ReliabilityThresholds] = None,
) -> Dict[str, Any]:
    """Evaluate a supplied research packet and fail closed on missing evidence.

    Status semantics:

    * ``NOT_READY`` — at least one historical/statistical evidence gate failed.
    * ``PAPER_ONLY`` — historical evidence passed, but prospective paper evidence
      has not met its duration, sample, expectancy, or drawdown gates.
    * ``EVAL_READY`` — evidence is complete enough for *human review* of a
      possible evaluation account.  It is never an authorization.
    """
    if not isinstance(evidence, Mapping):
        raise TypeError("evidence must be a mapping")
    as_of_date = _parse_date(as_of)
    if as_of_date is None:
        raise ValueError("as_of must be an explicit valid date or datetime")
    policy = thresholds or ReliabilityThresholds()
    partitions = _normalise_partitions(evidence)
    methodology = _normalise_methodology(evidence)
    costs = _normalise_costs(evidence)
    regimes, duplicate_regimes = _normalise_regimes(evidence)
    max_drawdown = _normalise_drawdown(evidence, partitions)
    stability = _normalise_stability(evidence)
    shadow = _normalise_shadow(evidence)
    paper = _normalise_paper(evidence)
    gates: List[Dict[str, Any]] = []

    partition_dates = {
        name: (
            _parse_date(row.get("start_date")),
            _parse_date(row.get("end_date")),
        )
        for name, row in partitions.items()
    }
    dates_valid = all(
        start is not None and end is not None and start <= end
        for start, end in partition_dates.values()
    )
    chronological = bool(
        dates_valid
        and partition_dates["development"][1] < partition_dates["validation"][0]
        and partition_dates["validation"][1] < partition_dates["holdout"][0]
    )
    historical_not_future = bool(
        dates_valid and all(end <= as_of_date for _, end in partition_dates.values())
    )
    partition_indices = {
        name: (row.get("start_bar_index"), row.get("end_bar_index"))
        for name, row in partitions.items()
    }
    indices_valid = all(
        start is not None and end is not None and start <= end
        for start, end in partition_indices.values()
    )
    purge_bars = methodology.get("purge_bars")
    max_label_horizon = methodology.get("max_label_horizon_bars")
    purge_verified = bool(
        indices_valid
        and purge_bars
        and max_label_horizon
        and purge_bars >= max_label_horizon
        and partition_indices["validation"][0] - partition_indices["development"][1] - 1
        >= max_label_horizon
        and partition_indices["holdout"][0] - partition_indices["validation"][1] - 1
        >= max_label_horizon
    )
    partition_hashes = [row.get("data_sha256") for row in partitions.values()]
    unique_partition_hashes = all(partition_hashes) and len(set(partition_hashes)) == len(PARTITIONS)
    preregistered = _parse_date(methodology.get("preregistered_at"))
    preregistration_valid = bool(
        preregistered
        and partition_dates["validation"][0]
        and preregistered <= partition_dates["validation"][0]
    )
    methodology_pass = bool(
        methodology["chronological_split"]
        and methodology["no_future_leakage"]
        and methodology["rules_frozen_before_holdout"]
        and methodology["independent_holdout"]
        and methodology["experiment_id"]
        and methodology["strategy_version"]
        and methodology["split_manifest_sha256"]
        and methodology["purge_bars"]
        and methodology["purge_bars"] > 0
        and methodology["max_label_horizon_bars"]
        and methodology["max_label_horizon_bars"] > 0
        and chronological
        and historical_not_future
        and purge_verified
        and unique_partition_hashes
        and preregistration_valid
    )
    methodology_observed = {
        **methodology,
        "partition_dates_valid_and_nonoverlapping": chronological,
        "historical_partitions_not_future_dated": historical_not_future,
        "purge_bar_gaps_verified": purge_verified,
        "partition_hashes_unique": unique_partition_hashes,
        "preregistration_precedes_validation": preregistration_valid,
    }
    gates.append(
        _gate(
            "methodology_integrity",
            methodology_pass,
            observed=methodology_observed,
            required=(
                "identified experiment and strategy, hashed unique non-overlapping chronological "
                "partitions no later than as-of, bar-index-verified purge, no future leakage, "
                "preregistration before validation, frozen rules, and untouched holdout"
            ),
            failure_reason="development/validation/holdout methodology is incomplete or not independent",
        )
    )

    minimums = {
        "development": policy.development_samples,
        "validation": policy.validation_samples,
        "holdout": policy.holdout_samples,
    }
    for name in PARTITIONS:
        row = partitions[name]
        sample = row["sample_size"]
        minimum = minimums[name]
        gates.append(
            _gate(
                f"{name}_sample_size",
                sample is not None and sample >= minimum,
                observed=sample,
                required=f">= {minimum}",
                failure_reason=f"{name} sample is missing or below {minimum}",
            )
        )
        expectancy = row["net_expectancy_r"]
        gates.append(
            _gate(
                f"{name}_net_expectancy",
                expectancy is not None and expectancy > 0,
                observed=expectancy,
                required="> 0 R after modeled costs",
                failure_reason=f"{name} net expectancy is missing or not positive",
            )
        )
        low, high, level = row["ci_lower_r"], row["ci_upper_r"], row["confidence_level"]
        valid_interval = (
            low is not None
            and high is not None
            and low < high
            and expectancy is not None
            and low <= expectancy <= high
            and level is not None
            and level >= policy.confidence_level
            and level <= 1
        )
        ci_pass = valid_interval and low > policy.min_ci_lower_bound_r
        gates.append(
            _gate(
                f"{name}_confidence_interval",
                ci_pass,
                observed={"lower_r": low, "upper_r": high, "confidence_level": level},
                required=(
                    f">= {policy.confidence_level:.0%} interval with lower bound "
                    f"> {policy.min_ci_lower_bound_r:g} R"
                ),
                failure_reason=(
                    f"{name} confidence interval is missing, malformed, below the required confidence, "
                    "or crosses zero"
                ),
            )
        )

    costs_pass = (
        costs["modeled"]
        and costs["slippage_stress_tested"]
        and costs["stress_slippage_bps_per_side"] is not None
        and costs["stress_slippage_bps_per_side"] >= policy.min_stress_slippage_bps_per_side
        and costs["stress_net_expectancy_r"] is not None
        and costs["stress_net_expectancy_r"] > 0
    )
    gates.append(
        _gate(
            "cost_and_slippage_stress",
            costs_pass,
            observed=costs,
            required=(
                f"cost model plus >= {policy.min_stress_slippage_bps_per_side:g} bps/side stress "
                "with positive net expectancy"
            ),
            failure_reason="cost/slippage evidence is incomplete or the edge does not survive stress",
        )
    )

    gates.append(
        _gate(
            "short_cost_completeness",
            costs["short_costs_complete"] is True,
            observed=costs["short_costs_complete"],
            required="complete short borrow, dividend, and locate-cost evidence",
            failure_reason=(
                "short borrow/dividend/locate costs are missing or incomplete"
            ),
        )
    )

    gates.append(
        _gate(
            "regime_unique_labels",
            not duplicate_regimes,
            observed=duplicate_regimes,
            required="one unambiguous evidence row per normalized regime label",
            failure_reason="duplicate regime evidence rows conflict or hide adverse evidence",
        )
    )

    validation_start = partition_dates["validation"][0]
    for name in policy.required_regimes:
        key = name.strip().lower()
        row = regimes.get(key, {})
        sample = _number(row.get("sample_size"))
        expectancy = _number(row.get("net_expectancy_r"))
        exclusion_date = _parse_date(row.get("exclusion_preregistered_at"))
        excluded = (
            row.get("preregistered_exclusion") is True
            and row.get("no_exposure_verified") is True
            and row.get("actual_trade_count") == 0
            and bool(row.get("exclusion_manifest_sha256"))
            and bool(row.get("exclusion_policy_version"))
            and row.get("strategy_version") == methodology.get("strategy_version")
            and exclusion_date is not None
            and validation_start is not None
            and exclusion_date <= validation_start
        )
        measured = sample is not None and sample >= policy.min_samples_per_regime and expectancy is not None
        safe_regime = expectancy is not None and expectancy >= 0 or excluded
        gates.append(
            _gate(
                f"regime_{key}",
                measured and safe_regime,
                observed={
                    "sample_size": sample,
                    "net_expectancy_r": expectancy,
                    "preregistered_exclusion": row.get("preregistered_exclusion") is True,
                    "no_exposure_verified": row.get("no_exposure_verified") is True,
                    "actual_trade_count": row.get("actual_trade_count"),
                    "exclusion_manifest_sha256": row.get("exclusion_manifest_sha256"),
                    "exclusion_policy_version": row.get("exclusion_policy_version"),
                    "exclusion_preregistered_at": row.get("exclusion_preregistered_at"),
                    "strategy_version_matches": row.get("strategy_version")
                    == methodology.get("strategy_version"),
                },
                required=(
                    f">= {policy.min_samples_per_regime} samples and non-adverse expectancy, or a "
                    "preregistered exclusion with verified zero exposure"
                ),
                failure_reason=f"{key} regime is under-measured, adverse, or lacks a verified exclusion",
            )
        )

    gates.append(
        _gate(
            "max_drawdown",
            max_drawdown is not None and max_drawdown <= policy.max_drawdown_pct,
            observed=max_drawdown,
            required=f"<= {policy.max_drawdown_pct:g}%",
            failure_reason="max drawdown is missing or exceeds the research limit",
        )
    )
    gates.append(
        _gate(
            "stability_score",
            stability["score"] is not None and stability["score"] >= policy.min_stability_score,
            observed=stability["score"],
            required=f">= {policy.min_stability_score:.2f}",
            failure_reason="stability score is missing or below the required level",
        )
    )
    gates.append(
        _gate(
            "stability_window_count",
            stability["total_windows"] is not None
            and stability["total_windows"] >= policy.min_stability_windows,
            observed=stability["total_windows"],
            required=f">= {policy.min_stability_windows} valid walk-forward windows",
            failure_reason="stability evidence has too few or invalid walk-forward windows",
        )
    )
    gates.append(
        _gate(
            "positive_window_ratio",
            stability["positive_window_ratio"] is not None
            and stability["positive_window_ratio"] >= policy.min_positive_window_ratio,
            observed=stability["positive_window_ratio"],
            required=f">= {policy.min_positive_window_ratio:.2f}",
            failure_reason="too few walk-forward windows have positive net expectancy",
        )
    )
    degradation = stability["max_degradation_pct"]
    gates.append(
        _gate(
            "out_of_sample_stability",
            degradation is not None and 0 <= degradation <= policy.max_degradation_pct,
            observed=degradation,
            required=f"0 to {policy.max_degradation_pct:g}% degradation",
            failure_reason="out-of-sample degradation is missing, malformed, or too large",
        )
    )

    integrity_keys = (
        "start_date",
        "end_date",
        "duration_matches_dates",
        "prospective",
        "immutable_ledger",
        "decisions_timestamped_before_entry",
        "strategy_frozen",
        "strategy_version",
        "ledger_sha256",
        "override_count",
    )
    shadow_start = _parse_date(shadow.get("start_date"))
    shadow_end = _parse_date(shadow.get("end_date"))
    holdout_end = partition_dates["holdout"][1]
    holdout_expectancy = partitions["holdout"].get("net_expectancy_r")
    shadow_expectancy = shadow.get("net_expectancy_r")
    shadow_degradation = (
        max(0.0, (holdout_expectancy - shadow_expectancy) / abs(holdout_expectancy) * 100)
        if holdout_expectancy is not None
        and holdout_expectancy > 0
        and shadow_expectancy is not None
        else None
    )
    shadow_policy_date = _parse_date(methodology.get("shadow_validation_preregistered_at"))
    shadow_tolerance = methodology.get("shadow_degradation_tolerance_pct")
    shadow_policy_bound = bool(
        methodology.get("shadow_validation_policy_version")
        and methodology.get("shadow_validation_manifest_sha256")
        and shadow_policy_date
        and shadow_start
        and shadow_policy_date <= shadow_start
        and shadow_tolerance is not None
        and 0 <= shadow_tolerance <= policy.max_shadow_degradation_pct
    )
    paper_start = _parse_date(paper.get("start_date"))
    paper_end = _parse_date(paper.get("end_date"))
    shadow_integrity = {key: shadow[key] for key in integrity_keys}
    shadow_integrity.update(
        {
            "strategy_version_matches": shadow["strategy_version"]
            == methodology["strategy_version"],
            "not_future_dated": shadow_end is not None and shadow_end <= as_of_date,
            "starts_after_holdout": bool(
                holdout_end and shadow_start and shadow_start > holdout_end
            ),
        }
    )
    shadow_integrity_pass = (
        shadow["duration_matches_dates"] is True
        and shadow["prospective"] is True
        and shadow["immutable_ledger"] is True
        and shadow["decisions_timestamped_before_entry"] is True
        and shadow["strategy_frozen"] is True
        and shadow["strategy_version"] == methodology["strategy_version"]
        and bool(shadow["ledger_sha256"])
        and shadow["override_count"] == 0
        and shadow_end is not None
        and shadow_end <= as_of_date
        and holdout_end is not None
        and shadow_start is not None
        and shadow_start > holdout_end
    )
    gates.append(
        _gate(
            "shadow_integrity",
            shadow_integrity_pass,
            observed=shadow_integrity,
            required=(
                "prospective immutable shadow ledger, causal timestamps, matching frozen strategy, "
                "valid SHA-256, date-consistent duration after holdout, zero overrides, and no future dates"
            ),
            failure_reason="shadow evidence provenance is missing, mutable, retrospective, or future-dated",
            phase="shadow",
        )
    )

    shadow_specs = (
        (
            "shadow_calendar_days",
            shadow["calendar_days"],
            policy.min_shadow_calendar_days,
            "calendar days",
        ),
        (
            "shadow_trading_sessions",
            shadow["trading_sessions"],
            policy.min_shadow_trading_sessions,
            "trading sessions",
        ),
        (
            "shadow_observation_count",
            shadow["observation_count"],
            policy.min_shadow_observations,
            "closed observations",
        ),
    )
    for key, observed, minimum, label in shadow_specs:
        gates.append(
            _gate(
                key,
                observed is not None and observed >= minimum,
                observed=observed,
                required=f">= {minimum} {label}",
                failure_reason=f"prospective shadow record needs at least {minimum} {label}",
                phase="shadow",
            )
        )
    gates.extend(
        [
            _gate(
                "shadow_net_expectancy",
                shadow["net_expectancy_r"] is not None and shadow["net_expectancy_r"] > 0,
                observed=shadow["net_expectancy_r"],
                required="> 0 R after preregistered costs",
                failure_reason="shadow expectancy is missing or not positive",
                phase="shadow",
            ),
            _gate(
                "shadow_max_drawdown",
                shadow["max_drawdown_pct"] is not None
                and shadow["max_drawdown_pct"] <= policy.max_shadow_drawdown_pct,
                observed=shadow["max_drawdown_pct"],
                required=f"<= {policy.max_shadow_drawdown_pct:g}%",
                failure_reason="shadow max drawdown is missing or exceeds the research limit",
                phase="shadow",
            ),
            _gate(
                "shadow_profit_factor",
                shadow["profit_factor"] is not None
                and shadow["profit_factor"] >= policy.min_shadow_profit_factor,
                observed=shadow["profit_factor"],
                required=f">= {policy.min_shadow_profit_factor:g}",
                failure_reason="shadow profit factor is missing or below policy",
                phase="shadow",
            ),
            _gate(
                "shadow_holdout_degradation",
                shadow_policy_bound
                and shadow_degradation is not None
                and shadow_degradation <= shadow_tolerance,
                observed={
                    "computed_degradation_vs_holdout_pct": shadow_degradation,
                    "preregistered_tolerance_pct": shadow_tolerance,
                    "policy_version": methodology.get("shadow_validation_policy_version"),
                    "policy_manifest_sha256": methodology.get(
                        "shadow_validation_manifest_sha256"
                    ),
                    "policy_preregistered_at": methodology.get(
                        "shadow_validation_preregistered_at"
                    ),
                },
                required=(
                    "observed degradation within a preregistered tolerance no greater than "
                    f"{policy.max_shadow_degradation_pct:g}%"
                ),
                failure_reason="shadow degradation is missing or exceeds its preregistered tolerance",
                phase="shadow",
            ),
            _gate(
                "shadow_calibration",
                shadow["calibration_passed"] is True,
                observed=shadow["calibration_passed"],
                required="preregistered thesis-calibration check passed",
                failure_reason="shadow thesis calibration is missing or failed",
                phase="shadow",
            ),
            _gate(
                "shadow_operational_completeness",
                shadow["operational_completeness"] is not None
                and policy.min_shadow_operational_completeness
                <= shadow["operational_completeness"]
                <= 1,
                observed=shadow["operational_completeness"],
                required=f">= {policy.min_shadow_operational_completeness:.0%}",
                failure_reason="shadow operational completeness is missing or below policy",
                phase="shadow",
            ),
        ]
    )

    paper_staleness = (as_of_date - paper_end).days if paper_end and paper_end <= as_of_date else None
    paper_after_shadow = bool(shadow_end and paper_start and paper_start > shadow_end)
    paper_integrity = {key: paper[key] for key in integrity_keys}
    paper_integrity.update(
        {
            "strategy_version_matches": paper["strategy_version"]
            == methodology["strategy_version"],
            "starts_after_shadow": paper_after_shadow,
            "staleness_days": paper_staleness,
            "stage_ledgers_distinct": paper["ledger_sha256"] != shadow["ledger_sha256"],
        }
    )
    paper_integrity_pass = (
        paper["duration_matches_dates"] is True
        and paper["prospective"] is True
        and paper["immutable_ledger"] is True
        and paper["decisions_timestamped_before_entry"] is True
        and paper["strategy_frozen"] is True
        and paper["strategy_version"] == methodology["strategy_version"]
        and bool(paper["ledger_sha256"])
        and paper["ledger_sha256"] != shadow["ledger_sha256"]
        and paper["override_count"] == 0
        and paper_after_shadow
        and paper_staleness is not None
        and paper_staleness <= policy.max_prospective_staleness_days
    )
    gates.append(
        _gate(
            "paper_integrity",
            paper_integrity_pass,
            observed=paper_integrity,
            required=(
                "prospective immutable paper ledger after shadow, causal timestamps, matching frozen "
                "strategy, valid SHA-256, zero overrides, no future dates, and current as of evaluation"
            ),
            failure_reason="paper evidence provenance, chronology, version, or freshness is invalid",
            phase="paper",
        )
    )

    paper_specs = (
        ("paper_calendar_days", paper["calendar_days"], policy.min_paper_calendar_days, "calendar days"),
        (
            "paper_trading_sessions",
            paper["trading_sessions"],
            policy.min_paper_trading_sessions,
            "trading sessions",
        ),
        ("paper_trade_count", paper["trade_count"], policy.min_paper_trades, "paper trades"),
    )
    for key, observed, minimum, label in paper_specs:
        gates.append(
            _gate(
                key,
                observed is not None and observed >= minimum,
                observed=observed,
                required=f">= {minimum} {label}",
                failure_reason=f"prospective paper record needs at least {minimum} {label}",
                phase="paper",
            )
        )
    gates.append(
        _gate(
            "paper_net_expectancy",
            paper["net_expectancy_r"] is not None and paper["net_expectancy_r"] > 0,
            observed=paper["net_expectancy_r"],
            required="> 0 R after observed paper friction",
            failure_reason="paper-trading expectancy is missing or not positive",
            phase="paper",
        )
    )
    gates.extend(
        [
            _gate(
                "paper_profit_factor",
                paper["profit_factor"] is not None
                and paper["profit_factor"] >= policy.min_paper_profit_factor,
                observed=paper["profit_factor"],
                required=f">= {policy.min_paper_profit_factor:g}",
                failure_reason="paper profit factor is missing or below policy",
                phase="paper",
            ),
            _gate(
                "paper_risk_breaches",
                paper["risk_breach_count"] == 0,
                observed=paper["risk_breach_count"],
                required="0",
                failure_reason="paper record has missing or nonzero risk-policy breaches",
                phase="paper",
            ),
            _gate(
                "paper_ledger_reconciliation",
                paper["ledger_agreement"] is not None
                and policy.min_paper_ledger_agreement <= paper["ledger_agreement"] <= 1,
                observed=paper["ledger_agreement"],
                required=f">= {policy.min_paper_ledger_agreement:.0%}",
                failure_reason="paper ledger reconciliation is missing or below policy",
                phase="paper",
            ),
            _gate(
                "paper_pnl_concentration",
                paper["max_pnl_concentration_pct"] is not None
                and 0
                <= paper["max_pnl_concentration_pct"]
                <= policy.max_paper_pnl_concentration_pct,
                observed=paper["max_pnl_concentration_pct"],
                required=f"<= {policy.max_paper_pnl_concentration_pct:g}%",
                failure_reason="paper P&L concentration is missing or above policy",
                phase="paper",
            ),
            _gate(
                "paper_independent_review",
                paper["independent_reviewer_approved"] is True,
                observed=paper["independent_reviewer_approved"],
                required="independent blinded review approved",
                failure_reason="independent paper-ledger review is missing",
                phase="paper",
            ),
            _gate(
                "paper_operational_drills",
                paper["kill_switch_rehearsal_passed"] is True
                and paper["outage_procedure_passed"] is True,
                observed={
                    "kill_switch_rehearsal_passed": paper["kill_switch_rehearsal_passed"],
                    "outage_procedure_passed": paper["outage_procedure_passed"],
                },
                required="kill-switch rehearsal and data-outage procedure both pass",
                failure_reason="paper operational safety drills are incomplete",
                phase="paper",
            ),
        ]
    )
    gates.append(
        _gate(
            "paper_max_drawdown",
            paper["max_drawdown_pct"] is not None
            and paper["max_drawdown_pct"] <= policy.max_paper_drawdown_pct,
            observed=paper["max_drawdown_pct"],
            required=f"<= {policy.max_paper_drawdown_pct:g}%",
            failure_reason="paper-trading max drawdown is missing or exceeds the research limit",
            phase="paper",
        )
    )

    research_failures = [gate for gate in gates if gate["phase"] == "research" and not gate["passed"]]
    prospective_failures = [
        gate for gate in gates if gate["phase"] in ("shadow", "paper") and not gate["passed"]
    ]
    if research_failures:
        status = STATUS_NOT_READY
        reasons = [gate["reason"] for gate in research_failures]
        next_actions = ["Repair failed historical evidence gates before prospective paper qualification."]
    elif prospective_failures:
        status = STATUS_PAPER_ONLY
        reasons = [gate["reason"] for gate in prospective_failures]
        next_actions = [
            "Complete the frozen prospective shadow stage, then the separate human paper stage."
        ]
    else:
        status = STATUS_EVAL_READY
        reasons = [
            "Historical, prospective shadow, and human-operated paper evidence gates passed.",
            "Human approval is still required before any evaluation-account decision.",
        ]
        next_actions = [
            "Freeze the strategy version and evidence packet for independent human review.",
            "Do not infer live-trading permission from this status.",
        ]

    warnings = [
        f"{name} regime expectancy is not positive; its behavior is measured but adverse."
        for name, row in regimes.items()
        if _number(row.get("net_expectancy_r")) is not None
        and _number(row.get("net_expectancy_r")) <= 0
    ]
    return {
        "status": status,
        "status_scope": "research_evidence_only",
        "evaluated_as_of": as_of_date.isoformat(),
        "policy_version": policy.policy_version,
        "thresholds": asdict(policy),
        "gates": {gate["key"]: gate for gate in gates},
        "passed_gate_count": sum(gate["passed"] for gate in gates),
        "total_gate_count": len(gates),
        "failed_gates": [gate["key"] for gate in gates if not gate["passed"]],
        "reasons": reasons,
        "warnings": warnings,
        "next_actions": next_actions,
        "normalised_evidence": {
            "partitions": partitions,
            "methodology": methodology_observed,
            "costs": costs,
            "regimes": regimes,
            "duplicate_regimes": duplicate_regimes,
            "max_drawdown_pct": max_drawdown,
            "stability": stability,
            "shadow_trading": shadow,
            "paper_trading": paper,
        },
        "requires_human_approval": True,
        "human_approval_recorded": False,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "research_only": True,
        "certainty_possible": False,
        "disclaimer": (
            "A passing result cannot prove future profitability and does not authorize an evaluation "
            "account, live trading, broker access, or capital allocation. Independent human approval "
            "and applicable risk/compliance review are always required."
        ),
    }


__all__ = [
    "ReliabilityThresholds",
    "STATUS_NOT_READY",
    "STATUS_PAPER_ONLY",
    "STATUS_EVAL_READY",
    "evaluate_reliability",
]
