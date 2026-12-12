"""Checklist levels and event risk computed from Webull bars and the economic calendar (Arca .venv, pure functions).

Webull's response layouts for bars and calendar events are not documented in the SDK, so parsing accepts the common key
names and reports what it could not read, never guessing a value. Every computed observation carries source
WEBULL_OPENAPI and the time of the bar it came from. Nothing here is stored (display and evaluation only).

Definitions (regular session 09:30-16:00 ET, 5-minute bars):
- qqq_prior_high / qqq_prior_low: high / low of the previous session's bars.
- qqq_or_high / qqq_or_low: high / low of today's first three 5-minute bars (09:30-09:44), once the 09:40 bar exists.
- qqq_vwap: today's volume-weighted average of (high + low + close) / 3.
- qqq_rvol: today's cumulative volume through the latest bar / the mean cumulative volume through the same bar time
  over up to 10 prior sessions.
- qqq_last: the latest bar's close (the snapshot price replaces it when available).
- event_within_block: "yes" if a parsed US calendar event falls within +/- block minutes of now (events marked low
  importance are ignored); "no" if events were parsed and none is near; not set if no event time could be read.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
SOURCE = "WEBULL_OPENAPI"
TIME_KEYS = ("timestamp", "time", "t", "trade_time", "start_time", "bar_time", "date")
EVENT_TIME_KEYS = ("release_time", "publish_time", "event_time", "time", "timestamp", "date_time", "datetime")
IMPORTANCE_KEYS = ("importance", "star", "stars", "level", "impact", "priority")
NAME_KEYS = ("event_name", "name", "event", "title", "indicator")


def parse_time(value: Any) -> Optional[datetime]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().lstrip("-").isdigit()):
        x = float(value)
        if x > 1e12:
            x /= 1000.0
        return datetime.fromtimestamp(x, timezone.utc) if x > 1e8 else None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=ET)


def _num(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None


def _first(d: Dict[str, Any], keys) -> Any:
    return next((d[k] for k in keys if k in d and d[k] not in (None, "")), None)


def raw_bar_fields(data: Any) -> List[str]:
    """Field names of the first raw bar in a batch reply (diagnostics only)."""
    if isinstance(data, dict):
        data = data.get("data", data.get("items", data.get("result", [])))
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict):
            nested = _first(item, ("result", "bars", "items", "data", "list"))
            first = nested[0] if isinstance(nested, list) and nested else item
            return sorted(first) if isinstance(first, dict) else []
    return []


def extract_bars(data: Any, symbol: str) -> List[Dict[str, Any]]:
    """Bars for one symbol from the batch reply, as {t, o, h, l, c, v} sorted by time."""
    if isinstance(data, dict):
        data = data.get("data", data.get("items", data.get("result", [])))
    candidates: List[Any] = []
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        nested = _first(item, ("result", "bars", "items", "data", "list"))
        if isinstance(nested, list):
            if str(item.get("symbol", symbol)).upper() == symbol:
                candidates.extend(nested)
        elif str(item.get("symbol", symbol)).upper() == symbol:
            candidates.append(item)
    bars = []
    for b in candidates:
        if not isinstance(b, dict):
            continue
        t = parse_time(_first(b, TIME_KEYS))
        o, h, l, c, v = (_num(_first(b, keys)) for keys in (("open", "o"), ("high", "h"), ("low", "l"), ("close", "c"), ("volume", "v")))
        if t and None not in (o, h, l, c):
            bars.append({"t": t, "o": o, "h": h, "l": l, "c": c, "v": v or 0.0})
    return sorted(bars, key=lambda b: b["t"])


def _obs(value: Any, when: datetime) -> Dict[str, Any]:
    return {"value": value, "observed_at": when.astimezone(timezone.utc).isoformat(), "source": SOURCE}


def levels(bars: List[Dict[str, Any]], *, prefix: str = "qqq") -> Dict[str, Any]:
    """Checklist observations from regular-session 5-minute bars. Missing pieces are left out, never filled."""
    sessions: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for b in bars:
        local = b["t"].astimezone(ET)
        minute = local.hour * 60 + local.minute
        if local.weekday() < 5 and 570 <= minute < 960:
            sessions[local.date().isoformat()].append({**b, "minute": minute})
    days = sorted(sessions)
    out: Dict[str, Any] = {"observations": {}, "meta": {"sessions_found": len(days), "bars_used": sum(len(v) for v in sessions.values())}}
    if not days:
        return out
    today, now_bar = sessions[days[-1]], sessions[days[-1]][-1]
    obs = out["observations"]
    obs[f"{prefix}_last"] = _obs(now_bar["c"], now_bar["t"] + timedelta(minutes=5))
    out["meta"]["session"] = days[-1]
    if len(days) >= 2:
        prior = sessions[days[-2]]
        obs[f"{prefix}_prior_high"] = _obs(max(b["h"] for b in prior), now_bar["t"])
        obs[f"{prefix}_prior_low"] = _obs(min(b["l"] for b in prior), now_bar["t"])
        out["meta"]["prior_session"] = days[-2]
    opening = [b for b in today if b["minute"] < 585]
    if any(b["minute"] == 580 for b in opening):
        obs[f"{prefix}_or_high"] = _obs(max(b["h"] for b in opening), now_bar["t"])
        obs[f"{prefix}_or_low"] = _obs(min(b["l"] for b in opening), now_bar["t"])
    volume = sum(b["v"] for b in today)
    if volume > 0:
        obs[f"{prefix}_vwap"] = _obs(round(sum((b["h"] + b["l"] + b["c"]) / 3 * b["v"] for b in today) / volume, 4), now_bar["t"])
        past = [sum(b["v"] for b in sessions[d] if b["minute"] <= now_bar["minute"]) for d in days[-11:-1]]
        past = [p for p in past if p > 0]
        if past:
            obs[f"{prefix}_rvol"] = _obs(round(volume / (sum(past) / len(past)), 3), now_bar["t"])
            out["meta"]["rvol_sessions"] = len(past)
    return out


def _important(event: Dict[str, Any], keywords) -> tuple:
    """(counts, reason). Webull gives no importance field (observed 2026-11-24): an event counts if is_fed_related is
    true or its name contains a configured high-impact phrase. With neither a name nor an importance, it counts."""
    if str(event.get("is_fed_related")).lower() in ("true", "1"):
        return True, "fed related"
    raw = _first(event, IMPORTANCE_KEYS)
    if raw is not None:
        n = _num(raw)
        return (n >= 2, f"importance {raw}") if n is not None else (str(raw).strip().lower() not in ("low", "1", "minor"), f"importance {raw}")
    name = _first(event, NAME_KEYS)
    if name is None:
        return True, "no name or importance: counted to be safe"
    hit = next((k for k in keywords if k.lower() in str(name).lower()), None)
    return (True, f"matches '{hit.strip()}'") if hit else (False, "not on the high-impact list")


def event_risk(data: Any, now: datetime, *, block_minutes: int = 15, keywords=None) -> Dict[str, Any]:
    if keywords is None:
        from src.desk import setup_checklist
        keywords = setup_checklist.load_config().get("high_impact_events", [])
    events = data.get("data", data.get("items", [])) if isinstance(data, dict) else data
    events = events if isinstance(events, list) else []
    parsed, near, ignored = 0, [], []
    for e in events:
        if not isinstance(e, dict):
            continue
        when = parse_time(_first(e, EVENT_TIME_KEYS))
        if when is None:
            continue
        parsed += 1
        if abs((when - now).total_seconds()) <= block_minutes * 60:
            counts, why = _important(e, keywords)
            row = {"name": _first(e, NAME_KEYS), "time": when.isoformat(), "reason": why}
            (near if counts else ignored).append(row)
    out = {"events_total": len(events), "events_parsed": parsed, "near": near, "near_but_not_high_impact": ignored,
           "fields_available": sorted({k for e in events[:3] if isinstance(e, dict) for k in e})}
    if parsed:
        out["observation"] = _obs("yes" if near else "no", now)
    return out
