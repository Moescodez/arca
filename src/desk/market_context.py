"""Desk market context: what Arca can truthfully show beside the owner's TradingView screen.

- Time and session state (ET), from the clock and the options-hours rule; holidays are not modelled.
- MNQ-C1 v2 forward state, only through the approved read-only view `src.arca_intelligence.paper` (imported lazily).
  C1 is evaluated end of day on delayed data, so it never supplies a live intraday signal to the Desk.
- Admitted history: the app's admitted development snapshots (already studied; not independent evidence).
- The owner's latest manual observations with their age (evaluated in memory; this module stores nothing).
- What is not available: live QQQ/TQQQ/SQQQ prices and option chains (no licensed feed is admitted).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from src.desk import setup_checklist

ET = ZoneInfo("America/New_York")
C1_FIELDS = ("status", "mode_label", "group", "latest_admitted_session", "expected_latest_session", "fresh",
             "first_evaluation_expected", "evaluation", "kill_switch")
C1_NOTE = ("MNQ-C1 v2 is evaluated end of day on delayed data (about 8 hours late). It provides no live intraday signal; "
           "shown read-only from its approved outputs.")
NOT_AVAILABLE = ["live QQQ, TQQQ or SQQQ prices (no licensed real-time feed is admitted; use TradingView visually)",
                 "option chains and Greeks (enter quotes manually; TradingView MCP values are never stored)",
                 "the forward collector's raw data (protected)"]


def _c1() -> Dict[str, Any]:
    try:
        from src.arca_intelligence import paper  # approved read-only output layer; never C1 logic directly
        state = paper.forward_state()
        health = paper.health_view()
    except Exception as exc:  # the Desk must still render if the C1 view fails
        return {"status": "UNAVAILABLE", "error": type(exc).__name__, "note": C1_NOTE}
    out = {k: state.get(k) for k in C1_FIELDS}
    out["health"] = {k: health.get(k) for k in ("overall", "run_allowed", "checked_at")}
    out["note"] = C1_NOTE
    return out


def _history() -> Dict[str, Any]:
    try:
        from src.arca_intelligence import data
        markets = [{k: m.get(k) for k in ("symbol", "first_session", "last_session", "sessions", "status")} for m in data.sources()]
        return {"markets": markets, "classification": data.CLASSIFICATION}
    except Exception as exc:
        return {"markets": [], "error": type(exc).__name__}


def context(*, now: Optional[datetime] = None, observations: Optional[Dict[str, Any]] = None,
            include_c1: bool = True, include_history: bool = True) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(ET)
    cfg = setup_checklist.load_config()
    minute = local.hour * 60 + local.minute
    start, end = (setup_checklist._hm(t) for t in cfg["desk_window_et"])
    weekday = local.weekday() < 5
    obs = setup_checklist._clean(observations or {}, now, cfg["max_observation_age_minutes"])
    out = {"now_et": local.isoformat(timespec="minutes"),
           "session": {"regular_hours": weekday and 570 <= minute < 960, "options_hours": weekday and 570 <= minute < 975,
                       "desk_window": weekday and start <= minute <= end, "holidays_modelled": False},
           "observations": obs,
           "stale_or_invalid": sorted(k for k, r in obs.items() if r["status"] != "FRESH"),
           "not_available": NOT_AVAILABLE,
           "label": "Context only: manual observations plus Arca's approved read-only records. Not a signal."}
    if include_c1:
        out["c1_forward"] = _c1()
    if include_history:
        out["admitted_history"] = _history()
    return out
