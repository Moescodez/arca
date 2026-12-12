"""FLOWTREND-CL-v1 engine (Sleeve B, discovery only). Pure functions on a normalised minute frame; no data is read at import.

Frozen design: docs/research/flowtrend_cl/SPEC_v1.json (written by scripts/research/flowtrend_cl_freeze.py). Owner
instruction 2026-12-08: "Build and freeze FLOWTREND-CL-v1 as repaired." Source of the rule: the green team's rule F
and its repair pass (reports/research/green_team_2026-12-08/GREEN_BUILDS.md, GREEN_REPAIR_FLOWTREND_CL.md).

Normalised minute frame: one row per traded minute and contract, columns `ts` (minute start, UTC), `instrument_id`,
`open`, `high`, `low`, `close` (dollars, on the 0.01 grid) and `volume`. Everything after `prepare()` is in integer
ticks, so every price comparison is exact and no ratio of prices is ever taken (April 2020 has negative prices).

Layers, in the order a run uses them:
- calendars: `federal_holidays`, `non_decision_reason`, `eia_fallback_calendar` (rules known in advance);
- `guard_frame` / `load_raw`: the end-time and protected-window guards, fail closed;
- `prepare`: trade dates, the held contract (computed here, not the vendor's rank), additive roll offsets, 5-minute
  windows, 1h and 4h trend states, the risk unit, and (only when asked) the minute paths the simulator needs;
- `build_table`: ranks, signals, spacing and twin candidates. Outcome-blind: it holds no price after a decision bar;
- `stage0`: the counts-only gate. It takes a table only and runs with the simulator locked;
- `simulate_trade`, `simulate_baseline`, `run_discovery`: the one discovery run. Its verdict reads the adjusted t,
  whose SE carries the twin sessions that neighbouring signals share (`twin_session_weights`).

Execution mirrors `replay_resting_limit_v2` (src/backtest/replay_resting_limit.py) without importing it, because the
frozen engines hard-code index-futures hours, the $250 cap and the Topstep account:
- entry, lines 65-71: a minute that opens at or through the limit fills; otherwise it must trade `through_ticks = 1`
  beyond the limit. Here the fill price is the limit in both cases (no price improvement, no entry slippage tick);
- fill minute, lines 125-140: a target counts only if the close is a tick beyond it and the stop was not reached.
  Here that rule applies to every fill minute, including fills at the open (the engine applies it to THROUGH fills);
- later minutes, lines 119-122 and src/backtest/replay_engine.py lines 650-665: a target already a tick through at
  the open fills first; a gap through the stop exits at the open; a touched stop exits at the stop and wins a minute
  that also holds the target; a target needs one tick through.
Costs are a flat number of ticks per filled round trip, so exits carry no separate slippage tick.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import math
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from src.data_acquisition import protected

ID = "FLOWTREND-CL-v1"
SLEEVE = "B"
ACQUISITION = "DATA-DATABENTO-CL-FLOWTREND-DISC-v1"
STAGE0_EVENT = "FLOWTREND-CL-v1-STAGE0"
STAGE0_OWNER_GO = "FLOWTREND-CL-v1-STAGE0-OWNER-GO"
ET = ZoneInfo("America/New_York")
TICK = 0.01
TICK_USD_MCL = 1.0
DATA_START = "2010-06-06"
DATA_END_EXCLUSIVE = "2021-06-30T21:00:00Z"
_END = pd.Timestamp(DATA_END_EXCLUSIVE)
APRIL_2020 = (date(2020, 4, 20), date(2020, 4, 21), date(2020, 4, 22))
WARM = 52                       # trend state is 0 on the first 52 bars: the workbench's "53-bar warm-up" (index < 52)
BREAK = (1020, 1080)            # 17:00-18:00 ET: outside the Globex trade date as the spec defines it; rows are dropped
FIRST_BAR, N_BARS = 510, 60     # 5-minute bars ending 08:35 .. 13:30 ET (bar b covers minutes 510 + 5b .. +5)
MIN_NS, HOUR_NS = 60 * 10 ** 9, 3600 * 10 ** 9
SPEC_REL = "docs/research/flowtrend_cl/SPEC_v1.json"
CALENDAR_REL = "configs/calendars/eia_wpsr_fallback_2010_2021_v1.json"
RAW_REL = "data/futures/flowtrend_cl_v1/raw"
FETCH_REL = "scripts/research/flowtrend_cl_fetch.py"
APPROVAL_LINE = "PURCHASE_APPROVAL = "
RAW_COLUMNS = ("ts_event", "instrument_id", "open", "high", "low", "close", "volume")
MAX_INSTRUMENT_SPAN_DAYS = 400

# EIA fallback rule. Bar ends from `skip_from` to `skip_until` (inclusive, ET) are not decision bars.
# The frozen variant is the owner's literal rule. The wide alternative (Thursday and Friday of a holiday week lose the
# whole decision window) is the one-line change EIA_VARIANT = "wide"; it is a new spec, not a setting.
EIA_OWNER_WORDS = "fallback EIA calendar (skipping Wednesday mornings and holiday-week Thursday mornings from 09:00–11:15 ET)"
EIA_HOLIDAY_WEEK_LITERAL = {"holiday_weekdays": [0, 1, 2, 3], "skip_weekdays": [3], "skip_from": "09:00", "skip_until": "11:10"}
EIA_HOLIDAY_WEEK_WIDE = {"holiday_weekdays": [0, 1, 2, 3], "skip_weekdays": [3, 4], "skip_from": "09:00", "skip_until": "13:30"}
EIA_VARIANTS = {"literal": EIA_HOLIDAY_WEEK_LITERAL, "wide": EIA_HOLIDAY_WEEK_WIDE}
EIA_VARIANT = "literal"
EIA_LITERAL_LABEL = ("Under the literal rule, delayed releases at 11:00 or later and Friday releases are not cleared, so the "
                     "dead 'CL EIA initial-reaction momentum' row is not excluded on those days (about 82 Thursdays; the "
                     "0.95 rank cap is the only other guard).")


def eia_rule(variant: str = EIA_VARIANT) -> dict:
    return {"wednesday": {"skip_from": "09:00", "skip_until": "11:10"}, "holiday_week": EIA_VARIANTS[variant]}


EIA_RULE = eia_rule()


@dataclass(frozen=True)
class Params:
    rank_lookback: int = 40
    band_lo_pct: int = 60           # 0.60 <= rank < 0.95, compared as integer counts
    band_hi_pct: int = 95
    first_slot: int = 540           # bar ends 09:00 .. 13:30 ET, every 5 minutes: 55 slots
    last_slot: int = 810
    spacing_min: int = 120
    max_signals: int = 2
    twin_sessions: int = 120
    twin_min: int = 10
    eval_warmup: int = 120          # evaluation starts at the 121st eligible session
    atr_days: int = 14
    r_num: int = 3                  # R = 0.30 x ATR14
    r_den: int = 10
    r_floor_ticks: int = 20
    target_r: int = 2
    rest_min: int = 5
    hold_min: int = 90
    flat_mod: int = 865             # 14:25 ET
    cost_ticks: float = 4.12        # MCL: $2.12 commission + 1 tick slippage a side
    stress_cost_ticks: float = 6.12
    block_sessions: int = 20
    resamples: int = 10_000
    seed: int = 20261208
    t_min: float = 3.0
    risk_usd: float = 400.0

    @property
    def slots(self) -> list[int]:
        return list(range(self.first_slot, self.last_slot + 1, 5))


PARAMS = Params()
NEIGHBOURS = {"rank_lookback_20": {"rank_lookback": 20}, "rank_lookback_80": {"rank_lookback": 80},
              "band_lower_edge_0_50": {"band_lo_pct": 50}, "band_lower_edge_0_70": {"band_lo_pct": 70}}
GATE = {"t_times_sd": 4.2, "assumed_fill_rate": 0.8, "run_at_or_below": 0.20, "withdraw_above": 0.25, "roll_bounds": [110, 150]}


class WindowViolation(PermissionError):
    """A row lies at or after the end of the bought discovery window. Nothing further is read."""


class OutcomeBlindViolation(RuntimeError):
    """The trade simulator was reached from outcome-blind code."""


# ---------------------------------------------------------------------------------------------------------------------
# Calendars (rules known in advance)

def easter(year: int) -> date:
    a, (b, c) = year % 19, divmod(year, 100)
    (d, e), f = divmod(b, 4), (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    x = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * x) // 451
    month, day = divmod(h + x - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _nth(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta((weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last(year: int, month: int, weekday: int) -> date:
    end = date(year + (month == 12), month % 12 + 1, 1) - timedelta(1)
    return end - timedelta((end.weekday() - weekday) % 7)


def _observed(d: date) -> date:
    return d - timedelta(1) if d.weekday() == 5 else d + timedelta(1) if d.weekday() == 6 else d


def federal_holidays(year: int) -> dict[date, str]:
    """Observed dates of the US federal holidays whose calendar date falls in `year` (New Year's Day 2011 is observed on
    2010-12-31). Juneteenth is included from 2021, the year it became law (signed 2021-06-17, observed 2021-06-18)."""
    out = {_observed(date(year, 1, 1)): "New Year's Day", _nth(year, 1, 0, 3): "Martin Luther King Jr. Day",
           _nth(year, 2, 0, 3): "Washington's Birthday", _last(year, 5, 0): "Memorial Day",
           _observed(date(year, 7, 4)): "Independence Day", _nth(year, 9, 0, 1): "Labor Day",
           _nth(year, 10, 0, 2): "Columbus Day", _observed(date(year, 11, 11)): "Veterans Day",
           _nth(year, 11, 3, 4): "Thanksgiving Day", _observed(date(year, 12, 25)): "Christmas Day"}
    if year >= 2021:
        out[_observed(date(year, 6, 19))] = "Juneteenth"
    return out


def holiday_map(start: date, end: date) -> dict[date, str]:
    out = {}
    for year in range(start.year - 1, end.year + 2):
        out.update({d: n for d, n in federal_holidays(year).items() if start <= d <= end})
    return dict(sorted(out.items()))


def non_decision_reason(d: date) -> str | None:
    """Why a trade date is not a decision session, or None. Trend and ATR state keep updating through these dates."""
    if d.weekday() >= 5:
        return "weekend"
    name = {**federal_holidays(d.year), **federal_holidays(d.year + 1)}.get(d)
    if name:
        return f"federal holiday: {name}"
    if d == easter(d.year) - timedelta(2):
        return "Good Friday"
    if d == _nth(d.year, 11, 3, 4) + timedelta(1):
        return "day after Thanksgiving"
    if (d.month, d.day) == (12, 24):
        return "24 December"
    if d in APRIL_2020:
        return "April 2020 negative-price dates"
    return None


def eia_fallback_calendar(start: date, end: date, rule: dict = EIA_RULE) -> list[dict]:
    """One row per skipped window: date, skip_from, skip_until (bar ends, ET, inclusive), reason. By rule only: no
    release time was looked up, so shutdown and weather delays are not captured."""
    holidays, rows, d = holiday_map(start - timedelta(7), end + timedelta(7)), [], start
    wed, week = rule["wednesday"], rule["holiday_week"]
    while d <= end:
        if d.weekday() == 2:
            rows.append({"date": d.isoformat(), "skip_from": wed["skip_from"], "skip_until": wed["skip_until"],
                         "reason": "Wednesday: standard 10:30 ET release"})
        if d.weekday() in week["skip_weekdays"]:
            monday = d - timedelta(d.weekday())
            hits = [monday + timedelta(k) for k in week["holiday_weekdays"] if monday + timedelta(k) in holidays]
            if hits:
                rows.append({"date": d.isoformat(), "skip_from": week["skip_from"], "skip_until": week["skip_until"],
                             "reason": f"holiday week ({hits[0].isoformat()} {holidays[hits[0]]}): delayed release"})
        d += timedelta(1)
    return rows


def calendar_document(rule: dict = EIA_RULE) -> dict:
    """The frozen calendar file's content. Deterministic, so its hash can be reproduced from this module."""
    start, end = date.fromisoformat(DATA_START), date(2021, 6, 30)
    days = [start + timedelta(k) for k in range((end - start).days + 1)]
    variant = next((name for name in EIA_VARIANTS if rule == eia_rule(name)), "custom")
    return {"id": "eia_wpsr_fallback_2010_2021_v1", "for": ID, "generated_by": "src/research/flowtrend_cl.calendar_document",
            "coverage": [start.isoformat(), end.isoformat()], "timezone": "America/New_York",
            "columns": "date, skip_from, skip_until (5-minute bar ends, inclusive), reason", "variant": variant, "rule": rule,
            "owner_words": EIA_OWNER_WORDS,
            "label": "Fallback by rule, not a release archive. Shutdown and weather delays are not captured."
                     + (" " + EIA_LITERAL_LABEL if variant == "literal" else ""),
            "federal_holidays_observed": {d.isoformat(): n for d, n in holiday_map(start, end).items()},
            "non_decision_weekdays": {d.isoformat(): r for d in days if d.weekday() < 5 and (r := non_decision_reason(d))},
            "rows": eia_fallback_calendar(start, end, rule)}


