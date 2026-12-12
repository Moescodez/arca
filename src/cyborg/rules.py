"""The CYBORG-LEADER-v1 rule set: its config, its hash and the NYSE session list it uses."""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "configs/cyborg_leader_v1.json"
ET = ZoneInfo("America/New_York")


def load(path: Path = CONFIG) -> dict[str, Any]:
    return json.loads(Path(path).read_text())


def sha(path: Path = CONFIG) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _cal(cfg: dict[str, Any] | None) -> tuple[date, date, set[date], set[date]]:
    cal = (cfg or load())["calendar"]
    return (date.fromisoformat(cal["covered_from"]), date.fromisoformat(cal["covered_to"]),
            {date.fromisoformat(x) for x in cal["nyse_full_holidays"]},
            {date.fromisoformat(x) for x in cal["early_close_13_00_et"]})


def sessions(first: date, last: date, cfg: dict[str, Any] | None = None) -> list[date]:
    """NYSE sessions in [first, last]. Refuses a date outside the calendar this rule set covers."""
    lo, hi, holidays, _ = _cal(cfg)
    if first < lo or last > hi:
        raise ValueError(f"{first}..{last} is outside the CYBORG calendar {lo}..{hi}; extend it in a new config version")
    out, d = [], first
    while d <= last:
        if d.weekday() < 5 and d not in holidays:
            out.append(d)
        d += timedelta(days=1)
    return out


def is_session(d: date, cfg: dict[str, Any] | None = None) -> bool:
    return bool(sessions(d, d, cfg))


def next_session(d: date, cfg: dict[str, Any] | None = None) -> date:
    """The first session strictly after d. Refuses at the end of the calendar this rule set covers."""
    _, hi, _, _ = _cal(cfg)
    ahead = sessions(d + timedelta(days=1), min(hi, d + timedelta(days=10)), cfg) if d < hi else []
    if not ahead:
        raise ValueError(f"no session after {d} in the CYBORG calendar (it ends {hi}); extend it in a new config version")
    return ahead[0]


def session_on_or_before(d: date, cfg: dict[str, Any] | None = None) -> date:
    lo, _, _, _ = _cal(cfg)
    return sessions(max(lo, d - timedelta(days=10)), d, cfg)[-1]


def close_time(d: date, cfg: dict[str, Any] | None = None) -> time:
    return time(13, 0) if d in _cal(cfg)[3] else time(16, 0)


def last_completed_session(now: datetime, cfg: dict[str, Any] | None = None) -> date:
    """The latest session whose end-of-day bars are expected to be final (config data.eod_ready_et)."""
    cfg = cfg or load()
    local = now.astimezone(ET)
    hh, mm = (int(x) for x in cfg["data"]["eod_ready_et"].split(":"))
    day = local.date() if local.time() >= time(hh, mm) else local.date() - timedelta(days=1)
    return session_on_or_before(day, cfg)


def exit_by(expiry: date, cfg: dict[str, Any] | None = None) -> date:
    """The last session on which the position may still be open: the last session with at least forced_exit_dte
    calendar days to expiry."""
    cfg = cfg or load()
    return session_on_or_before(expiry - timedelta(days=int(cfg["guardrails"]["forced_exit_dte"])), cfg)
