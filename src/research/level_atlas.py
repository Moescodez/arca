"""QQQ-LEVEL-ATLAS-v1: support/resistance levels as the owner draws them (docs/research/DEFINITIONS_v1.md) and the life of
each level. Descriptive; no trading rule.

**Level detection** (4h and weekly bars; everything known at the bar where it is used):
- **Swing high/low:** a pivot 5 left / 5 right on 4h, 2 left / 2 right on weekly, confirmed R bars later.
- **Zones:**
  - A confirmed swing high joins an existing resistance zone (state CANDIDATE or ACTIVE) when it lies within 0.25 × ATR14
    of the zone's edges and is at least 5 bars after the zone's last rejection. Otherwise it starts a CANDIDATE zone.
    Swing lows work the same way for support.
  - A zone becomes ACTIVE when it has 2 rejections, known at the bar confirming the 2nd pivot.
- **Break:** a bar close beyond the far edge by at least 0.25 ATR. Resistance broken upward flips to SUPPORT
  (flipped = True) and vice versa. A flipped zone broken back the other way is retired (BROKEN_BACK).
- **Retirement:** an ACTIVE zone not touched for 120 sessions is retired (STALE). Touched means a bar range overlaps
  the zone.

**Lifecycle** is measured on 5m bars inside the window that has intraday data:
- **Approach:** a 5m bar entering the zone after price was at least 0.5 × HTF ATR away from it.
- **Approach outcome:** BROKE if the level's HTF break occurs during the approach, otherwise REJECTED (price moved
  0.5 HTF ATR away again first).
- **After a break:**
  - the retest is the first 5m bar back inside the zone; its time is recorded;
  - the retest HELD unless the level breaks back;
  - the run is whether price reaches the next level beyond (the nearest ACTIVE zone of the opposite role in the
    break's direction) before a break-back, and how long it takes.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from src.research.qqq_mtf_data import atr14

PIVOT = {"4h": (5, 5), "1W": (2, 2)}
TOL_ATR, BREAK_ATR, SEP_BARS = 0.25, 0.25, 5
STALE_SESSIONS = 120
APPROACH_AWAY_ATR = 0.5


@dataclass
class Zone:
    zid: str
    tf: str
    role: str                      # "RESISTANCE" or "SUPPORT" (current role)
    top: float
    bottom: float
    origin: str                    # "RESISTANCE" (from swing highs) or "SUPPORT" (from swing lows)
    rejections: List[Tuple[int, str, float]] = field(default_factory=list)   # (bar index, date, price)
    state: str = "CANDIDATE"       # CANDIDATE, ACTIVE, RETIRED
    active_from: Optional[str] = None
    active_from_utc: Optional[int] = None
    flipped: bool = False
    breaks: List[dict] = field(default_factory=list)
    last_touch_session: Optional[int] = None
    retired_reason: Optional[str] = None
    source: str = "PYTHON"

    def mid(self):
        return (self.top + self.bottom) / 2

    def to_dict(self):
        return {k: getattr(self, k) for k in ("zid", "tf", "role", "top", "bottom", "origin", "rejections", "state", "active_from",
                                              "active_from_utc", "flipped", "breaks", "retired_reason", "source")}


def pivots(bars: List[dict], left: int, right: int, high: bool) -> List[int]:
    out = []
    key = "high" if high else "low"
    for i in range(left, len(bars) - right):
        v = bars[i][key]
        nb = [bars[j][key] for j in range(i - left, i + right + 1) if j != i]
        if (high and all(v > x for x in nb)) or (not high and all(v < x for x in nb)):
            out.append(i)
    return out


def atr14_continued(bars: List[dict], atr_seed: float) -> List[float]:
    """Wilder ATR(14) continued from a known value at the bar before `bars` (AMENDMENT-2: TradingView's ATR at the seed
    snapshot), so the detector is not blind for the first 14 bars. The first bar's true range is its high-low."""
    out, atr, prev = [], atr_seed, None
    for b in bars:
        tr = b["high"] - b["low"] if prev is None else max(b["high"] - b["low"], abs(b["high"] - prev), abs(b["low"] - prev))
        atr = (atr * 13 + tr) / 14
        out.append(atr)
        prev = b["close"]
    return out


