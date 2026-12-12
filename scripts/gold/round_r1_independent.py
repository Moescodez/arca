#!/usr/bin/env python3
"""Independent implementation of R1 (GOLD-ROUND-NUMBER-SPEC-v1), for verification and the placebo benchmark.

Imports no Arca engine, rule or spec code: the numbers come from the registered spec in registration.json, and the
minutes from the admitted snapshot. It re-implements the R1 rule, the event-clock entry timing, gold_batch_compat_v1
fills and the fixed-risk ledger in plain Python, so that agreement with the engine's ledger is evidence that both
read the specification the same way.
"""
from __future__ import annotations

import math
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ET = ZoneInfo("America/New_York")
MIN = 60_000_000_000
TICK, POINT, FEE = 0.10, 10.0, 1.92


def _tick(x: float) -> float:
    return round(round(x / TICK) * TICK, 10)


def _away(price: float, entry: float) -> float:
    return _tick(math.floor(price / TICK + 1e-9) * TICK) if price < entry else _tick(math.ceil(price / TICK - 1e-9) * TICK)


def _toward(price: float, entry: float) -> float:
    return _tick(math.floor(price / TICK + 1e-9) * TICK) if price > entry else _tick(math.ceil(price / TICK - 1e-9) * TICK)


def _et_ns(day: str, hhmm: str, days: int = 0) -> int:
    d = pd.Timestamp(day) + pd.Timedelta(days=days)
    return pd.Timestamp(f"{d.date()} {hhmm}", tz=ET).tz_convert("UTC").value


def _iso(ns: int) -> str:
    return pd.Timestamp(int(ns), tz="UTC").tz_convert(ET).isoformat()


class Snapshot:
    """Sessions in file order, minutes per session, ATR20 per session."""

    def __init__(self, frame: pd.DataFrame):
        frame = frame.sort_values("ts_ns", kind="stable")
        self.order = list(dict.fromkeys(frame.session.astype(str)))
        self.s = {}
        for day, g in frame.groupby(frame.session.astype(str), sort=False):
            self.s[day] = {"ts": g.ts_ns.astype("int64").to_numpy(), "o": g.open.astype(float).to_numpy(), "h": g.high.astype(float).to_numpy(),
                           "l": g.low.astype(float).to_numpy(), "c": g.close.astype(float).to_numpy(), "v": g.volume.astype(float).to_numpy(),
                           "contract": str(g.contract.iloc[0])}
        trs = []
        for i, day in enumerate(self.order):
            x = self.s[day]
            h, l = float(x["h"].max()), float(x["l"].min())
            prev = self.s[self.order[i - 1]] if i else None
            if prev is not None and prev["contract"] == x["contract"]:
                pc = float(prev["c"][-1])
                trs.append(max(h, pc) - min(l, pc))
            else:
                trs.append(h - l)
        self.atr = {day: (float(np.mean(trs[i - 20:i])) if i >= 20 else None) for i, day in enumerate(self.order)}


