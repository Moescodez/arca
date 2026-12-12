"""Deterministic historical replay for the registered 1h/15m MNQ preset family.

One event clock advances over admitted one-minute bars. The strategy is pushed each
completed minute and holds no reference to the data store, so later bars cannot reach
its rules. Execution follows docs/REPLAY_EXECUTION_MODEL.md, version `replay_bar_ioc_v1`.

The batch path in research_workbench, research_signals and research_execution stays
frozen and is the reference: for a registered preset this module must reproduce its
saved trades and decisions exactly. Agreement is a reproduction check, not validation
and not TradingView parity. Simulation only: nothing here can reach a broker.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, NamedTuple, Optional

import pandas as pd

from src.backtest import research_execution as execution

EXECUTION_MODEL = "replay_bar_ioc_v1"
ENGINE_VERSION = "replay_engine_v1"
SIGNAL_VERSION = "signals_v2_window_only"
BROKER_EXECUTION_ENABLED = False
DATA_RESOLUTION = "1-minute OHLCV bars. The order of prices inside a minute is unknown."

REQUIRED = ("open", "high", "low", "close", "volume", "session_end_date", "selected_contract",
            "bar_start_utc", "bar_start_et", "instrument")
OPENING_MINUTE = 570   # 09:30 ET
LAST_MINUTE = 959      # 15:59 ET, the final bar of an admitted regular session
FLAT_MINUTE = 945      # 15:45 ET
WINDOW = (590, 690)    # Signal bars ending 09:50 to 11:30 ET


class ReplayDataError(ValueError):
    """The input cannot be replayed honestly. Never repaired, sorted or filled."""


class FutureAccessError(RuntimeError):
    """Something asked for a bar the clock has not reached."""


class ReplayInvariantError(RuntimeError):
    """The simulation broke one of its own accounting rules."""


class MinuteBar(NamedTuple):
    index: int
    session: str
    contract: str
    start_utc: int
    et_minute: int
    iso_et: str
    iso_end_et: str
    open: float
    high: float
    low: float
    close: float
    volume: float


class MinuteData:
    """Validated one-minute bars. Rejects bad ordering rather than correcting it."""

    def __init__(self, frame: pd.DataFrame):
        missing = [c for c in REQUIRED if c not in frame]
        if missing:
            raise ReplayDataError("MISSING_COLUMNS: " + ",".join(missing))
        if frame.empty:
            raise ReplayDataError("EMPTY_DATA")
        utc = frame.bar_start_utc
        et = frame.bar_start_et
        if str(getattr(utc.dt.tz, "key", utc.dt.tz)) != "UTC":
            raise ReplayDataError("UTC_COLUMN_NOT_UTC")
        if str(getattr(et.dt.tz, "key", et.dt.tz)) != "America/New_York":
            raise ReplayDataError("ET_COLUMN_NOT_NEW_YORK")
        if not (et.dt.tz_convert("UTC") == utc).all():
            raise ReplayDataError("ET_AND_UTC_DISAGREE")
        epoch = ((utc - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(seconds=1)).astype("int64")
        steps = epoch.diff().dropna()
        if (steps <= 0).any():
            raise ReplayDataError("UNORDERED_OR_DUPLICATE_BARS")
        if (epoch % 60 != 0).any():
            raise ReplayDataError("BAR_NOT_ON_MINUTE")
        prices = frame[["open", "high", "low", "close"]].astype(float)
        volume = frame.volume.astype(float)
        if not prices.map(math.isfinite).all().all() or not volume.map(math.isfinite).all():
            raise ReplayDataError("NONFINITE_VALUE")
        if (prices <= 0).any().any() or (volume < 0).any():
            raise ReplayDataError("NONPOSITIVE_PRICE_OR_NEGATIVE_VOLUME")
        if (prices.high < prices[["open", "close", "low"]].max(axis=1)).any() or (prices.low > prices[["open", "close", "high"]].min(axis=1)).any():
            raise ReplayDataError("INVALID_OHLC_GEOMETRY")
        sessions = frame.session_end_date.astype(str)
        if not (sessions == et.dt.strftime("%Y-%m-%d")).all():
            raise ReplayDataError("SESSION_DATE_NOT_ET_DATE")
        minutes = et.dt.hour * 60 + et.dt.minute
        if ((minutes < OPENING_MINUTE) | (minutes > LAST_MINUTE)).any():
            raise ReplayDataError("BAR_OUTSIDE_REGULAR_SESSION")
        first = minutes.groupby(sessions.to_numpy(), sort=False).first()
        if (first != OPENING_MINUTE).any():
            # A bar labelled by its close instead of its open lands here.
            raise ReplayDataError("SESSION_OPEN_NOT_0930")
        offset = ((et.dt.tz_localize(None) - utc.dt.tz_localize(None)) // pd.Timedelta(seconds=1)).astype("int64")
        self.instrument = str(frame.instrument.iloc[0])
        self.start_utc = epoch.tolist()
        self.display = (epoch + offset).tolist()
        self.session = sessions.tolist()
        self.contract = frame.selected_contract.astype(str).tolist()
        self.minute = minutes.astype(int).tolist()
        self.iso_et = [t.isoformat() for t in et]
        self.iso_end = [t.isoformat() for t in et + pd.Timedelta(minutes=1)]
        self.open, self.high, self.low, self.close = (prices[c].tolist() for c in ("open", "high", "low", "close"))
        self.volume = volume.tolist()
        self.n = len(self.start_utc)
        self.session_start: dict[str, int] = {}
        for i, day in enumerate(self.session):
            self.session_start.setdefault(day, i)
        self.gaps = {}
        for i in range(1, self.n):
            if self.session[i] == self.session[i - 1] and self.start_utc[i] - self.start_utc[i - 1] != 60:
                self.gaps[i] = (self.start_utc[i] - self.start_utc[i - 1]) // 60 - 1

    def __deepcopy__(self, memo):
        return self

    def bar(self, i: int) -> MinuteBar:
        return MinuteBar(i, self.session[i], self.contract[i], self.start_utc[i], self.minute[i], self.iso_et[i],
                         self.iso_end[i], self.open[i], self.high[i], self.low[i], self.close[i], self.volume[i])


@dataclass(slots=True)
class Bar:
    tf: int
    index: int
    session: str
    contract: str
    start_utc: int
    end_utc: int
    iso_start: str
    iso_end: str
    end_minute: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    ema20: float
    ema50: float


class EMA:
    """The recursion pandas uses for ewm(span, adjust=False).

    Agrees with pandas to about 1e-11, not bit for bit: the compiled pandas loop rounds
    slightly differently on this machine. scripts/verify_replay.py checks that this
    reverses no rule comparison on the admitted data.
    """

    __slots__ = ("alpha", "value")

    def __init__(self, span):
        self.alpha = 1.0 / (1.0 + (span - 1) / 2.0)
        self.value = None

    def add(self, x):
        if self.value is None:
            self.value = x
        elif self.value != x:
            old = 1.0 - self.alpha
            self.value = (old * self.value + self.alpha * x) / (old + self.alpha)
        return self.value


class BarBuilder:
    """Finalises a bar only when every minute of its bucket has been seen."""

    def __init__(self, tf):
        self.tf = tf
        self.key = None
        self.count = 0
        self.index = -1
        self.ema20 = EMA(20)
        self.ema50 = EMA(50)

    def add(self, m: MinuteBar) -> Optional[Bar]:
        key = (m.session, (m.et_minute - OPENING_MINUTE) // self.tf)
        if key != self.key:
            self.key = key
            self.count = 0
        if self.count == 0:
            self.start_utc, self.iso_start, self.open = m.start_utc, m.iso_et, m.open
            self.high, self.low, self.volume = m.high, m.low, 0.0
        self.high = max(self.high, m.high)
        self.low = min(self.low, m.low)
        self.volume += m.volume
        self.count += 1
        if self.count != self.tf:
            return None
        self.index += 1
        return Bar(self.tf, self.index, m.session, m.contract, self.start_utc, m.start_utc + 60, self.iso_start, m.iso_end_et,
                   m.et_minute + 1, self.open, self.high, self.low, m.close, self.volume,
                   self.ema20.add(m.close), self.ema50.add(m.close))


def num(value):
    """JSON cannot carry NaN. An unknown value is None."""
    return None if value is None or value != value else value


class RegisteredRules:
    """Corrected signals v2 of the registered family, evaluated one completed bar at a time.

    Rules match src/backtest/research_signals.py. Hourly trend comes from the last 60-minute
    bar completed by this bar's close. Structure comes from the last 15-minute bar completed
    by this bar's open. Warm-up sessions update indicators and never produce a signal.
    """

    def __init__(self, config, evaluation_sessions, tick=.25):
        self.config = config
        self.family = config["family"]
        self.tf = config["tf"]
        self.evaluation = set(evaluation_sessions)
        self.tick = tick
        self.builders = {tf: BarBuilder(tf) for tf in sorted({self.tf, 15, 60})}
        self.hour = None
        self.ema50_history = deque(maxlen=4)
        self.structure = deque(maxlen=3)
        self.recent15 = deque(maxlen=5)
        self.lows = deque(maxlen=2)
        self.highs = deque(maxlen=2)
        self.last_entry_bars = deque(maxlen=3)
        self.day = None
        self.session_minutes = 0
        self.oh = self.ol = None
        self.pending = None
        self.previous = None

    def on_minute(self, m: MinuteBar, emit):
        if m.session != self.day:
            self.day = m.session
            self.session_minutes = 0
            self.pending = None
            self.previous = None
        self.session_minutes += 1
        if self.session_minutes <= 15:
            self.oh = m.high if self.session_minutes == 1 else max(self.oh, m.high)
            self.ol = m.low if self.session_minutes == 1 else min(self.ol, m.low)
        signal = None
        for tf, builder in self.builders.items():  # 15m then 60m state exists before the entry bar is judged
            bar = builder.add(m)
            if bar is None:
                continue
            emit("BAR_CLOSED", tf=tf, start=bar.iso_start, end=bar.iso_end, open=bar.open, high=bar.high, low=bar.low,
                 close=bar.close, volume=bar.volume, ema20=bar.ema20, ema50=bar.ema50, contract=bar.contract)
            if tf == 60:
                self._on_hour(bar, emit)
            if tf == 15:
                self._on_fifteen(bar, emit)
        entry = self.builders[self.tf]
        if entry.count == self.tf and entry.key == (m.session, (m.et_minute - OPENING_MINUTE) // self.tf):
            bar = self._entry_bar(entry, m)
            signal = self._on_entry_bar(bar, emit)
        return signal

    def _entry_bar(self, builder, m):
        return Bar(self.tf, builder.index, m.session, m.contract, builder.start_utc, m.start_utc + 60, builder.iso_start,
                   m.iso_end_et, m.et_minute + 1, builder.open, builder.high, builder.low, m.close, builder.volume,
                   builder.ema20.value, builder.ema50.value)

    def _on_hour(self, r, emit):
        self.ema50_history.append(r.ema50)
        rising = len(self.ema50_history) == 4 and r.ema50 > self.ema50_history[0]
        falling = len(self.ema50_history) == 4 and r.ema50 < self.ema50_history[0]
        trend = 1 if r.close > r.ema20 > r.ema50 and rising else -1 if r.close < r.ema20 < r.ema50 and falling else 0
        if r.index < 52:  # Explicit warm-up for the slow hourly average.
            trend = 0
        self.hour = {"source_end": r.iso_end, "source_end_utc": r.end_utc, "close": r.close, "ema20": r.ema20, "ema50": r.ema50,
                     "ema50_3_bars_ago": self.ema50_history[0] if len(self.ema50_history) == 4 else None, "trend": trend,
                     "warmup": r.index < 52}
        emit("HTF_UPDATE", tf=60, **self.hour)

    def _on_fifteen(self, r, emit):
        self.recent15.append(r)
        i = r.index
        if i >= 4:
            w = list(self.recent15)
            mid = w[2]
            if all(mid.low < w[k].low for k in (0, 1, 3, 4)):
                self.lows.append((i - 2, mid.low))
            if all(mid.high > w[k].high for k in (0, 1, 3, 4)):
                self.highs.append((i - 2, mid.high))
        lo = self.lows[-1][1] if self.lows and i - self.lows[-1][0] <= 78 else math.nan
        hi = self.highs[-1][1] if self.highs and i - self.highs[-1][0] <= 78 else math.nan
        state = {"source_end": r.iso_end, "source_end_utc": r.end_utc, "support": lo, "resistance": hi,
                 "structure_long": len(self.lows) >= 2 and lo > self.lows[-2][1] and r.close > r.ema20,
                 "structure_short": len(self.highs) >= 2 and hi < self.highs[-2][1] and r.close < r.ema20}
        self.structure.append(state)
        emit("HTF_UPDATE", tf=15, source_end=r.iso_end, source_end_utc=r.end_utc, support=num(lo), resistance=num(hi),
             structure_long=state["structure_long"], structure_short=state["structure_short"])

    def structure_asof(self, start_utc):
        """Latest 15-minute state completed by the moment the entry bar opened."""
        for state in reversed(self.structure):
            if state["source_end_utc"] <= start_utc:
                return state
        return None

    def _on_entry_bar(self, r, emit):
        self.last_entry_bars.append(r)
        previous, self.previous = self.previous, r
        if r.session not in self.evaluation or not WINDOW[0] <= r.end_minute <= WINDOW[1] or previous is None:
            return None
        tick = self.tick
        state = self.structure_asof(r.start_utc)
        support = state["support"] if state else math.nan
        resistance = state["resistance"] if state else math.nan
        d = 0
        extreme = None
        checks = []
        if self.family == "OR_RETEST":
            oh, ol = self.oh, self.ol
            if self.pending:
                born, side = self.pending
                level = oh if side == 1 else ol
                expired = r.end_utc - born > 2700 or (side == 1 and r.close < ol) or (side == -1 and r.close > oh)
                retest = r.low <= level <= r.high and side * (r.close - level) >= tick and side * (r.close - r.open) > 0
                checks += [{"rule": "Breakout awaiting retest", "pass": True, "detail": f"side {side}, level {level}"},
                           {"rule": "Retest not expired or invalidated", "pass": not expired, "detail": "45 minutes and opposite range"},
                           {"rule": "Bar retests the level and closes back through with the trend", "pass": bool(retest), "detail": f"low {r.low}, high {r.high}, close {r.close}"}]
                if expired:
                    self.pending = None
                elif retest:
                    d = side
                    self.pending = None
            breakout = 1 if r.close >= oh + tick and previous.close <= oh else -1 if r.close <= ol - tick and previous.close >= ol else 0
            checks.append({"rule": "Opening range break on close", "pass": bool(breakout), "detail": f"range {ol} to {oh}, close {r.close}, previous close {previous.close}"})
            if not d and breakout and self.pending is None:
                self.pending = (r.end_utc, breakout)
            if d:
                extreme = min(r.low, support) if d == 1 else max(r.high, resistance)
        elif self.family == "TREND_PULLBACK":
            long = previous.close > previous.ema20 and r.low <= r.ema20 and r.close >= r.ema20 + tick and r.close > r.open
            short = previous.close < previous.ema20 and r.high >= r.ema20 and r.close <= r.ema20 - tick and r.close < r.open
            d = 1 if long else -1 if short else 0
            checks += [{"rule": "Long: previous close above EMA20, low touches it, closes up and at least a tick above", "pass": bool(long),
                        "detail": f"previous {previous.close} vs {previous.ema20:.2f}; low {r.low}, close {r.close}, open {r.open}, EMA20 {r.ema20:.2f}"},
                       {"rule": "Short: previous close below EMA20, high touches it, closes down and at least a tick below", "pass": bool(short),
                        "detail": f"previous {previous.close} vs {previous.ema20:.2f}; high {r.high}, close {r.close}, open {r.open}, EMA20 {r.ema20:.2f}"}]
            if d:
                window = list(self.last_entry_bars)
                extreme = min(min(b.low for b in window), support) if d == 1 else max(max(b.high for b in window), resistance)
        else:
            long = r.low <= support - tick and r.close >= support + tick and r.close > r.open
            short = r.high >= resistance + tick and r.close <= resistance - tick and r.close < r.open
            d = 1 if long else -1 if short else 0
            checks += [{"rule": "Long: sweeps confirmed support and reclaims it", "pass": bool(long), "detail": f"low {r.low}, close {r.close}, support {num(support)}"},
                       {"rule": "Short: sweeps confirmed resistance and reclaims it", "pass": bool(short), "detail": f"high {r.high}, close {r.close}, resistance {num(resistance)}"}]
            if d:
                extreme = r.low if d == 1 else r.high
        hour = self.hour
        blockers = []
        if d:
            if hour is None or hour["trend"] != d:
                blockers.append("Hourly trend does not agree")
            if state is None or not (state["structure_long"] if d == 1 else state["structure_short"]):
                blockers.append("15-minute structure does not agree")
            if extreme is None or not math.isfinite(extreme):
                blockers.append("No finite stop reference")
            if r.volume <= 0:
                blockers.append("Signal bar has no volume")
        emit("RULE_EVAL", bar_start=r.iso_start, bar_end=r.iso_end, bar_start_utc=r.start_utc, bar_end_utc=r.end_utc, family=self.family, checks=checks,
             candidate=d, blockers=blockers, result="SIGNAL" if d and not blockers else "FILTERED" if d else "NO_SETUP",
             hour_source_end=hour["source_end"] if hour else None, hour_source_end_utc=hour["source_end_utc"] if hour else None,
             hour_trend=hour["trend"] if hour else None,
             structure_source_end=state["source_end"] if state else None, structure_source_end_utc=state["source_end_utc"] if state else None,
             support=num(support), resistance=num(resistance))
        if not d or blockers:
            return None
        return {"config": self.config["id"], "session": r.session, "contract": r.contract, "signal_time": r.iso_end,
                "direction": d, "signal_close": float(r.close), "stop": execution.tickround(extreme - d * tick, tick, -d),
                "limit": float(r.close) + d * tick, "prior5_volume": float(r.volume), "htf_aligned": True, "signal_eligible": True,
                "reason": "ELIGIBLE", "setup": self.family, "volatility_regime": "UNCLASSIFIED", "atr": 0.}


@dataclass
class Position:
    direction: int
    entry: float
    stop: float
    target: float
    risk: float
    quantity: int
    opening_risk: float
    account_pnl: float
    floor: float
    daily_floor: float
    signal: dict
    entry_time: str
    mfe: float = 0.0
    mae: float = 0.0
    ambiguous: int = 0
    uncertainty: list = field(default_factory=list)


class ReplayEngine:
    """Advances one minute per tick. Results depend only on the data and the tick count."""

    def __init__(self, data: MinuteData, config, info, product="MNQ", slip=1, strategy_cls=RegisteredRules, retain_events=False):
        if BROKER_EXECUTION_ENABLED is not False:
            raise ReplayInvariantError("Replay is simulation only")
        if slip not in (1, 3):
            raise ValueError("Unregistered cost scenario")
        if config.get("exit") not in ("2R", "3R"):
            raise ValueError("Replay supports the registered fixed 2R and 3R exits only")
        meta = execution.PRODUCTS[product]
        self.data, self.config, self.product, self.slip = data, config, product, slip
        self.tick, self.point, self.fee, self.max_qty = meta["tick"], meta["point"], meta["fee"], meta["max_qty"]
        self.evaluation = set(info["evaluation_sessions"])
        self.roll_sessions = set(info.get("roll_sessions", []))
        self.strategy = strategy_cls(config, info["evaluation_sessions"], self.tick)
        self.cursor = 0
        self.retain_events = retain_events
        self.events: list[dict] = []
        self.seq = 0
        self._chain = hashlib.sha256(json.dumps({"engine": ENGINE_VERSION, "model": EXECUTION_MODEL, "config": config, "slip": slip,
                                                 "product": product}, sort_keys=True).encode()).digest()
        self.session_hashes: dict[str, str] = {}
        self.clock_iso = None
        self.clock_utc = None
        self.pnl = 0.0
        self.account = execution.EODLossLimit()
        self.trades: list[dict] = []
        self.decisions: list[dict] = []
        self.sessions: list[dict] = []
        self.equity: list[dict] = []
        self.position: Optional[Position] = None
        self.pending_order = None
        self.day = None
        self.day_closed = True
        self.day_start_pnl = 0.0
        self.day_trades = 0
        self.available_utc = 0
        self.blocked_by_gap = False
        self.hindsight: list[dict] = []
        self.session_equity: list[dict] = []
        self.last_close = None
        self.last_contract = None

    @property
    def done(self):
        return self.cursor >= self.data.n

    @property
    def chain(self):
        return self._chain.hex()

    def _advance_chain(self, line: str):
        self._chain = hashlib.sha256(self._chain + line.encode()).digest()

    def _emit(self, kind, **payload):
        self.seq += 1
        event = {"seq": self.seq, "at": self.clock_iso, "type": kind, **payload}
        self._advance_chain(json.dumps(event, sort_keys=True, allow_nan=False))
        if self.retain_events:
            self.events.append(event)

    def step(self, ticks=1):
        """Advance by exactly `ticks` minutes. Batching changes nothing."""
        done = 0
        while done < ticks and not self.done:
            self._tick()
            done += 1
        return done

    def run(self):
        self.step(self.data.n)
        return self

    def advance_to_session(self, day):
        """Fast-forward to a session's open with every earlier tick fully simulated."""
        target = self.data.session_start[day]
        if target < self.cursor:
            raise ValueError("Replay cannot move backwards. Reset instead.")
        self.step(target - self.cursor)

    def visible_minutes(self, start, end):
        """The only route out of the data store for display. Bars past the clock raise."""
        if end > self.cursor:
            raise FutureAccessError(f"Bar {end - 1} is past the clock at {self.cursor}")
        d = self.data
        return [{"t": d.display[i], "et": d.iso_et[i], "session": d.session[i], "contract": d.contract[i], "o": d.open[i], "h": d.high[i],
                 "l": d.low[i], "c": d.close[i], "v": d.volume[i]} for i in range(max(0, start), end)]

    def _tick(self):
        m = self.data.bar(self.cursor)
        if m.session != self.day:
            self._open_session(m)
        if self.cursor in self.data.gaps:
            self.blocked_by_gap = True
            self.clock_iso, self.clock_utc = m.iso_et, m.start_utc
            self._emit("DATA_GAP", missing_minutes=self.data.gaps[self.cursor], resumed=m.iso_et,
                       note="No bars were invented. New entries are blocked for the rest of this session.")
        self.clock_iso, self.clock_utc = m.iso_et, m.start_utc
        if self.pending_order is not None:
            self._resolve_order(m)
        self.clock_iso, self.clock_utc = m.iso_end_et, m.start_utc + 60
        if self.position is not None:
            self._manage(m)
        self._track_hindsight(m)
        self.cursor += 1
        self.last_close, self.last_contract = m.close, m.contract
        open_marked = self.position.account_pnl + self.position.direction * (m.close - self.position.entry) * self.point * self.position.quantity - self.fee * self.position.quantity if self.position else self.pnl
        if self.retain_events:
            self.session_equity.append({"t": self.data.display[m.index], "equity": open_marked})
        self._advance_chain(f"T|{m.start_utc}|{m.open!r}|{m.high!r}|{m.low!r}|{m.close!r}|{m.volume!r}|{self.pnl!r}|{open_marked!r}")
        signal = self.strategy.on_minute(m, self._emit)
        if signal is not None:
            self._decide(signal, m)
        if m.et_minute == LAST_MINUTE:
            self._close_session()

    def _open_session(self, m):
        if not self.day_closed:
            self._close_session()
        self.day = m.session
        self.day_closed = False
        self.day_start_pnl = self.pnl
        self.day_trades = 0
        self.available_utc = m.start_utc
        self.blocked_by_gap = False
        self.hindsight = []
        self.session_equity = []
        self.clock_iso, self.clock_utc = m.iso_et, m.start_utc
        self._emit("SESSION_OPEN", session=m.session, contract=m.contract, evaluated=m.session in self.evaluation,
                   roll_session=m.session in self.roll_sessions, account_pnl=self.pnl, floor=self.account.floor)

    def _close_session(self):
        self.day_closed = True
        if self.position is not None:
            # Only reachable with incomplete data; an admitted session always has 15:45.
            self._force_exit_missing_data()
        for row in self.hindsight:
            row["trade"]["session_available_mfe_points"] = max(0, row["best"])
        if self.day in self.evaluation:
            self.sessions.append({"session": self.day, "net_pnl": self.pnl - self.day_start_pnl, "cumulative_net": self.pnl,
                                  "trades": self.day_trades, "floor_start": self.account.floor, "status": self.account.status})
            self.account.end_day(self.pnl)
        self._emit("SESSION_CLOSE", session=self.day, net_pnl=self.pnl - self.day_start_pnl, cumulative_net=self.pnl,
                   trades=self.day_trades, status=self.account.status, floor_next=self.account.floor)
        self.session_hashes[self.day] = self.chain

    def _decide(self, signal, m):
        decision = dict(signal)
        decision["trial_id"] = f"TF-TRADEFIRST-{self.product}-{self.config['id']}-v1-slip{self.slip}"
        pnl, start = self.pnl, self.day_start_pnl
        reason = None
        if m.session in self.roll_sessions:
            reason = "ROLL_SESSION_EXCLUDED"
        elif self.account.status != "SURVIVED":
            reason = "ACCOUNT_CLOSED"
        elif not signal["signal_eligible"]:
            reason = "HTF_MISMATCH"
        elif self.clock_utc < self.available_utc:
            reason = "POSITION_OPEN"
        elif self.day_trades >= 2:
            reason = "DAILY_TRADE_CAP"
        elif pnl - start <= -500:
            reason = "DAILY_RISK_LOCK"
        elif self.blocked_by_gap:
            reason = "DATA_GAP_SESSION_BLOCKED"
        else:
            cap = min(250., .005 * (50000 + pnl), 500 + (pnl - start), pnl - self.account.floor - 1)
            worst = signal["direction"] * (signal["limit"] - signal["stop"])
            per = (worst + 3 * self.tick) * self.point + self.fee
            qty = min(self.max_qty, int(max(0, cap) // per) if per > 0 else 0)
            decision.update(planned_quantity=qty, risk_cap=cap, worst_planned_risk=qty * per)
            if worst <= 0:
                reason = "NONPOSITIVE_STOP_DISTANCE"
            elif qty < 1:
                reason = "RISK_OR_LIQUIDITY_CAP"
            elif qty > int(signal["prior5_volume"] * .01):
                reason = "LIQUIDITY_CAP_REJECTED"
        decision["disposition"] = reason or "ORDER_SUBMITTED"
        self.decisions.append(decision)
        self._emit("SIGNAL", direction=signal["direction"], signal_time=signal["signal_time"], signal_close=signal["signal_close"],
                   stop=signal["stop"], limit=signal["limit"], setup=signal["setup"], contract=signal["contract"])
        self._emit("DECISION", disposition=decision["disposition"], signal_time=signal["signal_time"],
                   planned_quantity=decision.get("planned_quantity"), risk_cap=decision.get("risk_cap"),
                   worst_planned_risk=decision.get("worst_planned_risk"))
        if reason is None:
            self.pending_order = {"decision": decision, "signal": signal, "eligible_utc": self.clock_utc, "session": m.session, "quantity": decision["planned_quantity"]}
            self._emit("ORDER_SUBMITTED", order_type="IOC_NEXT_MINUTE_OPEN", direction=signal["direction"], quantity=decision["planned_quantity"],
                       limit=signal["limit"], eligible=m.iso_end_et, slip_ticks=self.slip)

    def _resolve_order(self, m):
        order, self.pending_order = self.pending_order, None
        signal, decision, d, qty = order["signal"], order["decision"], order["signal"]["direction"], order["quantity"]
        reason = None
        if m.start_utc != order["eligible_utc"] or m.session != order["session"]:
            reason = "ENTRY_BAR_MISSING"
        else:
            entry = execution.tickround(m.open + d * self.tick * self.slip, self.tick, d)
            stop = float(signal["stop"])
            if d * (entry - stop) <= 0:
                reason = "GAP_INVALIDATED_STOP"
            elif d * (entry - signal["limit"]) > 1e-9:
                reason = "IOC_PRICE_LIMIT_NOT_FILLED"
        if reason:
            decision["disposition"] = reason
            self._emit("ORDER_REJECTED", reason=reason, minute_open=m.open if m.session == order["session"] else None, limit=signal["limit"], stop=signal["stop"])
            return
        risk = d * (entry - stop)
        target = execution.tickround(entry + d * self.config.get("reward_risk", 2) * risk, self.tick, -d)
        opening = (risk + self.slip * self.tick) * self.point * qty + self.fee * qty
        cap = decision["risk_cap"]
        if not (opening <= decision["worst_planned_risk"] + 1e-7 <= cap + 1e-7 and cap <= 250 + 1e-7):
            raise ReplayInvariantError("Opening risk exceeds the planned risk cap")
        decision["disposition"] = "FILLED"
        self.position = Position(d, entry, stop, target, risk, qty, opening, self.pnl, self.account.floor, self.day_start_pnl - 500, signal, m.iso_et)
        self.available_utc = 1 << 62
        self.hindsight.append({"trade": None, "direction": d, "entry": entry, "best": 0.0})
        self._emit("ORDER_FILLED", direction=d, quantity=qty, price=entry, minute_open=m.open, slip_ticks=self.slip, stop=stop, target=target,
                   initial_risk_usd=opening, contract=signal["contract"], note="Filled at the minute open plus the adverse ticks. Queue position is not modelled.")

    def _manage(self, m):
        p = self.position
        d, qty, entry = p.direction, p.quantity, p.entry
        tick, pv, fee, slip = self.tick, self.point, self.fee, self.slip
        o, h, l, c, clock = m.open, m.high, m.low, m.close, m.et_minute
        floor = max(p.floor, p.daily_floor)
        kind = "ACCOUNT" if p.floor >= p.daily_floor else "DAILY"
        account_stop = entry + d * (floor - p.account_pnl + fee * qty) / (pv * qty)
        binding = d * (account_stop - p.stop) > 1e-9
        protective = account_stop if binding else p.stop
        gap_floor = p.account_pnl + d * (o - entry) * pv * qty - fee * qty <= floor
        exit_price = reason = None
        low_eq = high_eq = None
        target_hit = False
        if clock >= FLAT_MINUTE:
            exit_price = o - d * tick * slip
            reason = kind + "_GAP_LIQUIDATION" if gap_floor else "FORCED_FLAT_1545"
            low_eq = high_eq = p.account_pnl + d * (exit_price - entry) * pv * qty - fee * qty
        else:
            stop_hit = l <= protective + 1e-9 if d == 1 else h >= protective - 1e-9
            target_hit = h >= p.target + tick - 1e-9 if d == 1 else l <= p.target - tick + 1e-9
            touched = (h >= p.target - 1e-9 if d == 1 else l <= p.target + 1e-9) and not target_hit
            gap_stop = d * (o - protective) <= 0
            if gap_floor or gap_stop:
                exit_price = o - d * tick * slip
                reason = kind + "_GAP_LIQUIDATION" if gap_floor else "GAP_STOP"
            elif stop_hit:
                exit_price = execution.tickround(protective, tick, -d) - d * tick * slip
                reason = kind + "_INTRABAR_LIQUIDATION" if binding else "STOP"
                if target_hit:
                    p.ambiguous += 1
                    self._uncertain(p, m, "AMBIGUOUS_STOP_TARGET_SAME_MINUTE", "Stop and target both lie inside this minute. One-minute bars cannot show which came first, so the stop is assumed first.")
            elif target_hit:
                exit_price = p.target
                reason = "TARGET_" + self.config["exit"]
            else:
                low_eq = p.account_pnl + d * ((l if d == 1 else h) - entry) * pv * qty - fee * qty
                high_eq = p.account_pnl + d * ((h if d == 1 else l) - entry) * pv * qty - fee * qty
                if low_eq <= floor:
                    exit_price = execution.tickround(account_stop, tick, -d) - d * tick * slip
                    reason = kind + "_INTRABAR_LIQUIDATION"
            if touched and exit_price is None:
                self._uncertain(p, m, "TARGET_TOUCHED_NOT_TRADED_THROUGH", "Price reached the target without trading a tick beyond it. No fill is assumed, though a real resting order might have filled.")
            if exit_price is not None:
                exit_equity = p.account_pnl + d * (exit_price - entry) * pv * qty - fee * qty
                low_eq = min(p.account_pnl, exit_equity)
                high_eq = max(p.account_pnl, exit_equity)
            else:
                p.mfe = max(p.mfe, max(0, d * ((h if d == 1 else l) - entry)))
                p.mae = max(p.mae, max(0, -d * ((l if d == 1 else h) - entry)))
        if exit_price is not None and m.iso_et == p.entry_time and clock < FLAT_MINUTE and reason in ("STOP", "GAP_STOP"):
            self._uncertain(p, m, "EXIT_IN_ENTRY_MINUTE", "Entry and exit fell in one minute. The fill at the open is known, and the path after it is not.")
        closed = p.account_pnl + d * ((exit_price if exit_price is not None else c) - entry) * pv * qty - fee * qty
        at_open = reason in ("FORCED_FLAT_1545", "GAP_STOP", "ACCOUNT_GAP_LIQUIDATION", "DAILY_GAP_LIQUIDATION")
        adverse = p.account_pnl + d * ((l if d == 1 else h) - entry) * pv * qty - fee * qty
        favorable = p.account_pnl + d * ((h if d == 1 else l) - entry) * pv * qty - fee * qty
        row = {"possible_minimum": low_eq if at_open else min(low_eq, adverse), "possible_maximum": high_eq if at_open else max(high_eq, favorable),
               "time": m.iso_et, "minimum": low_eq, "maximum": high_eq, "close_equity": closed, "exit_minute": exit_price is not None,
               "session": m.session, "config": self.config["id"], "trade_index": len(self.trades)}
        self.equity.append(row)
        self.account.observe(low_eq, m.iso_et)
        if exit_price is not None:
            self._finish_trade(p, m, exit_price, reason, at_open)

    def _uncertain(self, p, m, code, note):
        p.uncertainty.append({"code": code, "time": m.iso_et, "note": note})
        self._emit("EXECUTION_UNCERTAIN", code=code, minute=m.iso_et, note=note, open=m.open, high=m.high, low=m.low, close=m.close)

    def _finish_trade(self, p, m, exit_price, reason, at_open):
        d, qty, entry = p.direction, p.quantity, p.entry
        gross = d * (exit_price - entry) * self.point * qty
        net = gross - self.fee * qty
        p.mfe = max(p.mfe, max(0, d * (exit_price - entry)))
        p.mae = max(p.mae, max(0, -d * (exit_price - entry)))
        if at_open:
            p.mfe = max(p.mfe, max(0, d * (m.open - entry)))
        upper = p.mfe if at_open else max(p.mfe, max(0, d * ((m.high if d == 1 else m.low) - entry)))
        self.pnl += net
        signal = p.signal
        trade = {"config": self.config["id"], "product": self.product, "session": signal["session"], "contract": signal["contract"], "direction": d,
                 "signal_time": signal["signal_time"], "entry_time": p.entry_time, "exit_time": m.iso_et, "entry": entry, "initial_stop": p.stop,
                 "target": p.target, "exit": exit_price, "exit_reason": reason, "quantity": qty, "initial_risk_usd": p.opening_risk, "gross_pnl": gross,
                 "fees": self.fee * qty, "net_pnl": net, "net_r": net / p.opening_risk, "session_available_mfe_points": None, "mfe_lower_points": p.mfe,
                 "mae_lower_points": p.mae, "mfe_upper_points": upper, "ambiguous_stop_target": p.ambiguous, "volatility_regime": signal["volatility_regime"],
                 "cumulative_net": self.pnl, "uncertainty": p.uncertainty}
        self.trades.append(trade)
        for row in self.hindsight:
            if row["trade"] is None:
                row["trade"] = trade
        self.day_trades += 1
        self.available_utc = (m.start_utc // (self.config["tf"] * 60)) * (self.config["tf"] * 60) + self.config["tf"] * 60
        self.position = None
        if self.pnl <= self.account.floor:
            self.account.observe(self.pnl, m.iso_et)
        self._emit("POSITION_EXIT", reason=reason, price=exit_price, bar_start=m.iso_et, direction=d, quantity=qty, gross_pnl=gross, fees=self.fee * qty,
                   net_pnl=net, net_r=net / p.opening_risk, cumulative_net=self.pnl, uncertainty=[u["code"] for u in p.uncertainty],
                   account_status=self.account.status)

    def _force_exit_missing_data(self):
        p = self.position
        m = self.data.bar(self.cursor - 1)
        p.uncertainty.append({"code": "EXIT_DATA_MISSING", "time": m.iso_et, "note": "The session ended before the 15:45 bar. Exit assumed at the last close seen."})
        self._emit("EXECUTION_UNCERTAIN", code="EXIT_DATA_MISSING", minute=m.iso_et, note=p.uncertainty[-1]["note"], open=m.open, high=m.high, low=m.low, close=m.close)
        self._finish_trade(p, m, m.close, "EXIT_DATA_MISSING", True)

    def _track_hindsight(self, m):
        """Evaluation-only measure of the session's favourable move. Fed to no decision, filled at session close."""
        for row in self.hindsight:
            d, entry = row["direction"], row["entry"]
            if m.et_minute < FLAT_MINUTE:
                row["best"] = max(row["best"], d * ((m.high if d == 1 else m.low) - entry))
            elif m.et_minute == FLAT_MINUTE:
                row["best"] = max(row["best"], d * (m.open - entry))

    def result(self):
        """Batch-shaped output, for comparison with the saved frozen run."""
        metrics = execution.metrics(self.trades, self.sessions, self.equity, self.account)
        return {"trades": self.trades, "decisions": self.decisions, "sessions": self.sessions, "equity_ranges": self.equity,
                "metrics": metrics, "account_status": self.account.status}

    def snapshot(self):
        """The real simulation state at the clock. Contains nothing from later bars."""
        s = self.strategy
        p = self.position
        mark = None
        if p is not None and self.last_close is not None:
            mark = p.direction * (self.last_close - p.entry) * self.point * p.quantity - self.fee * p.quantity
        hour = dict(s.hour) if s.hour else None
        state = s.structure_asof(self.clock_utc) if self.clock_utc is not None else None
        bar = {tf: b.index for tf, b in s.builders.items()}
        return {"clock_et": self.clock_iso, "clock_utc": self.clock_utc, "cursor": self.cursor, "session": self.day, "contract": self.last_contract,
                "position": None if p is None else {"direction": p.direction, "quantity": p.quantity, "entry": p.entry, "stop": p.stop, "target": p.target,
                                                    "entry_time": p.entry_time, "unrealized_net": mark, "uncertainty": [u["code"] for u in p.uncertainty]},
                "pending_order": None if self.pending_order is None else {"direction": self.pending_order["signal"]["direction"], "quantity": self.pending_order["quantity"],
                                                                         "limit": self.pending_order["signal"]["limit"], "stop": self.pending_order["signal"]["stop"]},
                "closed_net": self.pnl, "session_net": self.pnl - self.day_start_pnl, "trades_today": self.day_trades, "trades_total": len(self.trades),
                "account": {"status": self.account.status, "breach": self.account.breach, "floor": self.account.floor, "daily_floor": self.day_start_pnl - 500},
                "hour": hour, "structure": None if state is None else {k: num(v) for k, v in state.items()}, "bars_completed": bar,
                "chain_hash": self.chain, "events": self.seq, "done": self.done}

    def checkpoint(self):
        return copy.deepcopy(self)


def audit_events(events, tf):
    """Check the recorded sequence against the causal rules. Returns problems, empty if clean."""
    problems = []
    last_seq = last_at = None
    pending_signal = pending_order = None
    for e in events:
        at = datetime.fromisoformat(e["at"])
        if last_seq is not None and e["seq"] != last_seq + 1:
            problems.append(f"seq jumped at {e['seq']}")
        if last_at is not None and at < last_at:
            problems.append(f"Clock ran backwards at seq {e['seq']}: {e['at']}")
        last_seq, last_at = e["seq"], at
        if e["type"] == "RULE_EVAL":
            if e["bar_end_utc"] != int(at.timestamp()):
                problems.append(f"Rules evaluated at {e['at']} for a bar ending {e['bar_end']}")
            if e["bar_end_utc"] - e["bar_start_utc"] != tf * 60:
                problems.append(f"Entry bar at {e['bar_end']} is not {tf} minutes")
            if e["hour_source_end_utc"] is not None and e["hour_source_end_utc"] > e["bar_end_utc"]:
                problems.append(f"Hourly state from {e['hour_source_end']} used on a bar ending {e['bar_end']}")
            if e["structure_source_end_utc"] is not None and e["structure_source_end_utc"] > e["bar_start_utc"]:
                problems.append(f"Structure from {e['structure_source_end']} used on a bar opening {e['bar_start']}")
        elif e["type"] == "HTF_UPDATE":
            if e["source_end_utc"] > int(at.timestamp()):
                problems.append(f"Higher-timeframe bar ending {e['source_end']} published at {e['at']}")
        elif e["type"] == "BAR_CLOSED":
            if datetime.fromisoformat(e["end"]) > at:
                problems.append(f"Bar ending {e['end']} finalised at {e['at']}")
        elif e["type"] == "SIGNAL":
            pending_signal = e
            if datetime.fromisoformat(e["signal_time"]) != at:
                problems.append(f"Signal stamped {e['signal_time']} recorded at {e['at']}")
        elif e["type"] == "ORDER_SUBMITTED":
            pending_order = e
            if pending_signal is None or pending_signal["at"] != e["at"]:
                problems.append(f"Order without a signal at {e['at']}")
        elif e["type"] in ("ORDER_FILLED", "ORDER_REJECTED"):
            if pending_order is None:
                problems.append(f"Fill without an order at {e['at']}")
            elif datetime.fromisoformat(pending_order["eligible"]) > at:
                problems.append(f"Order eligible {pending_order['eligible']} filled at {e['at']}")
            pending_order = None
    return problems


def prefix_audit(data_frame, config, info, cuts, strategy_cls=RegisteredRules, slip=1, before_run=None):
    """Replay data cut at each minute and compare with the full run at that minute.

    A rule that uses a later bar of the data it is run on changes the chain or fails
    outright, so the two disagree. It cannot see a rule that reads a separate full copy
    of the data: for that, the rules get no data handle and tests/test_replay_routes.py
    limits what the replay modules may import. Returns the cuts that disagree.
    `before_run` receives each run's data, so a test can plant a leak.
    """
    full_data = MinuteData(data_frame)
    if before_run:
        before_run(full_data)
    full = ReplayEngine(full_data, config, info, slip=slip, strategy_cls=strategy_cls)
    problems = []
    done = 0
    for cut in sorted(cuts):
        if before_run:
            before_run(full_data)
        full.step(cut - done)
        done = cut
        try:
            cut_data = MinuteData(data_frame.iloc[:cut])
            if before_run:
                before_run(cut_data)
            cut_run = ReplayEngine(cut_data, config, info, slip=slip, strategy_cls=strategy_cls)
            cut_run.step(cut)
            if cut_run.chain != full.chain:
                problems.append({"cut": cut, "problem": "CHAIN_DIFFERS"})
        except IndexError:
            problems.append({"cut": cut, "problem": "NEEDED_A_LATER_BAR"})
    return problems


def strip_replay_fields(trade):
    """Remove replay-only fields so a trade can be compared with the batch record."""
    return {k: v for k, v in trade.items() if k != "uncertainty"}


def compare_with_batch(result: dict[str, Any], saved: dict[str, Any], tolerance=0.0):
    """Exact field-by-field comparison with a saved run. Returns differences, empty if identical."""
    differences = []

    def same(a, b):
        if isinstance(a, float) or isinstance(b, float):
            if a is None or b is None:
                return a is b
            return abs(a - b) <= tolerance
        return a == b

    for name in ("trades", "decisions", "sessions", "equity_ranges"):
        ours, theirs = result[name], saved[name]
        if name == "trades":
            ours = [strip_replay_fields(t) for t in ours]
        if len(ours) != len(theirs):
            differences.append({"section": name, "problem": "COUNT", "replay": len(ours), "saved": len(theirs)})
        for i, (a, b) in enumerate(zip(ours, theirs)):
            for key in sorted(set(a) | set(b)):
                if not same(a.get(key), b.get(key)):
                    differences.append({"section": name, "row": i, "field": key, "replay": a.get(key), "saved": b.get(key)})
    for key, value in saved["metrics"].items():
        mine = result["metrics"].get(key)
        if isinstance(value, list):
            if any(not same(x, y) for x, y in zip(mine, value)):
                differences.append({"section": "metrics", "field": key, "replay": mine, "saved": value})
        elif not same(mine, value):
            differences.append({"section": "metrics", "field": key, "replay": mine, "saved": value})
    return differences
