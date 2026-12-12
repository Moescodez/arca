"""Phase G — recurring observation tracker."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.learning.constants import RECURRING_THRESHOLD


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


class ObservationTracker:
    """Append-only observation log with rolling recurrence analysis."""

    def __init__(
        self,
        log_path: Optional[Path] = None,
        tier_snapshot_path: Optional[Path] = None,
    ):
        root = _repo_root() / "logs" / "learning"
        root.mkdir(parents=True, exist_ok=True)
        self.log_path = Path(log_path or root / "observations.jsonl")
        self.tier_snapshot_path = Path(tier_snapshot_path or root / "tier_snapshot.json")

    def append(self, observation: Dict[str, Any]) -> None:
        entry = {
            "logged_at": datetime.now(timezone.utc).isoformat(),
            **observation,
        }
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, default=str) + "\n")

    def append_many(self, observations: List[Dict[str, Any]]) -> None:
        for obs in observations:
            self.append(obs)

    def load_recent(self, *, days: int = 7) -> List[Dict[str, Any]]:
        if not self.log_path.exists():
            return []
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        rows: List[Dict[str, Any]] = []
        for line in self.log_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            logged = row.get("logged_at")
            if not logged:
                continue
            try:
                ts = datetime.fromisoformat(logged.replace("Z", "+00:00"))
            except ValueError:
                continue
            if ts >= cutoff:
                rows.append(row)
        return rows

    def load_tier_snapshot(self) -> Dict[str, str]:
        if not self.tier_snapshot_path.exists():
            return {}
        try:
            return json.loads(self.tier_snapshot_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}

    def save_tier_snapshot(self, snapshot: Dict[str, str]) -> None:
        self.tier_snapshot_path.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")

    def ingest_scan_records(self, records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Create observations from one scan batch and update tier snapshots."""
        observations: List[Dict[str, Any]] = []
        prior_tiers = self.load_tier_snapshot()
        next_tiers: Dict[str, str] = dict(prior_tiers)

        sector_scores: Counter = Counter()
        for record in records:
            observations.extend(_observations_from_record(record, prior_tiers))
            sector = record.get("sector") or "Unknown"
            tier = record.get("opportunity_tier") or ""
            if tier in ("Trade-Ready Opportunities", "Watchlist Candidates", "Options Ideas To Monitor"):
                sector_scores[sector] += 1
            ticker = str(record.get("ticker") or "").upper()
            if ticker:
                next_tiers[ticker] = tier

        for sector, count in sector_scores.items():
            if count >= RECURRING_THRESHOLD:
                observations.append(
                    {
                        "observation_type": "sector_strength",
                        "sector": sector,
                        "detail": f"{sector} showed {count} actionable setups this scan",
                        "count": count,
                    }
                )

        if observations:
            self.append_many(observations)
        self.save_tier_snapshot(next_tiers)
        return observations

    def recurring_notes(self, *, days: int = 7) -> List[Dict[str, Any]]:
        """Summarize recurring patterns for idea generation and weekly review."""
        recent = self.load_recent(days=days)
        pattern_weak = Counter()
        pattern_improving = Counter()
        risk_blocked = Counter()
        sector_strength = Counter()
        false_breakout = Counter()

        for row in recent:
            obs_type = row.get("observation_type")
            if obs_type == "pattern_weak":
                pattern_weak[row.get("pattern") or row.get("detail") or "unknown"] += 1
            elif obs_type == "pattern_improving":
                pattern_improving[row.get("pattern") or row.get("detail") or "unknown"] += 1
            elif obs_type == "ticker_risk_blocked":
                risk_blocked[row.get("ticker") or "?"] += 1
            elif obs_type == "sector_strength":
                sector_strength[row.get("sector") or "?"] += 1
            elif obs_type == "false_breakout_warning":
                false_breakout[row.get("ticker") or "?"] += 1

        notes: List[Dict[str, Any]] = []
        for pattern, count in pattern_weak.items():
            if count >= RECURRING_THRESHOLD:
                notes.append(
                    {
                        "note_type": "avoid_pattern",
                        "subject": pattern,
                        "count": count,
                        "message": f"Pattern repeatedly failing ({count}x): {pattern}",
                        "recommended_next_action": (
                            "Deprioritize this pattern until evidence improves — manual research review only"
                        ),
                    }
                )
        for sector, count in sector_strength.items():
            if count >= RECURRING_THRESHOLD:
                notes.append(
                    {
                        "note_type": "watch_sector",
                        "subject": sector,
                        "count": count,
                        "message": f"Sector gaining strength ({count} signals): {sector}",
                        "recommended_next_action": (
                            "Prioritize watchlist review in this sector — manual research review only"
                        ),
                    }
                )
        for ticker, count in risk_blocked.items():
            if count >= RECURRING_THRESHOLD:
                notes.append(
                    {
                        "note_type": "risk_blocked_ticker",
                        "subject": ticker,
                        "count": count,
                        "message": f"{ticker} repeatedly blocked by risk ({count}x)",
                        "recommended_next_action": (
                            "Clarify invalidation/R/R context; keep on watchlist — manual research review only"
                        ),
                    }
                )
        for pattern, count in pattern_improving.items():
            if count >= RECURRING_THRESHOLD:
                notes.append(
                    {
                        "note_type": "dependable_setup",
                        "subject": pattern,
                        "count": count,
                        "message": f"Setup becoming more dependable ({count}x): {pattern}",
                        "recommended_next_action": (
                            "Review for high-quality research promotion when gates pass — manual research review only"
                        ),
                    }
                )
        for ticker, count in false_breakout.items():
            if count >= RECURRING_THRESHOLD:
                notes.append(
                    {
                        "note_type": "false_breakout_warning",
                        "subject": ticker,
                        "count": count,
                        "message": f"High false breakout warning for {ticker} ({count}x)",
                        "recommended_next_action": (
                            "Require stronger confirmation before deeper research — manual research review only"
                        ),
                    }
                )
        return notes


