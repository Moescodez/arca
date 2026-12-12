"""
Load latest pattern accuracy report for live scan context (Phase 15).

Research-only — reads reports/pattern_accuracy_*.json produced by the backtester.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class HistoricalStat:
    key: str
    group_type: str
    win_rate_pct: float
    sample_size: int
    dependability_label: str
    false_breakout_rate: float
    avg_rr_realized: float
    confidence: str = "INSUFFICIENT"
    dependability_score: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "group_type": self.group_type,
            "win_rate_pct": self.win_rate_pct,
            "sample_size": self.sample_size,
            "dependability_label": self.dependability_label,
            "false_breakout_rate": self.false_breakout_rate,
            "avg_rr_realized": self.avg_rr_realized,
            "confidence": self.confidence,
            "dependability_score": self.dependability_score,
        }


def _normalize(name: str) -> str:
    return re.sub(r"\s+", " ", name.lower().strip())


def find_latest_accuracy_report(reports_dir: str | Path = "reports") -> Optional[Path]:
    root = Path(reports_dir)
    if not root.is_dir():
        return None
    candidates = sorted(root.glob("pattern_accuracy_*.json"), reverse=True)
    return candidates[0] if candidates else None


def load_accuracy_report(path: Path | str) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _stat_from_group(key: str, group_type: str, raw: Dict[str, Any]) -> HistoricalStat:
    return HistoricalStat(
        key=key,
        group_type=group_type,
        win_rate_pct=float(raw.get("win_rate_pct", 0.0)),
        sample_size=int(raw.get("sample_size", 0)),
        dependability_label=str(raw.get("dependability_label", "INSUFFICIENT")),
        false_breakout_rate=float(raw.get("false_breakout_rate", 0.0)),
        avg_rr_realized=float(raw.get("avg_rr_realized", 0.0)),
        confidence=str(raw.get("confidence", "INSUFFICIENT")),
        dependability_score=float(raw.get("dependability_score", 0.0)),
    )


class AccuracyLookup:
    """In-memory index over a pattern accuracy JSON report."""

    def __init__(self, report: Optional[Dict[str, Any]], *, source: str = ""):
        self.report = report or {}
        self.source = source
        self.available = bool(report)
        self.by_pattern: Dict[str, HistoricalStat] = {}
        self.by_combo: Dict[str, HistoricalStat] = {}
        self._pattern_index: Dict[str, str] = {}
        self._combo_index: Dict[str, str] = {}

        if not report:
            return

        for key, raw in (report.get("by_pattern") or {}).items():
            stat = _stat_from_group(key, "pattern", raw)
            self.by_pattern[key] = stat
            self._pattern_index[_normalize(key)] = key

        for key, raw in (report.get("by_combo") or {}).items():
            stat = _stat_from_group(key, "combo", raw)
            self.by_combo[key] = stat
            self._combo_index[_normalize(key)] = key

    @classmethod
    def from_reports_dir(cls, reports_dir: str | Path = "reports") -> "AccuracyLookup":
        path = find_latest_accuracy_report(reports_dir)
        if not path:
            return cls(None, source="")
        return cls(load_accuracy_report(path), source=str(path))

    @property
    def best_timeframes(self) -> List[str]:
        return list(self.report.get("best_timeframes") or [])

    @property
    def worst_timeframes(self) -> List[str]:
        return list(self.report.get("worst_timeframes") or [])

    @property
    def best_combos(self) -> List[str]:
        return list(self.report.get("best_combos") or [])

    @property
    def worst_combos(self) -> List[str]:
        return list(self.report.get("worst_combos") or [])

    @property
    def avoid_list(self) -> List[str]:
        return list(self.report.get("avoid_list") or [])

    def _resolve_pattern_key(self, pattern_name: str) -> Optional[str]:
        norm = _normalize(pattern_name)
        if norm in self._pattern_index:
            return self._pattern_index[norm]
        for idx_norm, key in self._pattern_index.items():
            if norm in idx_norm or idx_norm in norm:
                return key
        return None

    def pattern_stats(self, pattern_name: str) -> Optional[HistoricalStat]:
        key = self._resolve_pattern_key(pattern_name)
        return self.by_pattern.get(key) if key else None

    def combo_stats(self, combo_key: str) -> Optional[HistoricalStat]:
        norm = _normalize(combo_key)
        if norm in self._combo_index:
            return self.by_combo[self._combo_index[norm]]
        for idx_norm, key in self._combo_index.items():
            if norm == idx_norm:
                return self.by_combo[key]
        return None

    def is_avoid(self, name: str) -> bool:
        norm = _normalize(name)
        return any(_normalize(item) == norm for item in self.avoid_list)

    def is_best_combo(self, combo_key: str) -> bool:
        norm = _normalize(combo_key)
        return any(_normalize(item) == norm for item in self.best_combos)
