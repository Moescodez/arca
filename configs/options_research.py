"""ThesisIQ options DTE policy — research-only thresholds (no execution)."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

# Long-term / LEAPS research track (primary)
OPTIONS_LONG_DTE_MIN = 90
OPTIONS_LONG_DTE_MAX = 365
OPTIONS_LEAPS_DTE_MIN = 180

# Short-term research track — conditional, not default
OPTIONS_SHORT_DTE_MIN = 7  # blocks 0DTE gambling by default
OPTIONS_SHORT_DTE_MAX = 30

# Multi-bucket DTE windows (timeframe secondary to opportunity score)
DTE_BUCKET_DAILY: Tuple[int, int] = (1, 6)
DTE_BUCKET_WEEKLY: Tuple[int, int] = (7, 14)
DTE_BUCKET_SHORT: Tuple[int, int] = (15, 30)
DTE_BUCKET_SWING: Tuple[int, int] = (31, 89)
DTE_BUCKET_LONG: Tuple[int, int] = (90, 365)

DTE_BUCKETS: Dict[str, Dict[str, Any]] = {
    "daily": {"min": 1, "max": 6, "label": "daily_research_candidate", "requires_gates": True},
    "weekly": {"min": 7, "max": 14, "label": "weekly_research_candidate", "requires_gates": True},
    "short": {"min": 15, "max": 30, "label": "short_term_research_candidate", "requires_gates": True},
    "swing": {"min": 31, "max": 89, "label": "swing_research_candidate", "requires_gates": False},
    "long": {"min": 90, "max": 365, "label": "long_term_research_candidate", "requires_gates": False},
}

# Gates for when sub-30 DTE is "worth manual review"
OPTIONS_SHORT_GATES: Dict[str, Any] = {
    "min_liquidity_score": 55,
    "allowed_liquidity_labels": ("HIGH_LIQUIDITY", "ACCEPTABLE_LIQUIDITY"),
    "min_confluence_score": 55,
    "min_underlying_match_score": 45,
    "max_spread_pct": 10.0,
    "min_open_interest": 250,
    "min_volume": 20,
    "earnings_buffer_days": 7,
    "forbid_0dte": True,
    "block_missing_iv": True,
    "block_elevated_iv_without_confluence": True,
    "elevated_iv_threshold": 0.80,
    "min_short_dte": OPTIONS_SHORT_DTE_MIN,
}

# Research labels (never trade instructions)
LONG_TERM_LABEL = "long_term_research_candidate"
LEAPS_LABEL = "leaps_research_candidate"
SHORT_TERM_LABEL = "short_term_research_candidate"
DAILY_LABEL = "daily_research_candidate"
WEEKLY_LABEL = "weekly_research_candidate"
SWING_LABEL = "swing_research_candidate"
SHORT_TERM_WORTH_REVIEW = "worth_manual_review"
SHORT_TERM_BLOCKED = "does_not_meet_short_dte_gates"


def load_dte_buckets() -> Dict[str, Dict[str, Any]]:
    """Return DTE bucket definitions (daily → long), merged with YAML overrides."""
    from src.data.options_provider import load_options_config

    cfg = load_options_config()
    raw = cfg.get("dte_buckets") or {}
    buckets: Dict[str, Dict[str, Any]] = {}
    for key, default in DTE_BUCKETS.items():
        override = raw.get(key) or {}
        buckets[key] = {
            **default,
            "min": int(override.get("min", default["min"])),
            "max": int(override.get("max", default["max"])),
            "label": override.get("label", default["label"]),
            "requires_gates": bool(override.get("requires_gates", default["requires_gates"])),
        }
    return buckets


def bucket_for_dte(dte: int, buckets: Dict[str, Dict[str, Any]] | None = None) -> str | None:
    """Map days-to-expiration to bucket key, or None if outside all windows."""
    buckets = buckets or load_dte_buckets()
    for key, spec in buckets.items():
        if spec["min"] <= dte <= spec["max"]:
            return key
    return None


def load_dte_policy() -> Dict[str, Any]:
    """Merge Python defaults with optional YAML overrides."""
    from src.data.options_provider import load_options_config

    cfg = load_options_config()
    dte = cfg.get("dte") or {}
    short = cfg.get("short_dte") or {}
    gates = cfg.get("short_dte_gates") or {}
    buckets = load_dte_buckets()
    return {
        "long_dte_min": int(dte.get("ideal_min") or OPTIONS_LONG_DTE_MIN),
        "long_dte_max": int(dte.get("long_max") or OPTIONS_LONG_DTE_MAX),
        "leaps_dte_min": int(dte.get("leaps_min") or OPTIONS_LEAPS_DTE_MIN),
        "short_dte_min": int(short.get("min") or OPTIONS_SHORT_DTE_MIN),
        "short_dte_max": int(short.get("max") or OPTIONS_SHORT_DTE_MAX),
        "short_gates": {**OPTIONS_SHORT_GATES, **gates},
        "buckets": buckets,
        "fetch_dte_min": min(b["min"] for b in buckets.values()),
        "fetch_dte_max": max(b["max"] for b in buckets.values()),
    }
