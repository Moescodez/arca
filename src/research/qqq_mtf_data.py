"""QQQ-PATTERNS-MTF data: QQQ 1-minute Massive pages -> admitted regular-hours sessions -> 5m/15m/1h/4h/1D/1W bars.

- Regular hours only: bar starts 09:30..15:59 ET.
- A session is admitted when at least 385 of its 390 regular-hours minutes are present and its 09:30 minute exists.
  Early closes (about 210 minutes) therefore never pass. Every refused date is recorded with its minute count. Nothing
  is filled or repaired.
- Aggregation is anchored at 09:30:
  - 5m, 15m and 1h bins (the last 1h bar is 15:30–16:00);
  - 4h is 09:30–13:30 and 13:30–16:00;
  - 1D is the session;
  - 1W is the ISO week of the admitted sessions.
- Each bar has: session (the date for 5m/15m/1h; "ALL" for 4h/1D/1W so formations may span sessions), date (the last
  session date in the bar), minute (ET start minute for intraday, -1 otherwise), end_utc (ms), open, high, low, close
  and volume.

Nothing here computes a signal or an outcome.
"""
from __future__ import annotations

import gzip
import json
from collections import OrderedDict, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Tuple
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parents[2]
RAW_DIRS = (ROOT / "data/equity_earlier_v1/raw/QQQ", ROOT / "data/equity_pilot_v1/raw/QQQ", ROOT / "data/equity_qqq_2026_v1/raw/QQQ")
OPEN, CLOSE = 570, 960
MIN_MINUTES = 385
TIMEFRAMES = ("5m", "15m", "1h", "4h", "1D", "1W")
INTRADAY = {"5m": 5, "15m": 15, "1h": 60}


def read_pages(dirs: Iterable[Path] = RAW_DIRS) -> List[dict]:
    rows = []
    for d in dirs:
        for p in sorted(Path(d).glob("page_*.json.gz")):
            rows += json.loads(gzip.decompress(p.read_bytes())).get("results") or []
    return rows


def minutes_by_session(rows: Iterable[dict], start: str, end: str) -> "OrderedDict[str, Dict[int, dict]]":
    """{session date: {ET minute: bar}} for regular-hours minutes inside [start, end]. Duplicates refused."""
    out: Dict[str, Dict[int, dict]] = defaultdict(dict)
    for r in rows:
        t = datetime.fromtimestamp(r["t"] / 1000, timezone.utc).astimezone(ET)
        day, m = t.date().isoformat(), t.hour * 60 + t.minute
        if not (start <= day <= end) or not (OPEN <= m < CLOSE):
            continue
        if m in out[day]:
            if out[day][m]["t"] != r["t"] or out[day][m] != r:
                raise ValueError(f"conflicting duplicate minute {day} {m}")
            continue
        out[day][m] = r
    return OrderedDict(sorted(out.items()))


def admit(sessions: "OrderedDict[str, Dict[int, dict]]") -> Tuple[List[str], List[dict]]:
    admitted, refused = [], []
    for day, mins in sessions.items():
        if len(mins) >= MIN_MINUTES and OPEN in mins:
            admitted.append(day)
        else:
            refused.append({"session": day, "rth_minutes": len(mins), "has_0930": OPEN in mins})
    return admitted, refused


def _bar(rows: List[dict], session: str, day: str, minute: int) -> dict:
    rows = sorted(rows, key=lambda r: r["t"])
    return {"session": session, "date": day, "minute": minute, "start_utc": rows[0]["t"], "end_utc": rows[-1]["t"] + 60_000,
            "open": float(rows[0]["o"]), "high": max(float(r["h"]) for r in rows), "low": min(float(r["l"]) for r in rows),
            "close": float(rows[-1]["c"]), "volume": float(sum(r.get("v", 0) for r in rows))}


def aggregate(sessions: "OrderedDict[str, Dict[int, dict]]", admitted: List[str]) -> Dict[str, List[dict]]:
    bars: Dict[str, List[dict]] = {tf: [] for tf in TIMEFRAMES}
    week: "OrderedDict[tuple, List[dict]]" = OrderedDict()
    for day in admitted:
        mins = sessions[day]
        for tf, k in INTRADAY.items():
            groups: "OrderedDict[int, List[dict]]" = OrderedDict()
            for m in sorted(mins):
                groups.setdefault(OPEN + (m - OPEN) // k * k, []).append(mins[m])
            bars[tf] += [_bar(g, day, day, start) for start, g in groups.items()]
        first = [mins[m] for m in sorted(mins) if m < 810]
        second = [mins[m] for m in sorted(mins) if m >= 810]
        bars["4h"] += [_bar(g, "ALL", day, -1) for g in (first, second) if g]
        allm = [mins[m] for m in sorted(mins)]
        bars["1D"].append(_bar(allm, "ALL", day, -1))
        iso = date.fromisoformat(day).isocalendar()
        week.setdefault((iso[0], iso[1]), []).extend(allm)
    for (_, _), rows in week.items():
        last_day = datetime.fromtimestamp(max(r["t"] for r in rows) / 1000, timezone.utc).astimezone(ET).date().isoformat()
        bars["1W"].append(_bar(rows, "ALL", last_day, -1))
    return bars


def atr14(bars: List[dict]) -> List[float | None]:
    """Wilder ATR(14), the same definition as CAUSAL_PATTERNS_V2."""
    out, atr, seed, prev = [], None, [], None
    for b in bars:
        tr = b["high"] - b["low"] if prev is None else max(b["high"] - b["low"], abs(b["high"] - prev), abs(b["low"] - prev))
        if atr is None:
            seed.append(tr)
            if len(seed) == 14:
                atr = sum(seed) / 14
        else:
            atr = (atr * 13 + tr) / 14
        out.append(atr)
        prev = b["close"]
    return out