def _mod(text: str) -> int:
    return int(text[:2]) * 60 + int(text[3:5])


# ---------------------------------------------------------------------------------------------------------------------
# Guards and loading

def guard_frame(minute: pd.DataFrame) -> pd.DataFrame:
    """Fail closed before any price is used: every row must lie before the end of the bought discovery window and
    outside every protected window. Returns the frame sorted, with `ts` in UTC nanoseconds."""
    need = ["ts", "instrument_id", "open", "high", "low", "close", "volume"]
    missing = [c for c in need if c not in minute.columns]
    if missing:
        raise ValueError(f"minute frame lacks columns {missing}")
    if not len(minute):
        raise ValueError("empty minute frame")
    ts = pd.DatetimeIndex(pd.to_datetime(minute["ts"], utc=True)).as_unit("ns")
    if ts.max() >= _END:
        raise WindowViolation(f"row at {ts.max().isoformat()} is at or after {DATA_END_EXCLUSIVE}: the validation half "
                              "(2021-07-01..2026-06-30) is unbought and unopened")
    wall = ts.tz_convert(ET).tz_localize(None)
    first = min(ts.min().date(), wall.min().date())
    last = max(ts.max().date(), (wall.max() + pd.Timedelta(hours=6)).date())
    protected.assert_permitted("CL", first, last)
    out = minute[need].copy()
    out["ts"] = ts
    out = out.sort_values(["ts", "instrument_id"], kind="mergesort").reset_index(drop=True)
    if out.duplicated(["ts", "instrument_id"]).any():
        raise ValueError("duplicate (ts, instrument_id) rows")
    return out


def load_raw(folder: Path) -> pd.DataFrame:
    """Databento ohlcv-1m CSV chunks (pretty_px, pretty_ts) -> the normalised minute frame. The timestamp column of
    every chunk is checked against both guards before any price column of that chunk is parsed."""
    files = sorted(Path(folder).glob("ohlcv-1m_*.csv"))
    if not files:
        raise FileNotFoundError(f"no ohlcv-1m_*.csv under {folder}")
    parts = []
    for f in files:
        missing = [c for c in RAW_COLUMNS if c not in pd.read_csv(f, nrows=0).columns]
        if missing:
            raise ValueError(f"{f.name} lacks expected column(s) {missing}; a Databento ohlcv-1m CSV with pretty_px and "
                             f"pretty_ts must carry {list(RAW_COLUMNS)}")
        stamps = pd.DatetimeIndex(pd.to_datetime(pd.read_csv(f, usecols=["ts_event"])["ts_event"], utc=True))
        if not len(stamps):
            raise ValueError(f"{f.name} is empty")
        if stamps.max() >= _END:
            raise WindowViolation(f"{f.name}: row at {stamps.max().isoformat()} is at or after {DATA_END_EXCLUSIVE}")
        protected.assert_permitted("CL", stamps.min().date(), stamps.max().date() + timedelta(1))
        d = pd.read_csv(f, usecols=list(RAW_COLUMNS),
                        dtype={"instrument_id": "int64", "open": "float64", "high": "float64", "low": "float64",
                               "close": "float64", "volume": "int64"})
        if float(d[["open", "high", "low", "close"]].abs().to_numpy().max()) >= 1000:
            raise ValueError(f"{f.name}: prices are not in dollars (expected pretty_px=true)")
        d["ts"] = pd.to_datetime(d.pop("ts_event"), utc=True)
        parts.append(d)
    frame = guard_frame(pd.concat(parts, ignore_index=True))
    assert_instrument_spans(frame)
    return frame


