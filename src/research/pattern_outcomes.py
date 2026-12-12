"""Phase 10 — pattern outcome labels for research tracking."""

from __future__ import annotations

from typing import Any, Dict, List


def attach_outcome_hints(patterns: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Add research-only outcome hints — not trade signals."""
    out: List[Dict[str, Any]] = []
    for p in patterns:
        row = dict(p)
        status = row.get("status", "candidate")
        if status == "confirmed":
            row["outcome_hint"] = "structure_confirmed_pending_review"
        elif status == "invalidated":
            row["outcome_hint"] = "structure_invalidated"
        elif status == "insufficient_data":
            row["outcome_hint"] = "insufficient_data"
        else:
            row["outcome_hint"] = "candidate_unvalidated"
        row["backtest_status"] = "not_backtested"
        row["research_only"] = True
        out.append(row)
    return out
