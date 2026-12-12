"""Phase 12B — load and apply strategy strictness profiles."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "configs" / "strategy_gate_profiles.yaml"

VALID_PROFILES = ("strict", "balanced", "discovery")

GRADE_ORDER = {"A+": 5, "A": 4, "B": 3, "C": 2, "D": 1, "F": 0, "No Trade": 0}
BACKTEST_ORDER = {
    "DEPENDABLE": 5,
    "DEVELOPING": 4,
    "PROMISING": 3,
    "INSUFFICIENT": 2,
    "WEAK": 1,
    "AVOID": 0,
}


def load_strategy_gate_profiles() -> Dict[str, Any]:
    if not CONFIG_PATH.exists():
        return {"default_profile": "strict", "profiles": {}}
    try:
        return yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    except Exception:
        return {"default_profile": "strict", "profiles": {}}


def get_profile(name: Optional[str] = None) -> Dict[str, Any]:
    cfg = load_strategy_gate_profiles()
    key = (name or cfg.get("default_profile") or "strict").lower().strip()
    if key not in VALID_PROFILES:
        key = "strict"
    profile = dict((cfg.get("profiles") or {}).get(key) or {})
    profile["name"] = key
    return profile


def _grade_at_least(grade: Optional[str], minimum: str) -> bool:
    g = str(grade or "No Trade").upper().replace("+", "+")
    if g.startswith("A"):
        g = "A" if g != "A+" else "A+"
    return GRADE_ORDER.get(g, 0) >= GRADE_ORDER.get(minimum, 0)


def _backtest_at_least(label: Optional[str], minimum: str) -> bool:
    bt = str(label or "INSUFFICIENT").upper()
    return BACKTEST_ORDER.get(bt, 0) >= BACKTEST_ORDER.get(minimum, 0)


def classify_with_profile(
    *,
    profile: Dict[str, Any],
    data_missing: bool,
    top5_qualified: bool,
    strategy_blocked: bool,
    confluence_score: float,
    setup_grade: Optional[str],
    backtest_edge: Optional[str],
    has_partial_evidence: bool,
) -> str:
    """Map gate evaluation to user-facing final_status label."""
    if data_missing:
        return "Data Missing / Not Evaluated"

    name = profile.get("name", "strict")
    min_research_conf = float(profile.get("min_confluence_research") or 75)
    min_watch_conf = float(profile.get("min_confluence_watchlist") or 55)
    min_watch_grade = str(profile.get("min_setup_grade_watchlist") or "B")

    research_ok = (
        top5_qualified
        and not strategy_blocked
        and confluence_score >= min_research_conf
        and _backtest_at_least(backtest_edge, profile.get("min_backtest_for_research") or "DEVELOPING")
    )
    if research_ok:
        return "Research Candidate"

    if name == "discovery" and profile.get("allow_study_candidate"):
        study_max = float(profile.get("study_max_confluence") or 54)
        weak_backtest = not _backtest_at_least(backtest_edge, "DEVELOPING")
        if (
            has_partial_evidence
            and not strategy_blocked
            and confluence_score <= study_max
            and (weak_backtest or confluence_score < min_watch_conf)
        ):
            return "Study Candidate"

    watch_ok = (
        has_partial_evidence
        and not strategy_blocked
        and confluence_score >= min_watch_conf
        and _grade_at_least(setup_grade, min_watch_grade)
    )
    if watch_ok:
        return "Watchlist Candidate"

    if strategy_blocked and has_partial_evidence:
        return "Blocked Candidate"

    if strategy_blocked:
        return "Blocked Candidate"

    return "Manual Review Required"
