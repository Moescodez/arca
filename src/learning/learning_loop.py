"""Phase G — learning loop orchestrator (manual research review only; no execution)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from src.learning.idea_bank import IdeaBank
from src.learning.idea_engine import build_ideas_from_records, build_ideas_from_recurring_notes
from src.learning.observation_tracker import ObservationTracker
from src.learning.weekly_review import generate_weekly_review, write_weekly_review


class LearningLoop:
    """Ingest scans, track observations, grow the idea bank, and produce reviews."""

    def __init__(
        self,
        *,
        base_dir: Optional[Path] = None,
        idea_bank: Optional[IdeaBank] = None,
        tracker: Optional[ObservationTracker] = None,
    ):
        root = Path(base_dir) if base_dir else None
        learning_root = (root / "logs" / "learning") if root else None
        self.idea_bank = idea_bank or IdeaBank(
            (learning_root / "idea_bank.json") if learning_root else None
        )
        self.tracker = tracker or ObservationTracker(
            log_path=(learning_root / "observations.jsonl") if learning_root else None,
            tier_snapshot_path=(learning_root / "tier_snapshot.json") if learning_root else None,
        )

    def process_scan(self, records: List[Dict[str, Any]]) -> Dict[str, Any]:
        observations = self.tracker.ingest_scan_records(records)
        scan_ideas = build_ideas_from_records(records)
        recurring = self.tracker.recurring_notes()
        recurring_ideas = build_ideas_from_recurring_notes(recurring)
        all_new = scan_ideas + recurring_ideas
        ideas = self.idea_bank.add_ideas(all_new)
        return {
            "observations_added": len(observations),
            "ideas_generated": len(all_new),
            "ideas_in_bank": len(ideas),
            "recurring_notes": recurring,
            "recent_ideas": ideas[:10],
        }

    def generate_weekly_review(self, *, days: int = 7, reports_dir: Optional[Path] = None) -> Dict[str, Any]:
        observations = self.tracker.load_recent(days=days)
        ideas = self.idea_bank.load()
        recurring = self.tracker.recurring_notes(days=days)
        review = generate_weekly_review(
            observations=observations,
            ideas=ideas,
            recurring_notes=recurring,
            days=days,
        )
        paths = write_weekly_review(review, reports_dir=reports_dir)
        review["report_paths"] = paths
        return review


def run_weekly_review(**kwargs) -> Dict[str, Any]:
    loop = LearningLoop()
    return loop.generate_weekly_review(**kwargs)