def assert_instrument_spans(frame: pd.DataFrame, max_days: int = MAX_INSTRUMENT_SPAN_DAYS) -> None:
    """Fail closed if any instrument_id spans more than `max_days` calendar days between its first and last row: a
    front-two crude contract trades for a few months, so a longer span means the vendor reused the id, and the
    no-roll-back rule would then refuse a real roll."""
    span = frame.groupby("instrument_id")["ts"].agg(["min", "max"])
    days = (span["max"] - span["min"]).dt.total_seconds() / 86400
    bad = days[days > max_days]
    if len(bad):
        raise ValueError(f"instrument_id reuse suspected: {len(bad)} id(s) span more than {max_days} calendar days "
                         f"(first: {int(bad.index[0])}, {bad.iloc[0]:.0f} days); the held-contract rule cannot be trusted")


def _ticks(px: np.ndarray) -> np.ndarray:
    t = np.rint(px / TICK)
    if np.abs(px - t * TICK).max() > 1e-6:
        raise ValueError("price off the 0.01 tick grid")
    return t.astype(np.int64)


# ---------------------------------------------------------------------------------------------------------------------
# Held contract, bars, trend, risk unit

def held_contracts(day_volume: list[dict[int, float]]) -> list[int | None]:
    """Held instrument per trade date. For date k it is the instrument with the higher total volume on date k-1 among
    those present then; a change is allowed only to an instrument never held before (no roll-back). A tie keeps the
    held instrument when it is among the leaders, else takes the lowest id. The first date has no k-1, so none."""
    held, ever, cur = [], set(), None
    for k in range(len(day_volume)):
        prev = day_volume[k - 1] if k else {}
        if prev:
            top = max(prev.values())
            leaders = sorted(i for i, v in prev.items() if v == top)
            cand = cur if cur in leaders else leaders[0]
            if cand != cur and cand not in ever:
                cur = cand
                ever.add(cand)
        held.append(cur)
    return held


def trend_state(close) -> np.ndarray:
    """+1 when close > EMA20 > EMA50 and EMA50 is above its value 3 bars earlier; mirror for -1; else 0. Each value
    uses bars up to and including its own. Invariant to adding a constant to every close."""
    s = pd.Series(np.asarray(close, dtype=float))
    e20, e50 = s.ewm(span=20, adjust=False).mean(), s.ewm(span=50, adjust=False).mean()
    back = e50.shift(3)
    state = np.where((s > e20) & (e20 > e50) & (e50 > back), 1, np.where((s < e20) & (e20 < e50) & (e50 < back), -1, 0))
    state[:WARM] = 0
    return state.astype(np.int64)


