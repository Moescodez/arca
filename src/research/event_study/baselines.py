"""Baselines (design §5): B0 unconditional, B1 matched controls under causal discipline, B2 sign-flip null."""
from __future__ import annotations

import pandas as pd

from src.research.event_study.contract import Refused, _ts

CONTROL_STATUSES = {"MATCHED", "NO_CANDIDATE"}


def validate_controls(events: pd.DataFrame, controls: pd.DataFrame) -> dict:
    """controls: one row per attempted match: event_id, status (MATCHED | NO_CANDIDATE), session, control_time,
    direction_known_at, selection_known_at, plus outcome columns for MATCHED rows.
    Refuses: a direction or selection field known after the control's own time (borrowed later information, the G1 Stage A
    and C1/B3 N2 defect); any status other than MATCHED or NO_CANDIDATE (dropping controls on post-event information, the
    H5 defect); events with no attempted match."""
    bad_status = set(controls.status) - CONTROL_STATUSES
    if bad_status:
        raise Refused(f"control statuses {sorted(bad_status)} are refused: controls may only be unmatched for lack of a "
                      "pre-event candidate, never dropped on post-event information")
    m = controls[controls.status == "MATCHED"]
    late_dir = m[[_ts(a) > _ts(b) for a, b in zip(m.direction_known_at, m.control_time)]]
    if not late_dir.empty:
        raise Refused(f"{len(late_dir)} control(s) use a direction not known at the control's time (borrowed later direction)")
    late_sel = m[[_ts(a) > _ts(b) for a, b in zip(m.selection_known_at, m.control_time)]]
    if not late_sel.empty:
        raise Refused(f"{len(late_sel)} control(s) were selected using information after their own time")
    missing = set(events.event_id) - set(controls.event_id)
    if missing:
        raise Refused(f"{len(missing)} event(s) have no recorded control attempt; coverage must be reported, not implied")
    covered = set(m.event_id)
    return {"events": len(events), "matched": len(covered), "coverage": round(len(covered) / max(len(events), 1), 4),
            "unmatched_event_ids": sorted(set(events.event_id) - covered)}
