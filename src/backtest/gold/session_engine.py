"""replay_session_anchor_v1: session-anchored replay for gold hypotheses G1 to G6.

A new module. It does not import or edit research_workbench.py, research_execution.py or
replay_engine.py; the frozen account rules are re-implemented here from their published
formulas (see session_specs.COMMON["sizing"] and ["account"]).

Inputs are the admission v3 full-session snapshot and its session table. Every decision is
made from minutes that have closed; stops, targets and time exits follow session_specs.COMMON.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

ET, LON = "America/New_York", "Europe/London"
MIN = 60_000_000_000
TICK, POINT = 0.10, 10.0
MODEL = "replay_session_anchor_v1"


def at(session: str, hhmm: str, tz: str, days: int = 0) -> int:
    day = (pd.Timestamp(session) + pd.Timedelta(days=days)).date()
    return pd.Timestamp(f"{day} {hhmm}", tz=tz).tz_convert("UTC").value


def iso(ns: int) -> str:
    return pd.Timestamp(ns, tz="UTC").tz_convert(ET).isoformat()


def ticks(x: float) -> float:
    return round(round(x / TICK) * TICK, 10)


def away(price: float, entry: float) -> float:
    """Round a stop to the tick, away from the entry."""
    return ticks(math.floor(price / TICK + 1e-9) * TICK) if price < entry else ticks(math.ceil(price / TICK - 1e-9) * TICK)


def toward(price: float, entry: float) -> float:
    """Round a target to the tick, toward the entry."""
    return ticks(math.floor(price / TICK + 1e-9) * TICK) if price > entry else ticks(math.ceil(price / TICK - 1e-9) * TICK)


class Market:
    """Full-session minutes per session, with coverage and 5-minute bars on the clock."""

    def __init__(self, frame: pd.DataFrame, table: pd.DataFrame):
        frame = frame.sort_values("ts_ns", kind="stable")
        self.order = list(dict.fromkeys(frame.session.astype(str)))
        self.table = table.set_index("session")
        self.data = {}
        for s, g in frame.groupby(frame.session.astype(str), sort=False):
            self.data[s] = {k: g[k].to_numpy() for k in ("ts_ns", "open", "high", "low", "close", "volume")}
            self.data[s]["contract"] = str(g.contract.iloc[0])
        self.atr20 = self._atr()

    def _atr(self) -> dict:
        tr, prev = {}, None
        for s in self.order:
            d = self.data[s]
            h, l, c = float(d["high"].max()), float(d["low"].min()), float(d["close"][-1])
            same = prev is not None and self.data[prev]["contract"] == d["contract"]
            pc = float(self.data[prev]["close"][-1]) if same else None
            tr[s] = (max(h, pc) - min(l, pc)) if pc is not None else (h - l)
            prev = s
        out, seq = {}, [tr[s] for s in self.order]
        for i, s in enumerate(self.order):
            out[s] = float(np.mean(seq[i - 20:i])) if i >= 20 else None
        return out

    def prior(self, s: str, k: int = 1) -> str | None:
        i = self.order.index(s)
        return self.order[i - k] if i - k >= 0 else None

    def window(self, s: str, a: int, b: int):
        d = self.data[s]
        i, j = np.searchsorted(d["ts_ns"], a, "left"), np.searchsorted(d["ts_ns"], b, "left")
        return i, j

    def coverage_ok(self, s: str, a: int, b: int) -> bool:
        i, j = self.window(s, a, b)
        ts = self.data[s]["ts_ns"][i:j]
        expected = (b - a) // MIN
        if expected <= 0 or len(ts) / expected < 0.98:
            return False
        edges = np.concatenate([[a - MIN], ts, [b]])
        return int((np.diff(edges) // MIN - 1).max()) <= 5

    def minute(self, s: str, ts: int):
        d = self.data[s]
        i = np.searchsorted(d["ts_ns"], ts, "left")
        return i if i < len(d["ts_ns"]) and d["ts_ns"][i] == ts else None

    def hilo(self, s: str, a: int, b: int):
        i, j = self.window(s, a, b)
        d = self.data[s]
        return (float(d["high"][i:j].max()), float(d["low"][i:j].min())) if j > i else (None, None)

    def bars5(self, s: str, a: int, b: int) -> list[dict]:
        """5-minute bars on the clock inside [a, b), from the minutes present."""
        i, j = self.window(s, a, b)
        d = self.data[s]
        out = {}
        for k in range(i, j):
            start = d["ts_ns"][k] - d["ts_ns"][k] % (5 * MIN)
            if start < a or start + 5 * MIN > b:
                continue
            bar = out.get(start)
            if bar is None:
                out[start] = {"start": int(start), "end": int(start + 5 * MIN), "open": float(d["open"][k]), "high": float(d["high"][k]),
                              "low": float(d["low"][k]), "close": float(d["close"][k]), "volume": float(d["volume"][k])}
            else:
                bar["high"] = max(bar["high"], float(d["high"][k])); bar["low"] = min(bar["low"], float(d["low"][k]))
                bar["close"] = float(d["close"][k]); bar["volume"] += float(d["volume"][k])
        return [out[k] for k in sorted(out)]


@dataclass
class Signal:
    direction: int
    signal_end: int           # ns; entry is the first minute starting at or after this
    plan_entry: float
    stop: Callable[[float], float] | float   # price, or a function of the actual entry
    target: Callable[[float, float], float]  # f(entry, stop) -> price
    time_exit: int
    volume: float
    detail: dict = field(default_factory=dict)


class Account:
    """Frozen EODLossLimit: floor -2000 trailing the end-of-day high, never above 0."""

    def __init__(self):
        self.high, self.floor, self.status, self.breach = 0.0, -2000.0, "SURVIVED", None

    def end_day(self, pnl):
        self.high = max(self.high, pnl)
        self.floor = min(0.0, self.high - 2000.0)

    def observe(self, pnl, when):
        if self.status == "SURVIVED" and pnl <= self.floor + 1e-9:
            self.status, self.breach = "BREACHED", when


class SessionEngine:
    model = MODEL

    def __init__(self, market: Market, hypothesis, evaluation: list[str], fee: float, flat_hhmm: str = "16:55"):
        self.m, self.h, self.evaluation, self.fee, self.flat = market, hypothesis, evaluation, fee, flat_hhmm
        self.trades, self.decisions, self.sessions = [], [], []
        self.account, self.pnl, self.chain = Account(), 0.0, "0" * 64

    def _link(self, record):
        self.chain = hashlib.sha256((self.chain + json.dumps(record, sort_keys=True, default=str)).encode()).hexdigest()

    def run(self):
        for s in self.evaluation:
            start = self.pnl
            reason, sig = self.h.signal(self.m, s)
            decision = {"session": s, "hypothesis": self.h.ID, "reason": reason}
            if sig is not None:
                decision.update(direction=sig.direction, signal_end=iso(sig.signal_end), **sig.detail)
                if self.account.status != "SURVIVED":
                    decision["reason"] = "ACCOUNT_CLOSED"
                else:
                    decision["reason"] = self._trade(s, sig, start, decision)
            self.decisions.append(decision)
            self._link(decision)
            self.sessions.append({"session": s, "net_pnl": self.pnl - start, "cumulative_net": self.pnl, "status": self.account.status})
            self.account.end_day(self.pnl)
        return self

    def _trade(self, s, sig, day_start, decision):
        d, tick = sig.direction, TICK
        plan_stop = sig.stop(sig.plan_entry) if callable(sig.stop) else sig.stop
        worst = d * (sig.plan_entry - plan_stop)
        if worst <= 0:
            return "NONPOSITIVE_STOP_DISTANCE"
        cap = min(250.0, 0.005 * (50000 + self.pnl), 500 + (self.pnl - day_start), self.pnl - self.account.floor - 1)
        per = (worst + 3 * tick) * POINT + self.fee
        qty = min(10, int(max(0.0, cap) // per)) if per > 0 else 0
        decision.update(plan_entry=sig.plan_entry, plan_stop=plan_stop, risk_cap=cap, per_contract_risk=per, planned_quantity=qty)
        if qty < 1:
            return "RISK_OR_LIQUIDITY_CAP"
        if qty > int(sig.volume * 0.01):
            return "LIQUIDITY_CAP_REJECTED"
        data = self.m.data[s]
        flat = at(s, self.flat, ET)
        end = min(sig.time_exit, flat)
        i, j = self.m.window(s, sig.signal_end, end)
        if j <= i:
            return "ENTRY_MINUTE_MISSING"
        entry = ticks(float(data["open"][i]) + d * tick)
        stop = sig.stop(entry) if callable(sig.stop) else sig.stop
        if d * (entry - stop) <= 0:
            return "GAP_INVALIDATED_STOP"
        target = sig.target(entry, stop)
        if target is None or d * (target - entry) <= 0:
            return "TARGET_INVALID"
        exit_price = reason = exit_ts = None
        worst_eq = 0.0
        for k in range(i, j):
            o, h, l, c = (float(data[x][k]) for x in ("open", "high", "low", "close"))
            adverse = l if d == 1 else h
            worst_eq = min(worst_eq, d * (adverse - entry) * POINT * qty - self.fee * qty)
            if k > i and d * (o - stop) <= 0:
                exit_price, reason, exit_ts = o, "STOP_GAP", data["ts_ns"][k]; break
            if d * (adverse - stop) <= 0:
                exit_price, reason, exit_ts = ticks(stop - d * tick), "STOP", data["ts_ns"][k]; break
            favourable = h if d == 1 else l
            if k > i and d * (favourable - target) >= tick - 1e-9:
                exit_price, reason, exit_ts = target, "TARGET", data["ts_ns"][k]; break
        if exit_price is None:
            exit_price, exit_ts = ticks(float(data["close"][j - 1]) - d * tick), data["ts_ns"][j - 1]
            reason = "TIME_EXIT" if end == sig.time_exit else "FLAT_1655"
        gross = d * (exit_price - entry) * POINT * qty
        net = gross - self.fee * qty
        risk = (d * (entry - stop) + tick) * POINT * qty + self.fee * qty
        self.account.observe(self.pnl + worst_eq, iso(int(exit_ts)))
        self.pnl += net
        trade = {"session": s, "hypothesis": self.h.ID, "contract": data["contract"], "direction": d, "signal_time": iso(sig.signal_end),
                 "entry_time": iso(int(data["ts_ns"][i])), "exit_time": iso(int(exit_ts)), "entry": entry, "initial_stop": stop, "target": target,
                 "exit": exit_price, "exit_reason": reason, "quantity": qty, "gross_pnl": gross, "fees": self.fee * qty, "net_pnl": net,
                 "initial_risk_usd": risk, "net_r": net / risk, "planned_risk_usd": per * qty, "cumulative_net": self.pnl}
        self.trades.append(trade)
        self._link(trade)
        return "FILLED"

    def result(self):
        return {"model": MODEL, "hypothesis": self.h.ID, "trades": self.trades, "decisions": self.decisions, "sessions": self.sessions,
                "account_status": self.account.status, "account_breach": self.account.breach, "evidence_chain": self.chain}