def _bars(key: np.ndarray, close: np.ndarray, end: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Bars from rows in time order: (bar end in UTC ns, trend state, roll-adjusted close). `key` is constant within a
    bar. A bar still forming when the data ends is listed too; `_asof` never selects a bar before its end."""
    if not len(key):
        return np.empty(0, np.int64), np.empty(0, np.int64), np.empty(0, float)
    last = np.r_[key[1:] != key[:-1], True]
    return end[last].astype(np.int64), trend_state(close[last]), close[last]


def _asof(ends: np.ndarray, values: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Value at the last bar whose end is at or before t (0 when there is none)."""
    if not len(ends):
        return np.zeros(t.shape, values.dtype)
    idx = np.searchsorted(ends, t, side="right") - 1
    return np.where(idx >= 0, values[np.clip(idx, 0, None)], 0)


@dataclass
class Prepared:
    dates: np.ndarray                 # trade dates that have rows (datetime64[D])
    reasons: list                     # non-decision reason per date, or None
    held: np.ndarray                  # held instrument per date, -1 = none
    held_present: np.ndarray          # the held instrument has rows on the date (read only for completed dates)
    offset: np.ndarray                # cumulative roll gap in ticks, as of each date
    rolls: list
    r_ticks: np.ndarray               # risk unit in ticks, 0 = undefined
    open5: np.ndarray                 # [date, bar] held-contract 5-minute open, NaN when the bar does not exist
    close5: np.ndarray
    vol5: np.ndarray                  # [date, bar] volume summed over every contract
    h1: tuple
    h4: tuple
    dropped_break_rows: int
    minutes: dict = field(default_factory=dict)   # date index -> (mod, open, high, low, close) lists, 09:00..14:25
    has_minutes: bool = False


def prepare(minute: pd.DataFrame, with_minutes: bool = True) -> Prepared:
    """Everything known at each decision time, from the normalised minute frame. With `with_minutes=False` the result
    holds no minute path, so nothing downstream can simulate a trade (stage 0 uses that)."""
    df = guard_frame(minute)
    ts = pd.DatetimeIndex(df["ts"])
    wall = ts.tz_convert(ET).tz_localize(None)
    mod = (wall.hour * 60 + wall.minute).to_numpy().astype(np.int64)
    keep = (mod < BREAK[0]) | (mod >= BREAK[1])
    dropped = int((~keep).sum())
    df, ts, wall, mod = df[keep], ts[keep], wall[keep], mod[keep]
    dates, di = np.unique((wall + pd.Timedelta(hours=6)).normalize().to_numpy().astype("datetime64[D]"), return_inverse=True)
    n = len(dates)
    iid = df["instrument_id"].to_numpy(np.int64)
    px = {k: _ticks(df[k].to_numpy(float)) for k in ("open", "high", "low", "close")}
    vol = df["volume"].to_numpy(float)
    ts_ns = ts.asi8

    per = pd.DataFrame({"di": di, "iid": iid, "vol": vol, "close": px["close"]}).groupby(["di", "iid"], sort=True).agg(
        vol=("vol", "sum"), last=("close", "last"))
    day_volume, last_close = [dict() for _ in range(n)], {}
    for (d_, i_), v_, c_ in zip(per.index, per["vol"].to_numpy(), per["last"].to_numpy()):
        day_volume[d_][int(i_)] = float(v_)
        last_close[(int(d_), int(i_))] = int(c_)
    held_list = held_contracts(day_volume)
    offset, rolls, cum = np.zeros(n, np.int64), [], 0
    for k in range(1, n):
        old, new = held_list[k - 1], held_list[k]
        if old is not None and new != old:
            j = next(x for x in range(k - 1, -1, -1) if (x, old) in last_close)
            gap = last_close[(k - 1, new)] - last_close[(j, old)]
            cum += gap
            rolls.append({"trade_date": str(dates[k]), "old": old, "new": new, "gap_ticks": int(gap), "irregular": j != k - 1})
        offset[k] = cum
    held = np.array([-1 if h is None else h for h in held_list], np.int64)
    held_present = np.array([(k, int(held[k])) in last_close for k in range(n)], bool)
    hm = held[di] == iid

    in5 = (mod >= FIRST_BAR) & (mod < FIRST_BAR + 5 * N_BARS)
    key5 = di * N_BARS + (mod - FIRST_BAR) // 5
    vol5 = np.bincount(key5[in5], weights=vol[in5], minlength=n * N_BARS).reshape(n, N_BARS)
    sel = in5 & hm
    k5 = key5[sel]
    open5, close5 = np.full(n * N_BARS, np.nan), np.full(n * N_BARS, np.nan)
    if len(k5):
        first = np.r_[True, k5[1:] != k5[:-1]]
        open5[k5[first]] = px["open"][sel][first]
        close5[k5[np.r_[first[1:], True]]] = px["close"][sel][np.r_[first[1:], True]]

    hs = np.flatnonzero(hm)
    adj = (px["close"][hs] - offset[di[hs]]).astype(float)
    hour = ts_ns[hs] // HOUR_NS
    h1 = _bars(hour, adj, (hour + 1) * HOUR_NS)
    since = (mod[hs] - BREAK[1]) % 1440
    k4 = since // 240
    h4 = _bars(di[hs] * 6 + k4, adj, ts_ns[hs] - since * MIN_NS + np.minimum((k4 + 1) * 240, 1380) * MIN_NS)

    r_ticks = np.zeros(n, np.int64)
    if len(hs):
        day = pd.DataFrame({"di": di[hs], "h": px["high"][hs], "l": px["low"][hs], "c": px["close"][hs]}).groupby("di").agg(
            h=("h", "max"), l=("l", "min"), c=("c", "last"))
        rows, trs, prev_close = {int(k): (int(r.h), int(r.l), int(r.c)) for k, r in day.iterrows()}, [], None
        for k in range(n):
            if len(trs) >= PARAMS.atr_days:
                r_ticks[k] = risk_unit_ticks(trs[-PARAMS.atr_days:])
            if k in rows:
                h, lo, c = (v - int(offset[k]) for v in rows[k])
                if prev_close is not None:
                    trs.append(max(h - lo, abs(h - prev_close), abs(lo - prev_close)))
                prev_close = c

    reasons = [non_decision_reason(d) for d in dates.astype(object)]
    out = Prepared(dates=dates, reasons=reasons, held=held, held_present=held_present, offset=offset, rolls=rolls,
                   r_ticks=r_ticks, open5=open5.reshape(n, N_BARS), close5=close5.reshape(n, N_BARS), vol5=vol5,
                   h1=h1, h4=h4, dropped_break_rows=dropped, has_minutes=with_minutes)
    if with_minutes:
        idx = np.flatnonzero(hm & (mod >= PARAMS.first_slot) & (mod <= PARAMS.flat_mod))
        if len(idx):
            dsel = di[idx]
            cuts = np.flatnonzero(np.r_[True, dsel[1:] != dsel[:-1], True])
            for a, b in zip(cuts[:-1], cuts[1:]):
                r = idx[a:b]
                out.minutes[int(dsel[a])] = (mod[r].tolist(), px["open"][r].tolist(), px["high"][r].tolist(),
                                             px["low"][r].tolist(), px["close"][r].tolist())
    return out


def risk_unit_ticks(true_ranges_ticks, p: Params = PARAMS) -> int:
    """R = max(floor, ceil(0.30 x mean true range)) in ticks, in integer arithmetic."""
    total, count = int(sum(true_ranges_ticks)), len(true_ranges_ticks)
    return max(p.r_floor_ticks, -(-p.r_num * total // (p.r_den * count)))


# ---------------------------------------------------------------------------------------------------------------------
# Decision table: ranks, signals, spacing, twin candidates (outcome-blind)

@dataclass
class Table:
    params: Params
    dates: np.ndarray
    reasons: list
    session_ok: np.ndarray     # completed-date eligibility: decision date, held contract present, R defined
    prior_ok: np.ndarray       # eligible sessions strictly before each date
    eligible: np.ndarray       # [date, slot]: decision date, held contract, R defined, not EIA-skipped, W complete
    eia: np.ndarray
    complete: np.ndarray
    v30: np.ndarray
    m30: np.ndarray
    limit: np.ndarray
    d1: np.ndarray
    d4: np.ndarray
    D: np.ndarray
    r_ticks: np.ndarray
    held: np.ndarray
    cnt_v: np.ndarray          # count of the previous `rank_lookback` eligible sessions strictly below; -1 = undefined
    cnt_m: np.ndarray
    signal: np.ndarray
    clean: np.ndarray
    twins: dict                # (date index, slot index) of each clean signal -> list of twin date indices, or None
    meta: dict
    trend_ref: dict            # end (UTC ns) and adjusted close of the 1h and 4h bar each decision used; audit only


def decision_times_ns(dates: np.ndarray, slots: list[int]) -> np.ndarray:
    base = pd.DatetimeIndex(dates.astype("datetime64[ns]"))
    out = np.empty((len(dates), len(slots)), np.int64)
    for j, s in enumerate(slots):
        out[:, j] = (base + pd.Timedelta(minutes=s)).tz_localize(ET).tz_convert("UTC").as_unit("ns").asi8
    return out


def eia_mask(dates: np.ndarray, rows: list[dict], slots: list[int]) -> np.ndarray:
    index = {str(d): k for k, d in enumerate(dates)}
    mask, s = np.zeros((len(dates), len(slots)), bool), np.array(slots)
    for row in rows:
        k = index.get(row["date"])
        if k is not None:
            mask[k] |= (s >= _mod(row["skip_from"])) & (s <= _mod(row["skip_until"]))
    return mask


def _rank_counts(x: np.ndarray, eligible: np.ndarray, lookback: int) -> np.ndarray:
    out = np.full(x.shape, -1, np.int64)
    for j in range(x.shape[1]):
        e = np.flatnonzero(eligible[:, j])
        if len(e) <= lookback:
            continue
        v = x[e, j]
        past = np.lib.stride_tricks.sliding_window_view(v, lookback)[:-1]
        out[e[lookback:], j] = (past < v[lookback:, None]).sum(axis=1)
    return out


def twin_candidates(eligible_idx: np.ndarray, d_col: np.ndarray, i: int, side: int, p: Params = PARAMS) -> list[int] | None:
    """Date indices of the twin bars for a signal on date i: every eligible session among the previous
    `twin_sessions` at this slot whose own D equals `side`, extended further back until `twin_min` exist. None when
    all history holds fewer. Uses only sessions before i."""
    pos = int(np.searchsorted(eligible_idx, i))
    start = max(0, pos - p.twin_sessions)
    window = eligible_idx[start:pos]
    cands = window[d_col[window] == side]
    if len(cands) < p.twin_min:
        older = eligible_idx[:start]
        older = older[d_col[older] == side]
        cands = np.r_[older[len(older) - min(len(older), p.twin_min - len(cands)):], cands]
    return None if len(cands) < p.twin_min else [int(k) for k in cands]


def build_table(prep: Prepared, eia_rows: list[dict], p: Params = PARAMS) -> Table:
    slots, n = p.slots, len(prep.dates)
    ns = len(slots)
    lead = (p.first_slot - FIRST_BAR) // 5 - 1          # bar index of slot 0 (the bar ending 09:00)
    exists = ~np.isnan(prep.open5)
    cs = np.cumsum(np.c_[np.zeros((n, 1)), exists], axis=1)
    cv = np.cumsum(np.c_[np.zeros((n, 1)), prep.vol5], axis=1)
    j = np.arange(ns) + lead
    complete = (cs[:, j + 1] - cs[:, j - 5]) == 6
    v30 = cv[:, j + 1] - cv[:, j - 5]
    with np.errstate(invalid="ignore"):
        m30 = prep.close5[:, j] - prep.open5[:, j - 5]
    limit = prep.close5[:, j]
    decision = np.array([r is None for r in prep.reasons], bool)
    base = decision & (prep.held >= 0) & (prep.r_ticks > 0)
    eia = eia_mask(prep.dates, eia_rows, slots)
    eligible = base[:, None] & ~eia & complete
    session_ok = base & prep.held_present
    prior_ok = np.r_[0, np.cumsum(session_ok)[:-1]].astype(np.int64)
    t = decision_times_ns(prep.dates, slots)
    d1, d4 = _asof(prep.h1[0], prep.h1[1], t), _asof(prep.h4[0], prep.h4[1], t)
    D = np.where(d1 == d4, d1, 0)
    trend_ref = {"h1_end": _asof(prep.h1[0], prep.h1[0], t), "h1_close": _asof(prep.h1[0], prep.h1[2], t),
                 "h4_end": _asof(prep.h4[0], prep.h4[0], t), "h4_close": _asof(prep.h4[0], prep.h4[2], t)}
    if (trend_ref["h1_end"] > t).any() or (trend_ref["h4_end"] > t).any():
        raise RuntimeError("look-ahead: a trend bar was used before its end")
    cnt_v = _rank_counts(v30, eligible, p.rank_lookback)
    cnt_m = _rank_counts(np.abs(np.nan_to_num(m30)), eligible, p.rank_lookback)
    lo, hi = p.band_lo_pct * p.rank_lookback, p.band_hi_pct * p.rank_lookback
    band = (cnt_v * 100 >= lo) & (cnt_v * 100 < hi) & (cnt_m * 100 >= lo) & (cnt_m * 100 < hi) & (cnt_v >= 0) & (cnt_m >= 0)
    side = np.sign(np.nan_to_num(m30)).astype(np.int64)
    signal = eligible & band & (D != 0) & (side == D) & (prior_ok >= p.eval_warmup)[:, None]
    clean = np.zeros_like(signal)
    for i in np.flatnonzero(signal.any(axis=1)):
        count, last = 0, None
        for k in np.flatnonzero(signal[i]):
            if count >= p.max_signals:
                break
            if last is None or slots[k] - last >= p.spacing_min:
                clean[i, k] = True
                count, last = count + 1, slots[k]
    eligible_idx = [np.flatnonzero(eligible[:, k]) for k in range(ns)]
    twins = {(int(i), int(k)): twin_candidates(eligible_idx[k], D[:, k], int(i), int(D[i, k]), p) for i, k in zip(*np.nonzero(clean))}
    meta = {"rolls": prep.rolls, "dropped_break_rows": prep.dropped_break_rows,
            "held_absent_dates": int((decision & (prep.held >= 0) & ~prep.held_present).sum()),
            "no_held_dates": int((decision & (prep.held < 0)).sum()),
            "r_undefined_dates": int((decision & (prep.held >= 0) & prep.held_present & (prep.r_ticks <= 0)).sum())}
    return Table(params=p, dates=prep.dates, reasons=prep.reasons, session_ok=session_ok, prior_ok=prior_ok,
                 eligible=eligible, eia=eia, complete=complete, v30=v30, m30=m30, limit=limit, d1=d1, d4=d4, D=D,
                 r_ticks=prep.r_ticks, held=prep.held, cnt_v=cnt_v, cnt_m=cnt_m, signal=signal, clean=clean, twins=twins, meta=meta,
                 trend_ref=trend_ref)


def tested_signals(table: Table) -> list[tuple[int, int]]:
    """Clean signals that have at least `twin_min` twin candidates, in time order."""
    return sorted(key for key, cands in table.twins.items() if cands is not None)


# ---------------------------------------------------------------------------------------------------------------------
# Stage 0: counts-only gate

_SIM_LOCKED = False


@contextmanager
def outcome_blind():
    """Inside this block the simulator refuses to run."""
    global _SIM_LOCKED
    before, _SIM_LOCKED = _SIM_LOCKED, True
    try:
        yield
    finally:
        _SIM_LOCKED = before


def lock_simulator() -> None:
    """One-way lock for the life of the process (the stage-0 script calls it before any data is read)."""
    global _SIM_LOCKED
    _SIM_LOCKED = True


def _unlocked() -> None:
    if _SIM_LOCKED:
        raise OutcomeBlindViolation("the trade simulator is locked: stage 0 reads no fill, exit or later price")


def gate_delta(n: int, n_tw: float) -> float:
    """Effect (in R) the test has an even chance of detecting: 3.0 x 1.4R x sqrt(1/(0.8 n) + 1/N_tw)."""
    if n <= 0 or n_tw <= 0:
        return math.inf
    return GATE["t_times_sd"] * math.sqrt(1 / (GATE["assumed_fill_rate"] * n) + 1 / n_tw)


def gate_verdict(delta: float) -> str:
    if delta <= GATE["run_at_or_below"]:
        return "RUN"
    return "WITHDRAW" if delta > GATE["withdraw_above"] else "OWNER_DECIDES"


def twin_session_weights(twin_sessions: list[list[int]]) -> dict:
    """How much independent twin information a set of signals has. `twin_sessions[i]` lists the sessions holding
    signal i's K_i twins (one twin per session). w_s = sum of 1/K_i over the signals with a twin in session s, and
    N_eff = P^2 / sum of w_s^2 with P signals: P x K when no session is shared, K when every signal uses the same K."""
    weights: dict[int, float] = {}
    for sessions in twin_sessions:
        for s in sessions:
            weights[s] = weights.get(s, 0.0) + 1.0 / len(sessions)
    pairs, sum_w2 = len(twin_sessions), sum(w * w for w in weights.values())
    return {"signals": pairs, "weights": weights, "sum_w2": sum_w2, "n_eff": pairs * pairs / sum_w2 if sum_w2 > 0 else 0.0}


def thinned_twin_count(bars: set[tuple[int, int]], slots: list[int], spacing: int) -> int:
    """Report only. Distinct twin bars, thinned within each session so that kept bars are at least `spacing` minutes apart."""
    by_date: dict[int, list[int]] = {}
    for k, j in bars:
        by_date.setdefault(k, []).append(slots[j])
    kept = 0
    for times in by_date.values():
        last = None
        for s in sorted(times):
            if last is None or s - last >= spacing:
                kept, last = kept + 1, s
    return kept


def _quantiles(x) -> dict:
    x = np.asarray(x, float)
    if not len(x):
        return {}
    q = np.quantile(x, [0.05, 0.25, 0.5, 0.75, 0.95])
    return {"min": float(x.min()), "p05": float(q[0]), "p25": float(q[1]), "p50": float(q[2]), "p75": float(q[3]),
            "p95": float(q[4]), "max": float(x.max())}


def stage0(table: Table, roll_bounds: tuple[int, int] | None = tuple(GATE["roll_bounds"])) -> dict:
    """Counts only. Reads the decision table and nothing else; the simulator is locked while it runs."""
    with outcome_blind():
        p, slots = table.params, table.params.slots
        rolls = table.meta["rolls"]
        roll_ok = roll_bounds is None or roll_bounds[0] <= len(rolls) <= roll_bounds[1]
        out = {"id": ID, "stage": "0: outcome-blind counts. No fill, exit or price after a decision bar is read.",
               "window": {"first_trade_date": str(table.dates[0]), "last_trade_date": str(table.dates[-1]),
                          "trade_dates_with_rows": int(len(table.dates)), "rows_dropped_17_18_et": table.meta["dropped_break_rows"]},
               "rolls": {"count": len(rolls), "irregular": sum(r["irregular"] for r in rolls),
                         "bounds": list(roll_bounds) if roll_bounds else None, "within_bounds": bool(roll_ok),
                         "gap_ticks": _quantiles([r["gap_ticks"] for r in rolls])}}
        if not roll_ok:
            out["gate"] = {"verdict": "STOP_ROLL_COUNT_OUT_OF_RANGE",
                           "note": "The held-contract series is not trusted, so no signal was counted and no gate line was read."}
            return out
        decision = np.array([r is None for r in table.reasons], bool)
        evaluated = table.session_ok & (table.prior_ok >= p.eval_warmup)
        reasons: dict[str, int] = {}
        for r in table.reasons:
            if r is not None:
                key = r.split(":")[0]
                reasons[key] = reasons.get(key, 0) + 1
        clean = sorted(table.twins)
        tested = tested_signals(table)
        years = [str(table.dates[i])[:4] for i, _ in tested]
        sides = [int(table.D[i, j]) for i, j in tested]
        twin_bars = {(k, j) for (i, j) in tested for k in table.twins[(i, j)]}
        sizes = [len(table.twins[key]) for key in tested]
        extended = sum(1 for (i, j) in tested
                       if table.twins[(i, j)][0] < _window_start(table, i, j))
        n, n_tw = len(tested), round(twin_session_weights([table.twins[key] for key in tested])["n_eff"], 6)
        delta = gate_delta(n, n_tw)
        r_eval = table.r_ticks[evaluated]
        removable = decision[:, None] & (table.held >= 0)[:, None] & (table.r_ticks > 0)[:, None] & table.complete
        out.update({
            "sessions": {"decision_dates": int(decision.sum()), "eligible_sessions": int(table.session_ok.sum()),
                         "evaluated_sessions": int(evaluated.sum()),
                         "non_decision_dates_by_reason": dict(sorted(reasons.items())),
                         "ineligible_decision_dates": {"no_held_contract": table.meta["no_held_dates"],
                                                       "held_contract_has_no_rows": table.meta["held_absent_dates"],
                                                       "risk_unit_undefined": table.meta["r_undefined_dates"]}},
            "eia_rule": {"decision_bars_in_skipped_windows": int((table.eia & decision[:, None]).sum()),
                         "otherwise_eligible_bars_removed": int((table.eia & removable).sum()),
                         "share_of_otherwise_eligible_bars": _ratio(int((table.eia & removable).sum()), int(removable.sum()))},
            "signals": {"band_and_trend_bars_before_spacing": int(table.signal.sum()), "clean_signals": len(clean),
                        "dropped_fewer_than_10_twins": len(clean) - n, "n": n,
                        "per_evaluated_session": _ratio(n, int(evaluated.sum())),
                        "by_year": {y: years.count(y) for y in sorted(set(years))},
                        "by_side": {"long": sides.count(1), "short": sides.count(-1)},
                        "by_slot": {_hhmm(slots[j]): c for j, c in sorted(_count(j for _, j in tested).items())}},
            "twins": {"candidates_total": int(sum(sizes)), "per_signal": _quantiles(sizes), "signals_extended_beyond_120": extended,
                      "distinct_bars": len(twin_bars),
                      "thinned_distinct_bars_report_only": thinned_twin_count(twin_bars, slots, p.spacing_min),
                      "N_tw": n_tw, "N_tw_definition": "n^2 / sum of w_s^2 on twin candidates, w_s = sum of 1/K_i over "
                                                       "the signals with a twin candidate in session s"},
            "risk_unit": {"r_ticks_evaluated_sessions": _quantiles(r_eval),
                          "share_at_20_tick_floor": _ratio(int((r_eval == p.r_floor_ticks).sum()), len(r_eval)),
                          "r_ticks_at_signals": _quantiles([table.r_ticks[i] for i, _ in tested]),
                          "mcl_contracts_at_400_usd": _quantiles(np.floor(p.risk_usd / (np.maximum(r_eval, 1) * TICK_USD_MCL))),
                          "cost_r_at_median": _ratio(p.cost_ticks, float(np.median(r_eval))) if len(r_eval) else None},
            "gate": {"formula": "delta50 = 4.2 x sqrt(1/(0.8 n) + 1/N_tw)", "n": n, "N_tw": n_tw,
                     "delta50_R": None if math.isinf(delta) else round(delta, 6), "run_at_or_below": GATE["run_at_or_below"],
                     "withdraw_above": GATE["withdraw_above"], "verdict": gate_verdict(delta)}})
        return out


def _window_start(table: Table, i: int, j: int) -> int:
    e = np.flatnonzero(table.eligible[:, j])
    pos = int(np.searchsorted(e, i))
    return int(e[max(0, pos - table.params.twin_sessions)]) if pos else i


def _ratio(a, b):
    return None if not b else round(float(a) / float(b), 6)


def _count(items) -> dict:
    out: dict = {}
    for x in items:
        out[x] = out.get(x, 0) + 1
    return out


def _hhmm(mod: int) -> str:
    return f"{mod // 60:02d}:{mod % 60:02d}"


# ---------------------------------------------------------------------------------------------------------------------
# Trade simulator (never reached from stage 0)

def simulate_trade(mins, slot: int, side: int, limit: int, r_ticks: int, p: Params = PARAMS) -> dict:
    """One bracket trade on a session's held-contract minutes (lists: minute of day ET, open, high, low, close, in
    ticks). The limit rests for the `rest_min` minutes starting at `slot`. Returns the fill and exit; no cost."""
    _unlocked()
    if not mins:
        return {"filled": False}
    mod, o, h, lo, c = mins
    stop, target = limit - side * r_ticks, limit + side * p.target_r * r_ticks
    n, i, kind = len(mod), bisect.bisect_left(mins[0], slot), None
    while i < n and mod[i] < slot + p.rest_min and mod[i] < p.flat_mod:
        if side * (o[i] - limit) <= 0:
            kind = "AT_OPEN"
            break
        if (lo[i] <= limit - 1) if side == 1 else (h[i] >= limit + 1):
            kind = "THROUGH"
            break
        i += 1
    if kind is None:
        return {"filled": False}

    def done(k: int, price: int, reason: str) -> dict:
        return {"filled": True, "fill_mod": mod[i], "fill_kind": kind, "exit_mod": mod[k], "exit_price": price,
                "reason": reason, "gross_ticks": side * (price - limit)}

    stop_reached = lo[i] <= stop if side == 1 else h[i] >= stop
    if kind == "AT_OPEN" and side * (o[i] - stop) <= 0:
        return done(i, o[i], "GAP_STOP")
    if stop_reached:
        return done(i, stop, "STOP")
    if side * (c[i] - target) >= 1:
        return done(i, target, "TARGET")
    for k in range(i + 1, n):
        if mod[k] >= p.flat_mod:
            return done(k, o[k], "FLAT_1425") if mod[k] == p.flat_mod else done(k - 1, c[k - 1], "FLAT_LAST_CLOSE")
        if mod[k] >= mod[i] + p.hold_min:
            return done(k, o[k], "TIME_90")
        if side * (o[k] - stop) <= 0:
            return done(k, o[k], "GAP_STOP")
        if side * (o[k] - target) >= 1:
            return done(k, target, "TARGET")
        if (lo[k] <= stop) if side == 1 else (h[k] >= stop):
            return done(k, stop, "STOP")
        if (h[k] >= target + 1) if side == 1 else (lo[k] <= target - 1):
            return done(k, target, "TARGET")
    return done(n - 1, c[n - 1], "FLAT_LAST_CLOSE")


def simulate_baseline(mins, slot: int, side: int, p: Params = PARAMS) -> dict:
    """Direction only: enter at the open of the first minute at or after `slot`, hold `hold_min` minutes, no stop or
    target, flat at 14:25."""
    _unlocked()
    if not mins:
        return {"filled": False}
    mod, o, _, _, c = mins
    n, i = len(mod), bisect.bisect_left(mins[0], slot)
    if i >= n or mod[i] >= p.flat_mod:
        return {"filled": False}
    for k in range(i + 1, n):
        if mod[k] >= p.flat_mod:
            price = o[k] if mod[k] == p.flat_mod else c[k - 1]
            return {"filled": True, "gross_ticks": side * (price - o[i]), "reason": "FLAT_1425"}
        if mod[k] >= mod[i] + p.hold_min:
            return {"filled": True, "gross_ticks": side * (o[k] - o[i]), "reason": "TIME_90"}
    return {"filled": True, "gross_ticks": side * (c[n - 1] - o[i]), "reason": "FLAT_LAST_CLOSE"}


def block_bootstrap_t(values, blocks, n_blocks: int, resamples: int, seed: int) -> dict:
    """t = mean / SE, the SE from resampling whole session blocks with replacement (ratio of sums per resample)."""
    values, blocks = np.asarray(values, float), np.asarray(blocks, np.int64)
    if len(values) < 2 or n_blocks < 2:
        return {"mean": float(values.mean()) if len(values) else None, "se": None, "t": None, "blocks": int(n_blocks)}
    s = np.bincount(blocks, weights=values, minlength=n_blocks)
    c = np.bincount(blocks, minlength=n_blocks).astype(float)
    rng, means = np.random.default_rng(seed), np.empty(resamples)
    for a in range(0, resamples, 1000):
        idx = rng.integers(0, n_blocks, size=(min(1000, resamples - a), n_blocks))
        cs = c[idx].sum(axis=1)
        means[a:a + len(idx)] = np.where(cs > 0, s[idx].sum(axis=1) / np.where(cs > 0, cs, 1.0), np.nan)
    mean, se = float(values.mean()), float(np.nanstd(means, ddof=1))
    return {"mean": mean, "se": se, "t": mean / se if se > 0 else None, "blocks": int(n_blocks),
            "blocks_with_trades": int((c > 0).sum()), "empty_resamples": int(np.isnan(means).sum())}


def _sharpe(daily: np.ndarray) -> float | None:
    sd = float(np.std(daily, ddof=1)) if len(daily) > 1 else 0.0
    return float(np.mean(daily) / sd * math.sqrt(252)) if sd > 0 else None


def run_discovery(prep: Prepared, table: Table, cache: dict | None = None) -> dict:
    """Simulate every tested signal, its twins and its direction-only baseline, and read the frozen statistic."""
    _unlocked()
    if not prep.has_minutes:
        raise OutcomeBlindViolation("prepared without minute paths: this object cannot simulate trades")
    p, slots, cache = table.params, table.params.slots, {} if cache is None else cache
    evaluated = table.session_ok & (table.prior_ok >= p.eval_warmup)
    n_blocks = int(math.ceil(evaluated.sum() / p.block_sessions))
    ledger, twin_sessions = [], []
    for i, j in tested_signals(table):
        side, r, limit = int(table.D[i, j]), int(table.r_ticks[i]), int(table.limit[i, j])
        trade = simulate_trade(prep.minutes.get(i), slots[j], side, limit, r, p)
        base = simulate_baseline(prep.minutes.get(i), slots[j], side, p)
        nets = []
        for k in table.twins[(i, j)]:
            if (k, j) not in cache:
                tw = simulate_trade(prep.minutes.get(k), slots[j], side, int(table.limit[k, j]), int(table.r_ticks[k]), p)
                cache[(k, j)] = (tw["gross_ticks"], int(table.r_ticks[k])) if tw["filled"] else None
            if cache[(k, j)] is not None:
                nets.append(cache[(k, j)])
        twin_sessions.append([k for k in table.twins[(i, j)] if cache[(k, j)] is not None])
        row = {"trade_date": str(table.dates[i]), "slot": _hhmm(slots[j]), "side": side, "limit_ticks": limit, "r_ticks": r,
               "mcl_contracts_at_400_usd": int(p.risk_usd // (r * TICK_USD_MCL)), "block": int((table.prior_ok[i] - p.eval_warmup) // p.block_sessions),
               "date_index": i, "filled": bool(trade["filled"]), "fill_kind": trade.get("fill_kind"), "fill_mod": trade.get("fill_mod"),
               "exit_mod": trade.get("exit_mod"), "exit_reason": trade.get("reason"), "gross_ticks": trade.get("gross_ticks"),
               "twin_candidates": len(table.twins[(i, j)]), "twins_filled": len(nets),
               "baseline_gross_ticks": base.get("gross_ticks") if base["filled"] else None}
        for label, cost in (("", p.cost_ticks), ("_stress", p.stress_cost_ticks)):
            net = (trade["gross_ticks"] - cost) / r if trade["filled"] else None
            twin_mean = float(np.mean([(g - cost) / rk for g, rk in nets])) if nets else None
            row[f"net_r{label}"] = net
            row[f"twin_mean_net_r{label}"] = twin_mean
            row[f"d{label}"] = net - twin_mean if net is not None and twin_mean is not None else None
            row[f"baseline_net_r{label}"] = (base["gross_ticks"] - cost) / r if base["filled"] else None
        ledger.append(row)
    twin_net = [(g - p.cost_ticks) / rk for v in cache.values() if v is not None for g, rk in [v]]
    twin_gross = [g / rk for v in cache.values() if v is not None for g, rk in [v]]

    # Signals within 120 sessions share twin sessions, and 20-session blocks do not carry that covariance. The SE is
    # therefore inflated by sqrt(1 + P / N_eff), N_eff being the effective number of filled-twin sessions.
    weights = twin_session_weights([s for x, s in zip(ledger, twin_sessions) if x["d"] is not None])
    inflation = math.sqrt(1 + weights["signals"] / weights["n_eff"]) if weights["n_eff"] > 0 else None

    def summary(label: str, cost: float) -> dict:
        filled = [x for x in ledger if x["filled"]]
        pairs = [x for x in filled if x[f"d{label}"] is not None]
        net = np.array([x[f"net_r{label}"] for x in filled], float)
        boot = block_bootstrap_t([x[f"d{label}"] for x in pairs], [x["block"] for x in pairs], n_blocks, p.resamples, p.seed)
        adjusted = boot["t"] / inflation if boot["t"] is not None and inflation else None
        base = [x[f"baseline_net_r{label}"] for x in ledger if x[f"baseline_net_r{label}"] is not None]
        daily = np.zeros(len(table.dates))
        for x in filled:
            daily[x["date_index"]] += x[f"net_r{label}"]
        return {"cost_ticks": cost, "mean_net_r": float(net.mean()) if len(net) else None,
                "sd_net_r": float(net.std(ddof=1)) if len(net) > 1 else None,
                "mean_d": boot["mean"], "se_block_bootstrap": boot["se"], "t_unadjusted": boot["t"], "t_adjusted": adjusted,
                "twin_adjustment": {"pairs_P": weights["signals"], "N_eff": weights["n_eff"], "se_inflation": inflation,
                                    "formula": "t_adjusted = mean(d) / (SE_boot x sqrt(1 + P / N_eff)), N_eff = P^2 / sum w_s^2"},
                "bootstrap": boot,
                "baseline_mean_net_r": float(np.mean(base)) if base else None,
                "sharpe_daily_annualised": _sharpe(daily[evaluated])}

    primary, stress = summary("", p.cost_ticks), summary("_stress", p.stress_cost_ticks)
    filled = [x for x in ledger if x["filled"]]
    conditions = {"t_adjusted_at_least_3": primary["t_adjusted"] is not None and primary["t_adjusted"] >= p.t_min,
                  "mean_net_r_positive": primary["mean_net_r"] is not None and primary["mean_net_r"] > 0,
                  "mean_net_r_above_baseline": primary["mean_net_r"] is not None and primary["baseline_mean_net_r"] is not None
                  and primary["mean_net_r"] > primary["baseline_mean_net_r"]}
    s1, s2 = primary["sharpe_daily_annualised"], stress["sharpe_daily_annualised"]
    if s1 is None or s1 <= 0:
        fragility = {"drop_share": None, "label": "not applicable: the Sharpe at the modelled cost is not positive"}
    else:
        drop = 1 - (s2 if s2 is not None else 0.0) / s1
        fragility = {"drop_share": drop, "label": "cost-fragile" if drop > 0.30 else "not cost-fragile"}

    def split(key) -> dict:
        out = {}
        for name in sorted({key(x) for x in ledger}):
            rows = [x for x in ledger if key(x) == name]
            got = [x for x in rows if x["filled"]]
            ds = [x["d"] for x in got if x["d"] is not None]
            out[str(name)] = {"signals": len(rows), "filled": len(got),
                              "mean_net_r": float(np.mean([x["net_r"] for x in got])) if got else None,
                              "mean_d": float(np.mean(ds)) if ds else None}
        return out

    gross = [x["gross_ticks"] / x["r_ticks"] for x in filled]
    unpaired = [x["net_r"] for x in filled if x["d"] is None]
    return {
        "id": ID, "params": asdict(p),
        "verdict": "SUPPORTED_IN_DISCOVERY" if all(conditions.values()) else "NOT_ESTABLISHED",
        "verdict_note": "Discovery support is not validation.",
        "counts": {"clean_signals": len(table.twins), "dropped_fewer_than_10_twins": len(table.twins) - len(ledger),
                   "tested_signals": len(ledger), "filled": len(filled), "unfilled": len(ledger) - len(filled),
                   "fill_rate": _ratio(len(filled), len(ledger)),
                   "filled_without_a_filled_twin": sum(1 for x in filled if x["d"] is None),
                   "pairs_in_statistic": sum(1 for x in filled if x["d"] is not None),
                   "unpaired_mean_net_r": float(np.mean(unpaired)) if unpaired else None,
                   "fill_kinds": _count(x["fill_kind"] for x in filled), "exit_reasons": _count(x["exit_reason"] for x in filled),
                   "baseline_trades": sum(1 for x in ledger if x["baseline_net_r"] is not None),
                   "distinct_twin_trades_filled": len(twin_net), "distinct_twin_bars_simulated": len(cache)},
        "primary": primary, "stress": stress, "conditions": conditions,
        "mean_gross_r": float(np.mean(gross)) if gross else None,
        "twin_trades": {"mean_net_r": float(np.mean(twin_net)) if twin_net else None,
                        "mean_gross_r": float(np.mean(twin_gross)) if twin_gross else None,
                        "sd_net_r": float(np.std(twin_net, ddof=1)) if len(twin_net) > 1 else None},
        "cost_fragility": {"sharpe_at_4_12": s1, "sharpe_at_6_12": s2, **fragility},
        "by_year": split(lambda x: x["trade_date"][:4]), "by_side": split(lambda x: "long" if x["side"] == 1 else "short"),
        "ledger": ledger,
    }


def run_neighbours(prep: Prepared, eia_rows: list[dict], cache: dict | None = None, p: Params = PARAMS) -> dict:
    """Report-only neighbours. They never enter the verdict, and choosing one afterwards is a new, counted trial."""
    out = {}
    for name, change in NEIGHBOURS.items():
        r = run_discovery(prep, build_table(prep, eia_rows, replace(p, **change)), cache)
        out[name] = {"change": change, "tested_signals": r["counts"]["tested_signals"], "filled": r["counts"]["filled"],
                     "mean_net_r": r["primary"]["mean_net_r"], "mean_d": r["primary"]["mean_d"],
                     "t_adjusted": r["primary"]["t_adjusted"], "t_unadjusted": r["primary"]["t_unadjusted"],
                     "label": "report only: not part of the verdict"}
    return out


# ---------------------------------------------------------------------------------------------------------------------
# Freeze pins and registry checks (shared by the stage-0, run and fetch scripts)

def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def approval_normalised_sha(path: Path) -> str:
    """sha256 of the fetch script with its single `PURCHASE_APPROVAL = ...` line set back to None, so recording the
    owner's purchase approval on that one line does not break the pin while every other byte stays pinned."""
    lines = Path(path).read_text().split("\n")
    hits = [k for k, line in enumerate(lines) if line.startswith(APPROVAL_LINE)]
    if len(hits) != 1:
        raise SystemExit(f"{path}: expected exactly one line starting with {APPROVAL_LINE!r}")
    lines[hits[0]] = APPROVAL_LINE + "None"
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def verify_pins(root: Path) -> tuple[dict, str]:
    """The frozen spec and its digest, after checking the spec's own hash and every pinned file. Refuses otherwise."""
    spec_path = Path(root) / SPEC_REL
    if not spec_path.exists():
        raise SystemExit(f"refused: {SPEC_REL} does not exist; the spec is not frozen")
    digest = sha(spec_path)
    if digest != spec_path.with_suffix(".sha256").read_text().split()[0]:
        raise SystemExit("refused: the spec differs from SPEC_v1.sha256")
    spec = json.loads(spec_path.read_text())
    for rel, want in spec["code_sha256"].items():
        got = approval_normalised_sha(Path(root) / rel) if rel == FETCH_REL else sha(Path(root) / rel)
        if got != want:
            raise SystemExit(f"refused: {rel} differs from the hash pinned in the frozen spec")
    if sha(Path(root) / CALENDAR_REL) != spec["calendar"]["sha256"]:
        raise SystemExit("refused: the EIA fallback calendar differs from the hash pinned in the frozen spec")
    return spec, digest


def require_registration(rows: list[dict], digest: str) -> dict:
    hits = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == ID
            and r.get("spec_sha256") == digest]
    if len(hits) != 1:
        raise SystemExit(f"refused: {ID} is not registered with the frozen spec's hash (found {len(hits)} rows)")
    return hits[0]


def named_rows(rows: list[dict], event_type: str, name: str) -> list[dict]:
    return [r for r in rows if r.get("event_type") == event_type and r.get("name") == name]


def verify_raw(root: Path, rows: list[dict]) -> dict[str, str]:
    """Every raw chunk must match its acquisition receipt in the registry, and every receipt must have its file."""
    receipts = {r["payload"]["file"]: r["payload"]["sha256"] for r in rows
                if r.get("event_type") == "dataset_acquisition_receipt" and r.get("payload", {}).get("acquisition") == ACQUISITION}
    files = {f.name: sha(f) for f in sorted((Path(root) / RAW_REL).glob("ohlcv-1m_*.csv"))}
    if not receipts or files != receipts:
        raise SystemExit(f"refused: raw files under {RAW_REL} do not match the acquisition receipts "
                         f"({len(files)} files, {len(receipts)} receipts)")
    return files


def run_permitted(rows: list[dict]) -> dict:
    """The recorded stage-0 result, if it permits the discovery run. Refuses otherwise."""
    hits = named_rows(rows, "research_decision", STAGE0_EVENT)
    if len(hits) != 1:
        raise SystemExit(f"refused: no recorded stage-0 result ({STAGE0_EVENT})")
    verdict = hits[0]["payload"]["verdict"]
    if verdict == "RUN" or (verdict == "OWNER_DECIDES" and len(named_rows(rows, "research_decision", STAGE0_OWNER_GO)) == 1):
        return hits[0]
    raise SystemExit(f"refused: stage 0 recorded {verdict}; the discovery run is not permitted")


def jsonable(x):
    if isinstance(x, dict):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    if isinstance(x, np.generic):
        return x.item()
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return x


# ---------------------------------------------------------------------------------------------------------------------
# Synthetic bars (tests and the scripts' --synthetic path only)

def synthetic_minutes(seed: int = 0, sessions: int = 320, start: str = "2012-01-03", gap_ticks: int = 37,
                      roll_every: int = 21, sigma: float = 3.0, base: int = 9000) -> pd.DataFrame:
    """A random-walk market with two listed contracts a constant `gap_ticks` apart and a volume crossover five
    sessions before each contract leaves. Minutes are every 5 overnight and every 1 from 08:00 to 14:30 ET."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(start, periods=sessions)
    off = np.r_[np.arange(0, 840, 5), np.arange(840, 1230), np.arange(1230, 1380, 5)]
    m = len(off)
    wall = (days.values[:, None] - np.timedelta64(6, "h") + (off[None, :] * np.timedelta64(1, "m"))).ravel()
    ts = pd.DatetimeIndex(wall).tz_localize(ET).tz_convert("UTC")
    dt = np.tile(np.r_[5, np.diff(off)], sessions)
    close = base + np.cumsum(np.rint(rng.normal(0, sigma * np.sqrt(dt))).astype(np.int64))
    open_ = np.r_[base, close[:-1]] + rng.integers(-1, 2, len(close))
    high = np.maximum(open_, close) + rng.integers(0, 4, len(close))
    low = np.minimum(open_, close) - rng.integers(0, 4, len(close))
    dense = np.tile((off >= 840) & (off < 1230), sessions)
    day_factor = np.repeat(rng.lognormal(0, 0.35, sessions), m)
    total = np.rint(200 * day_factor * np.where(dense, 1.0, 0.2) * rng.lognormal(0, 0.5, len(close))).astype(np.int64) + 2
    k = np.repeat(np.arange(sessions), m)
    month, share = k // roll_every, np.where(k % roll_every >= roll_every - 5, 0.7, 0.1)
    back = np.maximum(1, np.rint(total * share).astype(np.int64))
    parts = []
    for shift, volume in ((0, np.maximum(1, total - back)), (1, back)):
        add = gap_ticks * (month + shift)
        parts.append(pd.DataFrame({"ts": ts, "instrument_id": 1000 + month + shift,
                                   "open": np.round((open_ + add) * TICK, 2), "high": np.round((high + add) * TICK, 2),
                                   "low": np.round((low + add) * TICK, 2), "close": np.round((close + add) * TICK, 2),
                                   "volume": volume}))
    return pd.concat(parts, ignore_index=True)