def candidates(snap: Snapshot, day: str, rules: dict) -> dict:
    """Offset-independent facts for one session: bars in the window, in order, with coverage and the prior range."""
    x, atr = snap.s[day], snap.atr[day]
    if atr is None:
        return {"reason": "ATR_UNAVAILABLE", "bars": []}
    so = _et_ns(day, "18:00", -1)
    a, b = _et_ns(day, rules["window_start"]), _et_ns(day, rules["window_end"])
    ts = x["ts"]
    buckets: dict[int, list[int]] = {}
    for k in np.nonzero((ts >= a) & (ts < b))[0]:
        start = int(ts[k] - ts[k] % (5 * MIN))
        if start >= a and start + 5 * MIN <= b:
            buckets.setdefault(start, []).append(int(k))
    bars = []
    for start in sorted(buckets):
        ks, end = buckets[start], start + 5 * MIN
        present = ts[(ts >= so) & (ts < end)]
        expected = (end - so) // MIN
        edges = np.concatenate([[so - MIN], present, [end]])
        covered = expected > 0 and len(present) / expected >= 0.98 and int((np.diff(edges) // MIN - 1).max()) <= 5
        before = (ts >= so) & (ts < start)
        bars.append({"start": start, "end": end, "covered": bool(covered), "open": float(x["o"][ks[0]]), "high": float(x["h"][ks].max()),
                     "low": float(x["l"][ks].min()), "close": float(x["c"][ks[-1]]), "volume": float(x["v"][ks].sum()),
                     "pre_high": float(x["h"][before].max()) if before.any() else None,
                     "pre_low": float(x["l"][before].min()) if before.any() else None})
    return {"reason": None, "bars": bars, "atr": atr}


def _cents(x):
    return int(round(x * 100))


def find_signal(c: dict, rules: dict, offset: float):
    if c["reason"]:
        return c["reason"], None
    atr, sp, off, t = c["atr"], _cents(rules["spacing"]), _cents(offset), _cents(TICK)
    for bar in c["bars"]:
        if not bar["covered"]:
            return "GAP_RULE", None
        if bar["pre_high"] is None:
            continue
        hits = []
        up = (off + (math.floor((_cents(bar["pre_high"]) + t - off) / sp) + 1) * sp) / 100
        if (bar["open"] < up - 1e-9 and bar["high"] >= up - TICK - 1e-9 and bar["high"] <= up + rules["shallow"] * atr + 1e-9
                and bar["close"] <= up - rules["reject"] * atr + 1e-9):
            hits.append((-1, up))
        dn = (off + (math.ceil((_cents(bar["pre_low"]) - t - off) / sp) - 1) * sp) / 100
        if (bar["open"] > dn + 1e-9 and bar["low"] <= dn + TICK + 1e-9 and bar["low"] >= dn - rules["shallow"] * atr - 1e-9
                and bar["close"] >= dn + rules["reject"] * atr - 1e-9):
            hits.append((1, dn))
        if len(hits) == 1:
            return "SIGNAL", (bar, hits[0][0], hits[0][1], atr)
    return "NO_SIGNAL", None


def simulate(snap: Snapshot, day: str, sig, rules: dict, target_r: float, fee: float = FEE):
    """Event-clock timing, gold_batch_compat_v1 fills, fixed-risk ledger sizing. Returns (reason, trade | None)."""
    bar, d, level, atr = sig
    x = snap.s[day]
    ts = x["ts"]
    stop_price = level - d * rules["stop"] * atr
    plan_entry = _tick(bar["close"] + d * TICK)
    plan_stop = _away(stop_price, plan_entry)
    worst = d * (plan_entry - plan_stop)
    if worst <= 0:
        return "NONPOSITIVE_STOP_DISTANCE", None
    per = (worst + 3 * TICK) * POINT + fee
    qty = min(10, int(rules["risk_cap"] // per))
    if qty < 1:
        return "RISK_OR_LIQUIDITY_CAP", None
    if qty > int(bar["volume"] * 0.01):
        return "LIQUIDITY_CAP_REJECTED", None
    known = np.nonzero(ts + MIN >= bar["end"])[0]                 # the minute at whose end the bar is known
    if not len(known) or known[0] + 1 >= len(ts):
        return "ENTRY_MINUTE_MISSING", None
    i = int(known[0]) + 1
    time_exit = bar["end"] + rules["hold"] * MIN
    end = min(time_exit, _et_ns(day, "16:55"))
    if ts[i] >= end:
        return "ENTRY_MINUTE_MISSING", None
    entry = _tick(x["o"][i] + d * TICK)
    stop = _away(stop_price, entry)
    if d * (entry - stop) <= 0:
        return "GAP_INVALIDATED_STOP", None
    target = _toward(entry + target_r * (entry - stop), entry)
    if d * (target - entry) <= 0:
        return "TARGET_INVALID", None
    exit_price = reason = exit_k = None
    k = i
    while k < len(ts) and ts[k] < end:
        o, h, l = x["o"][k], x["h"][k], x["l"][k]
        adverse, favourable = (l, h) if d == 1 else (h, l)
        first = k == i
        if not first and d * (o - stop) <= 0:
            exit_price, reason, exit_k = o, "STOP_GAP", k
            break
        if d * (adverse - stop) <= 0:
            exit_price, reason, exit_k = _tick(stop - d * TICK), "STOP", k
            break
        if not first and d * (favourable - target) >= TICK - 1e-9:
            exit_price, reason, exit_k = target, "TARGET", k
            break
        k += 1
    if exit_price is None:
        exit_k = k - 1
        exit_price = _tick(x["c"][exit_k] - d * TICK)
        reason = "TIME_EXIT" if end == time_exit else "FLAT_1655"
    gross = d * (exit_price - entry) * POINT * qty
    net = gross - fee * qty
    opening = (d * (entry - stop) + TICK) * POINT * qty + fee * qty
    return "FILLED", {"session": day, "direction": d, "level": level, "signal_time": _iso(bar["end"]), "entry_time": _iso(ts[i]),
                      "exit_time": _iso(ts[exit_k]), "entry": entry, "initial_stop": stop, "target": target, "exit": exit_price,
                      "exit_reason": reason, "quantity": qty, "gross_pnl": gross, "fees": fee * qty, "net_pnl": net,
                      "initial_risk_usd": opening, "net_r": net / opening}


def rules_from(spec: dict) -> dict:
    """The numbers the verifier needs, parsed from the registered spec text and constants."""
    c = spec["constants"]
    return {"spacing": c["SPACING_USD"], "window_start": c["WINDOW_START_ET"], "window_end": c["WINDOW_END_ET"], "shallow": c["SHALLOW_ATR"],
            "reject": c["REJECT_ATR"], "stop": c["STOP_ATR"], "hold": c["HOLD_MINUTES"], "risk_cap": c["RISK_CAP_USD"]}


def run(snap: Snapshot, evaluation: list[str], rules: dict, target_r: float, offset: float = 0.0, cache: dict | None = None):
    trades, decisions = [], []
    for day in evaluation:
        c = cache[day] if cache is not None and day in cache else candidates(snap, day, rules)
        if cache is not None:
            cache[day] = c
        reason, sig = find_signal(c, rules, offset)
        if sig is not None:
            reason, trade = simulate(snap, day, sig, rules, target_r)
            if trade:
                trades.append(trade)
        decisions.append({"session": day, "reason": reason})
    return trades, decisions
