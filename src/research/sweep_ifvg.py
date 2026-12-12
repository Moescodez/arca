"""MNQ-SWEEP-IFVG-v1: sell-side liquidity sweep, reclaim and bullish IFVG longs on replay_resting_limit_v2.

Rules are frozen in docs/research/sweep_ifvg/SPEC_v1.json; this module implements them and nothing else.
- Levels (PDL/PDH, Asia, London) for session D come only from bars of D's selected contract strictly before 09:30 ET.
- Rules see one completed minute at a time through the engine's clock and build 5-minute bars aligned to 09:30.
- Execution is the unedited RestingLimitV2Engine with STRUCTURAL_EXIT_V1 targets; only `_decide` (the study's account,
  sizing, attempts and lockout) is overridden here, outside the frozen modules.
Simulation only: nothing here can reach a broker.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.backtest import replay_engine as base
from src.backtest import research_execution as execution
from src.backtest.evaluation_modes import UnlimitedAccount
from src.backtest.replay_resting_limit import RestingLimitV2Engine
from src.backtest.structural_exit_engine import StructuralTargetMixin

ROOT = Path(__file__).resolve().parents[2]
SPEC_PATH = ROOT / "docs/research/sweep_ifvg/SPEC_v1.json"
STUDY_ID = "MNQ-SWEEP-IFVG-v1"
TICK = 0.25
POINT = 2.0
FEE = 1.22
RISK_USD = 200.0
DAILY_LOCK_USD = 200.0
MAX_QTY = 50
MAX_TRADES = 2
RESERVE_TICKS = 3
SIGNAL_FIRST_END, SIGNAL_LAST_END = 575, 900          # 09:35 .. 15:00 ET bar ends
RECLAIM_BARS = 6                                       # sweep bar plus the next 5
FVG_LOOKBACK_BARS = 12
INVERSION_BARS = 12
EQUAL_HIGH_TICKS = 2
SELL_SIDE = ("PDL", "ASIA_LOW", "LONDON_LOW")
BUY_SIDE = ("PDH", "ASIA_HIGH", "LONDON_HIGH")
OUTRIGHT = re.compile(r"^NQ[FGHJKMNQUVXZ]\d$")


def spec_sha() -> str:
    return hashlib.sha256(SPEC_PATH.read_bytes()).hexdigest()


def floor_tick(x: float) -> float:
    return execution.tickround(x, TICK, -1)


# ------------------------------------------------------------------------------------------------ levels (pre-open)
def window_level(bars: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> dict | None:
    """High/low of one contract's bars in [start, end), if at least half the window's minutes have a bar."""
    w = bars[(bars.ts >= start) & (bars.ts < end)]
    minutes = int((end - start) / pd.Timedelta(minutes=1))
    if minutes <= 0 or len(w) < 0.5 * minutes:
        return None
    return {"high": float(w.high.max()), "low": float(w.low.min()), "bars": int(len(w)), "minutes": minutes}


def session_levels(bars: pd.DataFrame, day: str, prior_day: str | None, prior_close: str = "16:00") -> dict:
    """Levels for session `day` from one contract's all-hours bars (ts: tz-aware ET). Uses only bars before day 09:30.

    Returns {'sell': {name: price}, 'buy': {name: price}, 'detail': {...}}; a level appears only if its window had
    coverage and nothing after the window and before 09:30 traded through it by a tick."""
    tz = "America/New_York"
    open_ts = pd.Timestamp(f"{day} 09:30", tz=tz)
    bars = bars[bars.ts < open_ts]                    # causal cut: nothing at or after the open can be seen
    d = date.fromisoformat(day)
    windows = {"ASIA": (pd.Timestamp(f"{d - timedelta(days=1)} 20:00", tz=tz), pd.Timestamp(f"{d} 00:00", tz=tz)),
               "LONDON": (pd.Timestamp(f"{d} 02:00", tz=tz), pd.Timestamp(f"{d} 05:00", tz=tz))}
    if prior_day:
        windows["PD"] = (pd.Timestamp(f"{prior_day} 09:30", tz=tz), pd.Timestamp(f"{prior_day} {prior_close}", tz=tz))
    sell, buy, detail = {}, {}, {}
    for key, (a, b) in windows.items():
        lvl = window_level(bars, a, b)
        detail[key] = lvl
        if lvl is None:
            continue
        after = bars[(bars.ts >= b) & (bars.ts < open_ts)]
        lo_name, hi_name = ("PDL", "PDH") if key == "PD" else (f"{key}_LOW", f"{key}_HIGH")
        if after.empty or after.low.min() > lvl["low"] - TICK + 1e-9:
            sell[lo_name] = lvl["low"]
        if after.empty or after.high.max() < lvl["high"] + TICK - 1e-9:
            buy[hi_name] = lvl["high"]
    return {"sell": sell, "buy": buy, "detail": detail}


# ------------------------------------------------------------------------------------------------ rules
class SweepIfvgRules(base.RegisteredRules):
    """Arm A (sweep + reclaim) or Arm B (sweep + bullish IFVG) on completed 5-minute bars. Long only.

    Bound per run with `bind(levels, regimes)`; `levels[session]` is the pre-open table from `session_levels`.
    Every candidate, traded or skipped, is appended to `self.log` (geometry only, never an outcome)."""

    LEVELS: dict = {}
    REGIMES: dict = {}

    def __init__(self, config, evaluation_sessions, tick=TICK):
        super().__init__(config, evaluation_sessions, tick)
        self.arm = config["arm"]
        self.target_mode = config["target"]
        self.reward = float(config.get("reward_risk", 0) or 0)
        self.five = base.BarBuilder(5)
        self.log: list[dict] = []
        self._reset(None)

    @classmethod
    def bind(cls, levels: dict, regimes: dict | None = None):
        return type(cls.__name__ + "Bound", (cls,), {"LEVELS": levels, "REGIMES": regimes or {}})

    def _reset(self, session):
        self.day = session
        self.bars: list[dict] = []
        table = self.LEVELS.get(session, {"sell": {}, "buy": {}}) if session else {"sell": {}, "buy": {}}
        self.seq = {n: {"level": p, "state": "ARMED"} for n, p in sorted(table["sell"].items(), key=lambda kv: kv[1])}
        self.buy = {n: {"price": p, "taken": False} for n, p in table["buy"].items()}
        self.fvgs: list[dict] = []
        self.pivots: list[tuple[int, float]] = []

    def on_minute(self, m, emit):
        if m.session != self.day:
            self._reset(m.session)
        bar = self.five.add(m)
        if bar is None:
            return None
        return self._on_bar(bar, m)

    # -------------------------------------------------------------------------------------------- per 5-minute bar
    def _on_bar(self, r, m):
        t = self.tick
        i = len(self.bars)
        b = {"i": i, "o": r.open, "h": r.high, "l": r.low, "c": r.close, "v": r.volume, "end": r.end_minute, "iso_end": r.iso_end}
        self.bars.append(b)
        for lvl in self.buy.values():                      # untaken up to and including this bar
            if r.high >= lvl["price"] + t - 1e-9:
                lvl["taken"] = True
        if i >= 2 and r.high <= self.bars[i - 2]["l"] - t + 1e-9:
            self.fvgs.append({"end": i, "top": self.bars[i - 2]["l"], "bottom": r.high, "first_inv": None})
        for f in self.fvgs:
            if f["first_inv"] is None and f["end"] < i and r.close >= f["top"] + t - 1e-9:
                f["first_inv"] = i
        self._pivots(i)
        if r.end_minute > SIGNAL_LAST_END:
            for s in self.seq.values():
                if s["state"] in ("SWEPT", "RECLAIMED"):
                    s["state"] = "EXPIRED_CUTOFF"
            return None
        signal = None
        for name, s in self.seq.items():                    # lowest level first
            fired = self._advance(name, s, b)
            if fired and signal is None:
                signal = fired
            elif fired:
                self._log(fired, "SAME_BAR_DUPLICATE")
        if signal is None:
            return None
        if r.session not in self.evaluation:
            self._log(signal, "WARMUP_SESSION")
            return None
        return self._finalise(signal, r, m)

    def _pivots(self, i):
        if i < 4:
            return
        j, bs, t = i - 2, self.bars, self.tick
        hj = bs[j]["h"]
        if all(hj > bs[k]["h"] for k in (j - 2, j - 1, j + 1, j + 2)):
            for pj, ph in self.pivots:
                if abs(ph - hj) <= EQUAL_HIGH_TICKS * t + 1e-9:
                    level = max(ph, hj)
                    # untaken: no bar after the first pivot, up to this confirming bar, traded a tick above the level
                    if not any(x["h"] >= level + t - 1e-9 for x in bs[pj + 1:i + 1]):
                        self.buy[f"EQUAL_HIGHS@{pj}-{j}"] = {"price": level, "taken": False}
            self.pivots.append((j, hj))

    def _advance(self, name, s, b):
        t, i, L = self.tick, b["i"], s["level"]
        st = s["state"]
        if st == "ARMED":
            if b["l"] <= L - t + 1e-9:
                s.update(state="SWEPT", first=i, sweep_low=b["l"])
                st = "SWEPT"
            else:
                return None
        if st == "SWEPT":
            if i != s["first"]:
                s["sweep_low"] = min(s["sweep_low"], b["l"])
            if b["c"] >= L + t - 1e-9:
                s.update(state="RECLAIMED", reclaim=i)
                if self.arm == "A":
                    s["state"] = "SIGNALLED"
                    return self._candidate(name, s, b, None)
                st = "RECLAIMED"
            elif i - s["first"] >= RECLAIM_BARS - 1:
                s["state"] = "NO_RECLAIM"
                return None
            else:
                return None
        if st == "RECLAIMED":                               # Arm B only
            if i > s["reclaim"] and b["l"] < s["sweep_low"] - 1e-9:
                s["state"] = "CANCELLED_NEW_LOW"
                return None
            if i - s["reclaim"] > INVERSION_BARS:
                s["state"] = "NO_INVERSION"
                return None
            if b["c"] < L + t - 1e-9:
                return None
            cands = [f for f in self.fvgs if f["end"] >= s["first"] - FVG_LOOKBACK_BARS and f["end"] < i
                     and (f["first_inv"] is None or f["first_inv"] >= s["first"]) and b["c"] >= f["top"] + t - 1e-9]
            if cands:
                s["state"] = "SIGNALLED"
                return self._candidate(name, s, b, max(cands, key=lambda f: f["top"]))
        return None

    def _candidate(self, name, s, b, fvg):
        return {"level_name": name, "level": s["level"], "sweep_low": s["sweep_low"], "first_sweep_bar": s["first"],
                "reclaim_bar": s["reclaim"], "signal_bar": b["i"], "fvg_top": fvg["top"] if fvg else None,
                "fvg_bottom": fvg["bottom"] if fvg else None, "fvg_end_bar": fvg["end"] if fvg else None,
                "close": b["c"], "volume": b["v"], "end_minute": b["end"], "iso_end": b["iso_end"]}

    def _finalise(self, c, r, m):
        t = self.tick
        limit = float(r.close) + t
        stop = floor_tick(c["sweep_low"] - t)
        risk = limit - stop
        c.update(limit=limit, stop=stop, risk_points=risk)
        above = sorted((v["price"], n) for n, v in self.buy.items() if not v["taken"] and v["price"] - t > limit + 1e-9)
        c["buy_side_above"] = [(n, p) for p, n in above]
        pick = None
        for p, n in above:
            rr = ((p - t) - limit) / risk
            if rr >= 1 - 1e-9:
                pick = (p, n, rr)
                break
        # v2 descriptive context (never a filter in FIXED_R mode): where the nearest untaken buy-side level >= 1R sits
        c["liq_context"] = "NONE_GE_1R" if pick is None else "IN_1R_2R" if pick[2] <= 2 + 1e-9 else "ABOVE_2R"
        if self.target_mode == "LIQUIDITY":
            if pick is None or pick[2] > 2 + 1e-9:
                c.update(target_name=pick[1] if pick else None, planned_r=pick[2] if pick else None)
                self._log(c, "NO_TARGET_IN_1R_2R")
                return None
            target, c["target_name"], c["planned_r"] = pick[0] - t, pick[1], pick[2]
        else:
            target = floor_tick(limit + self.reward * risk)
            c.update(target_name=f"FIXED_{self.reward:g}R", planned_r=(target - limit) / risk)
        c["target_price"] = target
        self._log(c, "SIGNAL")
        return {"config": self.config["id"], "session": r.session, "contract": r.contract, "signal_time": r.iso_end, "direction": 1,
                "signal_close": float(r.close), "stop": stop, "limit": limit, "prior5_volume": float(r.volume), "htf_aligned": True,
                "signal_eligible": True, "reason": "ELIGIBLE", "setup": f"{self.arm}:{c['level_name']}",
                "volatility_regime": str(self.REGIMES.get(r.session, {}).get("tercile")), "atr": 0., "target_price": target,
                "initial_rr": c["planned_r"], "level_name": c["level_name"], "target_name": c["target_name"],
                "end_minute": int(r.end_minute), "risk_points": risk, "planned_r": c["planned_r"], "sweep_low": c["sweep_low"],
                "fvg_top": c["fvg_top"], "level": c["level"], "liq_context": c["liq_context"]}

    def _log(self, c, status):
        self.log.append({**c, "session": self.day, "status": status})


class TwinRules(base.RegisteredRules):
    """Matched random long entries: at scheduled (session, 5-minute bar end) a long with a given stop distance and R."""

    SCHEDULE: dict = {}

    def __init__(self, config, evaluation_sessions, tick=TICK):
        super().__init__(config, evaluation_sessions, tick)
        self.five = base.BarBuilder(5)

    @classmethod
    def bind(cls, schedule: dict):
        return type(cls.__name__ + "Bound", (cls,), {"SCHEDULE": schedule})

    def on_minute(self, m, emit):
        r = self.five.add(m)
        if r is None:
            return None
        item = self.SCHEDULE.get((r.session, r.end_minute))
        if item is None or r.session not in self.evaluation:
            return None
        dist, rr = item
        limit = float(r.close) + self.tick
        stop = floor_tick(limit - dist)
        risk = limit - stop
        target = floor_tick(limit + rr * risk)
        return {"config": self.config["id"], "session": r.session, "contract": r.contract, "signal_time": r.iso_end, "direction": 1,
                "signal_close": float(r.close), "stop": stop, "limit": limit, "prior5_volume": float(r.volume), "htf_aligned": True,
                "signal_eligible": True, "reason": "ELIGIBLE", "setup": "RANDOM_TWIN", "volatility_regime": "MATCHED", "atr": 0.,
                "target_price": target, "initial_rr": rr}


# ------------------------------------------------------------------------------------------------ engine (study account)
class SweepIfvgEngine(StructuralTargetMixin, RestingLimitV2Engine):
    """replay_resting_limit_v2 + STRUCTURAL_EXIT_V1 targets with the study's account: $200 risk incl. costs, $200 daily
    realised-loss lockout, 2 filled trades a session, 50 micros, NQ-notional 1% volume cap, no account closure."""

    model = "replay_resting_limit_v2"
    mode = "SWEEP_IFVG_STUDY_ACCOUNT"

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.account = UnlimitedAccount()

    def _decide(self, signal, m):
        if self.pending_order is not None and "expires_utc" in self.pending_order and self.clock_utc >= self.pending_order["expires_utc"]:
            self._expire(self.pending_order, "ONE_ENTRY_BAR_ELAPSED")
        decision = dict(signal)
        decision["trial_id"] = f"{STUDY_ID}-{self.config['id']}-slip{self.slip}"
        day = self.pnl - self.day_start_pnl
        worst = signal["limit"] - signal["stop"]
        per = (worst + RESERVE_TICKS * self.tick) * self.point + self.fee
        cap = min(RISK_USD, DAILY_LOCK_USD + day)
        qty = min(MAX_QTY, int(max(0., cap) // per)) if per > 0 else 0
        reason = None
        if m.session in self.roll_sessions:
            reason = "ROLL_SESSION_EXCLUDED"
        elif self.clock_utc < self.available_utc:
            reason = "POSITION_OPEN"
        elif self.pending_order is not None:
            reason = "ORDER_PENDING"
        elif self.day_trades >= MAX_TRADES:
            reason = "DAILY_TRADE_CAP"
        elif day <= -DAILY_LOCK_USD + 1e-9:
            reason = "DAILY_LOCKOUT"
        elif self.blocked_by_gap:
            reason = "DATA_GAP_SESSION_BLOCKED"
        elif worst <= 0:
            reason = "NONPOSITIVE_STOP_DISTANCE"
        elif qty < 1:
            reason = "RISK_CAP_TOO_SMALL"
        elif qty / 10 > .01 * signal["prior5_volume"] + 1e-9:
            reason = "LIQUIDITY_CAP_REJECTED"
        decision.update(planned_quantity=qty, risk_cap=cap, worst_planned_risk=qty * per)
        decision["disposition"] = reason or "ORDER_SUBMITTED"
        self.decisions.append(decision)
        self._emit("SIGNAL", direction=1, signal_time=signal["signal_time"], signal_close=signal["signal_close"], stop=signal["stop"],
                   limit=signal["limit"], setup=signal["setup"], contract=signal["contract"])
        self._emit("DECISION", disposition=decision["disposition"], signal_time=signal["signal_time"], planned_quantity=qty,
                   risk_cap=cap, worst_planned_risk=decision["worst_planned_risk"])
        if reason is None:
            self.pending_order = {"decision": decision, "signal": signal, "eligible_utc": self.clock_utc, "session": m.session,
                                  "quantity": qty, "expires_utc": self.clock_utc + self.config["tf"] * 60}
            self._emit("ORDER_SUBMITTED", order_type="RESTING_LIMIT_ONE_ENTRY_BAR", direction=1, quantity=qty, limit=signal["limit"],
                       eligible=m.iso_end_et, slip_ticks=self.slip)


def config(arm: str, target: str = "LIQUIDITY", reward: float | None = None) -> dict:
    tag = "LIQ" if target == "LIQUIDITY" else f"R{reward:g}"
    cfg = {"id": f"SWEEP_IFVG_{arm}_{tag}", "family": "SWEEP_IFVG", "tf": 5, "exit": "STRUCTURAL", "arm": arm, "target": target}
    if reward is not None:
        cfg["reward_risk"] = reward    # the engine's own placeholder target; STRUCTURAL_EXIT_V1 replaces it with target_price
    return cfg


def run_arm(data: base.MinuteData, info: dict, levels: dict, regimes: dict, arm: str, target="LIQUIDITY", reward=None, slip=1):
    rules = SweepIfvgRules.bind(levels, regimes)
    e = SweepIfvgEngine(data, config(arm, target, reward), info, product="MNQ", slip=slip, strategy_cls=rules)
    e.run()
    return e


def run_twins(data, info, schedule: dict, slip=1, tag="C"):
    cfg = {"id": f"SWEEP_IFVG_TWIN_{tag}", "family": "SWEEP_IFVG", "tf": 5, "exit": "STRUCTURAL", "arm": "TWIN", "target": "TWIN"}
    e = SweepIfvgEngine(data, cfg, info, product="MNQ", slip=slip, strategy_cls=TwinRules.bind(schedule))
    e.run()
    return e


def census(data: base.MinuteData, info: dict, levels: dict, regimes: dict, arm: str) -> list[dict]:
    """Outcome-blind: drive the rules alone over the minutes (no orders, no fills, no exits) and return every candidate."""
    rules = SweepIfvgRules.bind(levels, regimes)(config(arm), info["evaluation_sessions"], TICK)
    noop = lambda *a, **k: None
    for i in range(data.n):
        rules.on_minute(data.bar(i), noop)
    return rules.log


def audit_trades(engine) -> list[str]:
    """Every fill could have happened: entry and exit prices inside their minute's range, entry after the signal,
    quantity and opening risk inside the study caps. Returns problems, empty if clean."""
    d = engine.data
    index = {iso: i for i, iso in enumerate(d.iso_et)}
    problems = []
    for t in engine.trades:
        i, j = index.get(t["entry_time"]), index.get(t["exit_time"])
        if i is None or j is None:
            problems.append(f"{t['signal_time']}: entry/exit minute missing")
            continue
        slip = engine.slip * engine.tick
        if t.get("fill_kind") == "AT_OPEN":
            # filled at the minute's open; the price adds the slippage ticks as a cost, capped at the limit
            if not (abs(t["entry_minute_open"] - d.open[i]) < 1e-9 and d.open[i] - 1e-9 <= t["entry"] <= d.open[i] + slip + 1e-9):
                problems.append(f"{t['signal_time']}: AT_OPEN entry {t['entry']} inconsistent with open {d.open[i]}")
        elif not (d.low[i] <= t["entry"] - engine.tick + 1e-9 and t["entry"] <= d.high[i] + 1e-9):
            problems.append(f"{t['signal_time']}: THROUGH entry {t['entry']} not traded through in minute {d.low[i]}..{d.high[i]}")
        if not d.low[j] - slip - 1e-9 <= t["exit"] <= d.high[j] + 1e-9:
            problems.append(f"{t['signal_time']}: exit {t['exit']} outside minute {d.low[j]}..{d.high[j]} (less slippage)")
        if pd.Timestamp(t["entry_time"]) < pd.Timestamp(t["signal_time"]):
            problems.append(f"{t['signal_time']}: entry before signal")
        if not 1 <= t["quantity"] <= MAX_QTY or t["initial_risk_usd"] > RISK_USD + 1e-6:
            problems.append(f"{t['signal_time']}: quantity {t['quantity']} or opening risk {t['initial_risk_usd']:.2f} outside caps")
    for s in engine.sessions:
        if s["trades"] > MAX_TRADES:
            problems.append(f"{s['session']}: {s['trades']} trades")
    return problems


# ------------------------------------------------------------------------------------------------ matched control
def regime_table(session_ranges: list[tuple[str, float]], lookback=14, min_history=20) -> dict[str, dict]:
    """Session regime = mean RTH range of the `lookback` prior admitted sessions; tercile against strictly earlier regimes."""
    out, values = {}, []
    for k, (day, _) in enumerate(session_ranges):
        prior = [r for _, r in session_ranges[max(0, k - lookback):k]]
        reg = float(np.mean(prior)) if len(prior) == lookback else None
        tercile = None
        if reg is not None and len(values) >= min_history:
            a, b = np.quantile(values, [1 / 3, 2 / 3])
            tercile = 0 if reg <= a else 1 if reg <= b else 2
        out[day] = {"regime": reg, "tercile": tercile}
        if reg is not None:
            values.append(reg)
    return out


def twin_schedule(trades: list[dict], regimes: dict, sessions: list[str], seed: int) -> tuple[dict, list[dict]]:
    """One twin per real trade: other session, same tercile, bar end within 30 min (09:35..15:00), scaled stop, same R."""
    rng = np.random.default_rng(seed)
    by_tercile: dict[Any, list[str]] = {}
    for s in sessions:
        tq = regimes.get(s, {}).get("tercile")
        if tq is not None:
            by_tercile.setdefault(tq, []).append(s)
    schedule, rows = {}, []
    for t in trades:
        s = t["session"]
        rs = regimes.get(s, {})
        pool = [x for x in by_tercile.get(rs.get("tercile"), []) if x != s]
        if not pool or not rs.get("regime"):
            rows.append({"trade": t["signal_time"], "twin": None, "reason": "NO_POOL"})
            continue
        end = int(t["end_minute"])
        for _ in range(50):
            day = pool[int(rng.integers(len(pool)))]
            minute = int(np.clip(end + 5 * int(rng.integers(-6, 7)), SIGNAL_FIRST_END, SIGNAL_LAST_END))
            if (day, minute) not in schedule:
                break
        else:
            rows.append({"trade": t["signal_time"], "twin": None, "reason": "NO_FREE_SLOT"})
            continue
        dist = max(TICK, floor_tick(t["risk_points"] * regimes[day]["regime"] / rs["regime"]))
        schedule[(day, minute)] = (dist, float(t["planned_r"]))
        rows.append({"trade": t["signal_time"], "twin": f"{day}@{minute}", "dist": dist, "r": float(t["planned_r"])})
    return schedule, rows


# ------------------------------------------------------------------------------------------------ data (Databento NQ 1m)
def load_all_hours(raw_dir: Path, start: date, end: date) -> pd.DataFrame:
    """Outright NQ minutes of every hour in [start - 4 days, end + 1 day] (ts in ET). The protected-window guard runs first."""
    from src.data_acquisition.protected import assert_permitted
    assert_permitted("NQ", start, end)
    lo = pd.Timestamp(start - timedelta(days=4), tz="America/New_York")
    hi = pd.Timestamp(end + timedelta(days=1), tz="America/New_York")
    frames = []
    for path in sorted(Path(raw_dir).glob("ohlcv-1m_*.csv")):
        df = pd.read_csv(path, usecols=["ts_event", "open", "high", "low", "close", "volume", "symbol"], dtype={"symbol": str})
        df = df[df.symbol.str.match(OUTRIGHT)].copy()
        df["ts"] = pd.to_datetime(df.ts_event, utc=True).dt.tz_convert("America/New_York")
        df = df[(df.ts >= lo) & (df.ts < hi)]
        frames.append(df[["ts", "symbol", "open", "high", "low", "close", "volume"]].astype(
            {"open": float, "high": float, "low": float, "close": float, "volume": float}))
    out = pd.concat(frames, ignore_index=True)
    if str(out.ts.dt.tz) != "America/New_York":
        raise ValueError("raw timestamps lost their timezone")
    out = out.sort_values(["symbol", "ts"], kind="mergesort").reset_index(drop=True)
    if out.duplicated(["symbol", "ts"]).any():
        raise ValueError("duplicate raw minutes across files")
    return out


def rth_raw(all_hours: pd.DataFrame) -> dict:
    """(ticker, session) -> collector raw rows, regular-hours minutes only (as c1_hist_b.load_raw builds them)."""
    clock = all_hours.ts.dt.hour * 60 + all_hours.ts.dt.minute
    r = all_hours[(clock >= 570) & (clock < 960) & (all_hours.ts.dt.weekday < 5)]
    frame = pd.DataFrame({"window_start": r.ts.dt.tz_convert("UTC").astype("int64").to_numpy(), "open": r.open.to_numpy(),
                          "high": r.high.to_numpy(), "low": r.low.to_numpy(), "close": r.close.to_numpy(), "volume": r.volume.to_numpy(),
                          "session_end_date": r.ts.dt.date.astype(str).to_numpy(), "ticker": r.symbol.to_numpy()})
    return {(t, d): g.reset_index(drop=True) for (t, d), g in frame.groupby(["ticker", "session_end_date"], sort=True)}


def prepare_window(raw_dir: Path, calendar_path: Path, start: date, end: date, warmup: int = 20) -> dict:
    """Admission (collector rules via c1_hist_b.admit), MinuteData, pre-open level tables, regimes and roll sessions."""
    from src.paper_execution.runner import minute_frame
    from src.research.c1_hist_b import admit
    cal = json.loads(Path(calendar_path).read_text())
    scheduled = [s for s in cal["scheduled_sessions"] if start.isoformat() <= s <= end.isoformat()]
    early = cal.get("early_close", {})
    allh = load_all_hours(raw_dir, start, end)
    adm = admit(rth_raw(allh), scheduled, early)
    rows = pd.concat(adm["frames"], ignore_index=True)
    data = minute_frame(rows, "MNQ")
    admitted = adm["admitted"]
    selected = {r["session"]: r["selected_contract"] for r in adm["rows"]}
    sched_index = {s: k for k, s in enumerate(scheduled)}
    by_symbol = {s: g.reset_index(drop=True) for s, g in allh.groupby("symbol", sort=False)}
    levels, ranges, rolls, prev = {}, [], [], None
    day_range = (rows.groupby("session_end_date").high.max() - rows.groupby("session_end_date").low.min()).to_dict()
    for day in admitted:
        c = selected[day]
        k = sched_index[day]
        prior = scheduled[k - 1] if k > 0 else None
        close = "13:00" if prior in early else "16:00"
        levels[day] = session_levels(by_symbol.get(c, allh.iloc[:0]), day, prior, close)
        ranges.append((day, float(day_range[day])))
        if prev is not None and selected[prev] != c:
            rolls.append(day)
        prev = day
    regimes = regime_table(ranges)
    return {"data": data, "frame": rows, "admission": {k: v for k, v in adm.items() if k != "frames"}, "scheduled": scheduled, "admitted": admitted,
            "levels": levels, "regimes": regimes, "info": {"evaluation_sessions": admitted[warmup:], "warmup_sessions": admitted[:warmup],
                                                           "roll_sessions": rolls}}