def _observations_from_record(record: Dict[str, Any], prior_tiers: Dict[str, str]) -> List[Dict[str, Any]]:
    observations: List[Dict[str, Any]] = []
    ticker = str(record.get("ticker") or "").upper()
    patterns = record.get("patterns") or []
    primary_pattern = patterns[0] if patterns else None

    dep = record.get("historical_dependability_label") or record.get("dependability_label")
    if dep == "AVOID" or record.get("avoid_label") == "AVOID":
        observations.append(
            {
                "observation_type": "pattern_weak",
                "ticker": ticker,
                "pattern": primary_pattern,
                "detail": f"{ticker} backtest AVOID",
            }
        )
    elif dep in ("DEPENDABLE", "DEVELOPING"):
        observations.append(
            {
                "observation_type": "setup_dependable",
                "ticker": ticker,
                "pattern": primary_pattern,
                "detail": f"{ticker} dependability {dep}",
            }
        )
        if dep == "DEPENDABLE":
            observations.append(
                {
                    "observation_type": "pattern_improving",
                    "ticker": ticker,
                    "pattern": primary_pattern,
                    "detail": f"{primary_pattern or 'setup'} dependable for {ticker}",
                }
            )

    fb = record.get("historical_false_breakout_rate")
    if fb is not None and float(fb) >= 50:
        observations.append(
            {
                "observation_type": "false_breakout_warning",
                "ticker": ticker,
                "detail": f"False breakout rate {fb}%",
                "false_breakout_rate": float(fb),
            }
        )

    if record.get("risk_status") == "BAD_RISK":
        observations.append(
            {
                "observation_type": "ticker_risk_blocked",
                "ticker": ticker,
                "detail": record.get("blocked_reason_summary") or "BAD_RISK gate failed",
            }
        )

    tier = record.get("opportunity_tier") or ""
    prior = prior_tiers.get(ticker)
    avoid_tiers = {"Avoid / Weak Setups"}
    improve_tiers = {"Watchlist Candidates", "Trade-Ready Opportunities", "Options Ideas To Monitor"}
    if prior in avoid_tiers and tier in improve_tiers:
        observations.append(
            {
                "observation_type": "ticker_tier_improved",
                "ticker": ticker,
                "detail": f"{ticker} moved from avoid to {tier}",
                "prior_tier": prior,
                "current_tier": tier,
            }
        )

    return observations