def detect_zones(bars: List[dict], tf: str, seed: Optional[List[Zone]] = None,
                 atr_seed: Optional[float] = None) -> Tuple[List[Zone], List[dict]]:
    """Walk HTF bars in time order. Returns zones and a timeline of events (confirmations, activations, breaks).
    Seed zones may be ACTIVE or CANDIDATE; their rejection indices and last_touch_session are relative to bar 0 / session 0
    (negative = before the first bar)."""
    left, right = PIVOT[tf]
    atr = atr14(bars) if atr_seed is None else atr14_continued(bars, atr_seed)
    ph = set(pivots(bars, left, right, True))
    pl = set(pivots(bars, left, right, False))
    zones: List[Zone] = list(seed or [])
    timeline = []
    sessions_seen = 0
    last_date = None
    for i, b in enumerate(bars):
        if b["date"] != last_date:
            sessions_seen += 1
            last_date = b["date"]
        a = atr[i]
        # 1) breaks and touches on this bar's close (only zones active before this bar)
        if a:
            for z in zones:
                if z.state != "ACTIVE":
                    continue
                if b["low"] <= z.top and b["high"] >= z.bottom:
                    z.last_touch_session = sessions_seen
                up = b["close"] >= z.top + BREAK_ATR * a
                dn = b["close"] <= z.bottom - BREAK_ATR * a
                if (z.role == "RESISTANCE" and up) or (z.role == "SUPPORT" and dn):
                    direction = 1 if up else -1
                    z.breaks.append({"index": i, "date": b["date"], "end_utc": b["end_utc"], "direction": direction, "close": b["close"], "atr": a})
                    timeline.append({"t": b["end_utc"], "event": "BREAK", "zid": z.zid, "direction": direction})
                    if z.flipped:
                        z.state, z.retired_reason = "RETIRED", "BROKEN_BACK"
                    else:
                        z.flipped = True
                        z.role = "SUPPORT" if direction == 1 else "RESISTANCE"
                elif z.last_touch_session is not None and sessions_seen - z.last_touch_session > STALE_SESSIONS:
                    z.state, z.retired_reason = "RETIRED", "STALE"
        # 2) pivots confirmed at this bar (pivot index i - right)
        p = i - right
        for high, s in ((True, ph), (False, pl)):
            if p < 0 or p not in s or atr[p] is None:
                continue
            price = bars[p]["high"] if high else bars[p]["low"]
            role = "RESISTANCE" if high else "SUPPORT"
            tol = TOL_ATR * atr[p]
            match = None
            for z in zones:
                if z.state == "RETIRED" or z.role != role or z.flipped:
                    continue
                if z.bottom - tol <= price <= z.top + tol and p - z.rejections[-1][0] >= SEP_BARS:
                    match = z
                    break
            if match is None:
                z = Zone(f"{tf}-{role[0]}-{bars[p]['date']}-{len(zones)}", tf, role, price, price, role, [(p, bars[p]["date"], price)])
                z.last_touch_session = sessions_seen
                zones.append(z)
                continue
            match.rejections.append((p, bars[p]["date"], price))
            match.top, match.bottom = max(match.top, price), min(match.bottom, price)
            match.last_touch_session = sessions_seen
            if match.state == "CANDIDATE" and len(match.rejections) >= 2:
                match.state, match.active_from, match.active_from_utc = "ACTIVE", b["date"], b["end_utc"]
                timeline.append({"t": b["end_utc"], "event": "ACTIVE", "zid": match.zid})
    return zones, timeline


def active_at(zones: List[Zone], t_utc: int) -> List[Zone]:
    """Zones ACTIVE (and not yet retired or broken back) at time t, with their role at t."""
    out = []
    for z in zones:
        if z.active_from_utc is None or z.active_from_utc > t_utc:
            continue
        brk = [x for x in z.breaks if x["end_utc"] <= t_utc]
        if len(brk) >= 2:
            continue
        out.append(z)
    return out


def role_at(z: Zone, t_utc: int) -> str:
    brk = [x for x in z.breaks if x["end_utc"] <= t_utc]
    if not brk:
        return z.origin
    return "SUPPORT" if brk[0]["direction"] == 1 else "RESISTANCE"


