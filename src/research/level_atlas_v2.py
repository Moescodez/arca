"""QQQ-LEVEL-ATLAS-v1: support/resistance levels as the owner draws them (docs/research/DEFINITIONS_v1.md) and the life of
each level. Descriptive; no trading rule.

Code version 2 (audit phase B): a copy of `level_atlas.py` (sha 14f85718…, the detector pinned by
QQQ-LEVEL-ATLAS-v1-AMENDMENT-2), which stays untouched. Audit fixes land here one per commit;
`tests/test_level_atlas_v2.py` lists every definition allowed to differ and checks that all others are unchanged.

**Level detection** (4h and weekly bars; everything known at the bar where it is used):
- **Swing high/low:** a pivot 5 left / 5 right on 4h, 2 left / 2 right on weekly, confirmed R bars later.
- **Zones:**
  - A confirmed swing high joins an existing resistance zone (state CANDIDATE or ACTIVE) when all the zone's rejections,
    with it, stay within 0.25 × ATR14 (at the new pivot) of each other, and it is at least 5 bars after the zone's last
    rejection. Otherwise it starts a CANDIDATE zone. Swing lows work the same way for support. Code v2 (audit item 13,
    owner ruling 2026-11-29 "of each other"): v1 accepted a swing within 0.25 ATR of the zone's edges, so a zone could
    widen step by step without limit.
  - A zone becomes ACTIVE when it has 2 rejections, known at the bar confirming the 2nd pivot.
- **Break:** a bar close beyond the far edge by at least 0.25 ATR. Resistance broken upward flips to SUPPORT
  (flipped = True) and vice versa. A flipped zone broken back the other way is retired (BROKEN_BACK).
- **Retirement:** an ACTIVE zone not touched for 120 clock units is retired (STALE). Touched means a bar range overlaps
  the zone. Code v2 (audit item 4, owner ruling 2026-11-30, DEFINITIONS_v2): on 4h the clock counts exchange sessions
  (`session_clock`, early closes included although qqq_mtf_data refuses them); on 1W it counts weekly bars, so a weekly
  level lasts 120 weeks untouched.
- **Broken candidate** (code v2, audit item 15, owner ruling 2026-11-30): a CANDIDATE zone (one rejection) closed through
  by 0.25 ATR beyond its far edge is retired (CANDIDATE_BROKEN) and can no longer become a level.
- **Seam pivots** (code v2): swings whose pivot window straddles the first bar (pivot index -R..L-1) cannot be found
  from these bars; TradingView exports them with the seed and `extra_pivots` feeds them in at their confirmation bar. Code v2 (audit item 3): the retirement time is recorded (`retired_utc`, a RETIRED timeline event) and
  `active_at` excludes zones retired by time t; v1 kept STALE zones active forever.

**Lifecycle** is measured on 5m bars inside the window that has intraday data:
- **Approach:** a 5m bar entering the zone after price was at least 0.5 × HTF ATR away from it. Code v2 (audit item 14):
  this applies to the first approach too; v1 counted the first bar inside the zone after activation as an approach.
- **Approach outcome:** BROKE if the level's HTF break occurs during the approach, otherwise REJECTED (price moved
  0.5 HTF ATR away again first). Code v2 (audit item 2): only an approach still open at the break is labelled BROKE;
  v1 relabelled the last approach even when it had ended long before.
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
    retired_utc: Optional[int] = None    # code v2, audit item 3
    source: str = "PYTHON"

    def mid(self):
        return (self.top + self.bottom) / 2

    def to_dict(self):
        return {k: getattr(self, k) for k in ("zid", "tf", "role", "top", "bottom", "origin", "rejections", "state", "active_from",
                                              "active_from_utc", "flipped", "breaks", "retired_reason", "retired_utc", "source")}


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
                 atr_seed: Optional[float] = None, session_counts: Optional[List[int]] = None,
                 extra_pivots: Optional[List[Tuple[int, bool, float, float]]] = None) -> Tuple[List[Zone], List[dict]]:
    """Walk HTF bars in time order. Returns zones and a timeline of events (confirmations, activations, breaks).
    Seed zones may be ACTIVE or CANDIDATE; their rejection indices and last_touch_session are relative to bar 0 / session 0
    (negative = before the first bar).
    Code v2: `session_counts[i]` is what bar i adds to the STALE clock (see `session_clock`); the default adds 1 per new
    date. `extra_pivots` are seam pivots (index q in -R..L-1, is_high, price, ATR14 at the pivot) found by TradingView;
    each is handled at bar q + R like any confirmed pivot."""
    if session_counts is not None and len(session_counts) != len(bars):
        raise ValueError("session_counts must have one entry per bar")
    left, right = PIVOT[tf]
    extra: Dict[Tuple[int, bool], Tuple[float, float]] = {}
    for q, is_high, price, a_q in extra_pivots or []:
        if not -right <= q <= left - 1:
            raise ValueError(f"seam pivot index {q} outside -{right}..{left - 1}")
        extra[(q, bool(is_high))] = (price, a_q)
    atr = atr14(bars) if atr_seed is None else atr14_continued(bars, atr_seed)
    ph = set(pivots(bars, left, right, True))
    pl = set(pivots(bars, left, right, False))
    zones: List[Zone] = list(seed or [])
    timeline = []
    sessions_seen = 0
    last_date = None
    for i, b in enumerate(bars):
        if session_counts is not None:                                   # code v2, audit item 4
            sessions_seen += session_counts[i]
        elif b["date"] != last_date:
            sessions_seen += 1
            last_date = b["date"]
        a = atr[i]
        # 1) breaks and touches on this bar's close (only zones active before this bar)
        if a:
            for z in zones:
                if z.state == "CANDIDATE":                                  # code v2, audit item 15
                    if (z.role == "RESISTANCE" and b["close"] >= z.top + BREAK_ATR * a) or \
                       (z.role == "SUPPORT" and b["close"] <= z.bottom - BREAK_ATR * a):
                        z.state, z.retired_reason, z.retired_utc = "RETIRED", "CANDIDATE_BROKEN", b["end_utc"]
                        timeline.append({"t": b["end_utc"], "event": "RETIRED", "zid": z.zid, "reason": "CANDIDATE_BROKEN"})
                    continue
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
                        z.state, z.retired_reason, z.retired_utc = "RETIRED", "BROKEN_BACK", b["end_utc"]
                    else:
                        z.flipped = True
                        z.role = "SUPPORT" if direction == 1 else "RESISTANCE"
                elif z.last_touch_session is not None and sessions_seen - z.last_touch_session > STALE_SESSIONS:
                    z.state, z.retired_reason, z.retired_utc = "RETIRED", "STALE", b["end_utc"]
                    timeline.append({"t": b["end_utc"], "event": "RETIRED", "zid": z.zid, "reason": "STALE"})   # code v2, item 3
        # 2) pivots confirmed at this bar (pivot index i - right)
        p = i - right
        for high, s in ((True, ph), (False, pl)):
            if (p, high) in extra:                                          # code v2: seam pivot from TradingView
                price, a_p = extra[(p, high)]
                pdate = bars[p]["date"] if p >= 0 else "seam before first bar"
            elif p < 0 or p not in s or atr[p] is None:
                continue
            else:
                price, a_p, pdate = (bars[p]["high"] if high else bars[p]["low"]), atr[p], bars[p]["date"]
            role = "RESISTANCE" if high else "SUPPORT"
            tol = TOL_ATR * a_p
            match = None
            for z in zones:
                if z.state == "RETIRED" or z.role != role or z.flipped:
                    continue
                if max(z.top, price) - min(z.bottom, price) <= tol and p - z.rejections[-1][0] >= SEP_BARS:   # v2, item 13
                    match = z
                    break
            if match is None:
                z = Zone(f"{tf}-{role[0]}-{pdate}-{len(zones)}", tf, role, price, price, role, [(p, pdate, price)])
                z.last_touch_session = sessions_seen
                zones.append(z)
                continue
            match.rejections.append((p, pdate, price))
            match.top, match.bottom = max(match.top, price), min(match.bottom, price)
            match.last_touch_session = sessions_seen
            if match.state == "CANDIDATE" and len(match.rejections) >= 2:
                match.state, match.active_from, match.active_from_utc = "ACTIVE", b["date"], b["end_utc"]
                timeline.append({"t": b["end_utc"], "event": "ACTIVE", "zid": match.zid})
    return zones, timeline


def session_clock(bars: List[dict], tf: str, session_dates: List[str]) -> List[int]:
    """Code v2 (audit item 4): what each bar adds to the STALE clock, as TradingView counts it.
    - 4h: exchange sessions in `session_dates` (ISO dates, admitted or not; qqq_mtf_data refuses early closes, so they
      have no bars but still count): at the first bar of a date, the sessions after the previous bar's date up to this
      date (a refused day counts at the next bar); 0 on later bars of the same date; bar 0 adds 1.
    - 1W: 1 per weekly bar (owner ruling 2026-11-30, DEFINITIONS_v2: weekly levels retire after 120 weekly bars)."""
    from bisect import bisect_right          # local import keeps the module header identical to the frozen detector
    dates = sorted(set(session_dates))
    out: List[int] = []
    if tf == "1W":
        return [1] * len(bars)
    for i, b in enumerate(bars):
        if i == 0:
            out.append(1)
        elif b["date"] != bars[i - 1]["date"]:
            out.append(bisect_right(dates, b["date"]) - bisect_right(dates, bars[i - 1]["date"]))
        else:
            out.append(0)
    return out


def active_at(zones: List[Zone], t_utc: int) -> List[Zone]:
    """Zones ACTIVE (and not yet retired or broken back) at time t, with their role at t."""
    out = []
    for z in zones:
        if z.active_from_utc is None or z.active_from_utc > t_utc:
            continue
        brk = [x for x in z.breaks if x["end_utc"] <= t_utc]
        if len(brk) >= 2:
            continue
        if z.retired_utc is not None and z.retired_utc <= t_utc:      # code v2, audit item 3: STALE retirement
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
    away, in_appr, appr = False, False, None       # code v2, audit item 14: price must first be 0.5 HTF ATR away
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
        if out["approaches"] and in_appr:            # code v2, audit item 2: only an approach open at the break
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