def same_time_rvol(bars5: List[dict], lookback: int = 20) -> List[Optional[float]]:
    """Volume ÷ mean volume of the same intraday minute over the previous `lookback` sessions (owner's definition)."""
    hist: Dict[int, List[float]] = {}
    out: List[Optional[float]] = []
    for b in bars5:
        h = hist.setdefault(b["minute"], [])
        out.append(b["volume"] / (sum(h[-lookback:]) / len(h[-lookback:])) if len(h) >= lookback and sum(h[-lookback:]) > 0 else None)
        h.append(b["volume"])
    return out


def lifecycle(z: Zone, zones: List[Zone], bars5: List[dict], htf_atr_at: Dict[int, float]) -> dict:
    """Approaches, break, retest and run for one zone, measured on 5m bars after it became ACTIVE."""
    out = {"zid": z.zid, "approaches": [], "break": None, "retest": None, "run": None}
    if z.active_from_utc is None:
        return out
    ends = [b["end_utc"] for b in bars5]
    start = bisect_left(ends, z.active_from_utc + 1)
    brk = z.breaks[0] if z.breaks else None
    a_ref = htf_atr_at.get(z.active_from_utc) or (z.top - z.bottom) or 1.0
    away, in_appr, appr = True, False, None
    for i in range(start, len(bars5)):
        b = bars5[i]
        if brk and b["end_utc"] > brk["end_utc"]:
            break
        dist = (b["low"] - z.top) if role_at(z, b["end_utc"]) == "SUPPORT" else (z.bottom - b["high"])
        inside = b["low"] <= z.top and b["high"] >= z.bottom
        if inside and away:
            appr = {"start_index": i, "start_utc": b["end_utc"], "date": b["date"], "outcome": "REJECTED"}
            out["approaches"].append(appr)
            away, in_appr = False, True
        if not inside and dist >= APPROACH_AWAY_ATR * a_ref:
            away, in_appr = True, False
    if brk:
        if out["approaches"]:
            out["approaches"][-1]["outcome"] = "BROKE"
        out["break"] = brk
        j0 = bisect_left(ends, brk["end_utc"] + 1)
        nxt = None
        for o in active_at(zones, brk["end_utc"]):
            if o is z or role_at(o, brk["end_utc"]) != ("RESISTANCE" if brk["direction"] == 1 else "SUPPORT"):
                continue
            edge = o.bottom if brk["direction"] == 1 else o.top
            if brk["direction"] * (edge - z.mid()) > 0 and (nxt is None or abs(edge - z.mid()) < abs(nxt[1] - z.mid())):
                nxt = (o.zid, edge)
        back = z.breaks[1]["end_utc"] if len(z.breaks) > 1 else None
        for j in range(j0, len(bars5)):
            b = bars5[j]
            if back and b["end_utc"] > back:
                break
            if b["low"] <= z.top and b["high"] >= z.bottom:
                held = None
                a_b = brk["atr"]
                for k in range(j, len(bars5)):            # held: price leaves 0.5 HTF ATR in the break direction before any break-back
                    if back and bars5[k]["end_utc"] > back:
                        held = False
                        break
                    if (brk["direction"] == 1 and bars5[k]["low"] >= z.top + APPROACH_AWAY_ATR * a_b) or \
                       (brk["direction"] == -1 and bars5[k]["high"] <= z.bottom - APPROACH_AWAY_ATR * a_b):
                        held = True
                        break
                out["retest"] = {"index": j, "end_utc": b["end_utc"], "minutes_after_break": (b["end_utc"] - brk["end_utc"]) / 60000,
                                 "held": held}
                break
        if nxt:
            for j in range(j0, len(bars5)):
                b = bars5[j]
                if back and b["end_utc"] > back:
                    out["run"] = {"next": nxt[0], "reached": False, "reason": "BROKEN_BACK"}
                    break
                if (brk["direction"] == 1 and b["high"] >= nxt[1]) or (brk["direction"] == -1 and b["low"] <= nxt[1]):
                    out["run"] = {"next": nxt[0], "reached": True, "minutes_after_break": (b["end_utc"] - brk["end_utc"]) / 60000,
                                  "retest_before": out["retest"] is not None and out["retest"]["end_utc"] <= b["end_utc"]}
                    break
            if out["run"] is None:
                out["run"] = {"next": nxt[0], "reached": False, "reason": "NOT_YET"}
        else:
            out["run"] = {"next": None, "reached": None, "reason": "NO_NEXT_LEVEL"}
    return out
