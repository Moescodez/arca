"""R-TOUCH-LIMIT-v2: execution semantics checked against an INDEPENDENT reference written from the documented rules
(docs/REPLAY_RESTING_LIMIT_MODEL.md, docs/REPLAY_EXECUTION_MODEL.md), not from the engine code. The reference takes only the
engine's emitted signals (time, direction, limit, stop) and re-derives every gate, fill, exit and P&L itself, on randomized
synthetic sessions, at 1 and 3 ticks of slippage. Synthetic data only."""
import math

import numpy as np
import pandas as pd
import pytest

from src.backtest import replay_engine as engine
from src.backtest import replay_resting_limit as resting
from src.research.level_depletion import LevelTouchRules, rule_config_v2

TICK, PV, FEE = .25, 2.0, 1.22
DAY1, DAY2 = "2025-04-01", "2025-04-02"


def _r(x):
    return round(round(x / TICK) * TICK, 2)


def scenario(seed):
    rng = np.random.default_rng(seed)
    side = 1 if rng.random() < .5 else -1
    quiet = rng.random() < .3                                 # quiet late sessions exercise the 15:45 forced flat
    rows = []
    for day in (DAY1, DAY2):
        start = pd.Timestamp(f"{day} 09:30", tz="America/New_York")
        t0 = int(rng.integers(30, 345)) if day == DAY2 else None
        c = 100.0
        for k in range(390):
            t = start + pd.Timedelta(minutes=k)
            if day == DAY1:
                o = c = 100.0
                h, l = 100.5, 99.5
                if k == 150:
                    h, l = (105.0, 99.5) if side == 1 else (100.5, 95.0)
            elif t0 is None or k < t0:
                o = c = 100.0
                h, l = 100.25, 99.75
            elif k == t0:
                o = 100.0
                c = _r(105 + rng.uniform(-.4, .6)) if side == 1 else _r(95 + rng.uniform(-.6, .4))
                h, l = (max(105.0, c), 100.0) if side == 1 else (100.0, min(95.0, c))
            elif k == t0 + 1 and rng.random() < .5:            # open beyond the limit: pull-back fill or expiry
                prev = rows[-1]["close"]
                o = _r(prev + side * rng.uniform(.75, 2.0))
                c = _r(o - side * rng.uniform(0, 2.0))
                h, l = (max(o, c) + .25, min(o, c) - .25) if side == 1 else (max(o, c) + .25, min(o, c) - .25)
            else:
                prev = rows[-1]["close"]
                o = _r(prev + (rng.normal(0, 1.2) if rng.random() < .06 else 0))
                c = _r(o + rng.normal(0, .05 if quiet else .4))
                h = _r(max(o, c) + abs(rng.normal(0, .05 if quiet else .25)))
                l = _r(min(o, c) - abs(rng.normal(0, .05 if quiet else .25)))
            rows.append({"open": o, "high": h, "low": l, "close": c, "volume": 1e6, "session_end_date": day, "selected_contract": "MNQM5",
                         "bar_start_utc": t.tz_convert("UTC"), "bar_start_et": t, "instrument": "MNQ"})
    return pd.DataFrame(rows)


def tickround(x, d):
    return round((math.ceil(x / TICK - 1e-9) if d > 0 else math.floor(x / TICK + 1e-9)) * TICK, 10)


def reference(f, signals, s):
    """Documented rules only. signals: {minute_index: (direction, limit, stop)} for the evaluation session."""
    bars = f.reset_index(drop=True)
    day2 = bars.index[bars.session_end_date == DAY2]
    pnl, start_pnl, floor, trades_today = 0.0, 0.0, -2000.0, 0
    pos = order = None
    lock_until = -1
    out, expired = [], 0
    for j in day2:
        b = bars.loc[j]
        o, h, l, c = b.open, b.high, b.low, b.close
        minute = b.bar_start_et.hour * 60 + b.bar_start_et.minute
        if order is not None:                                   # order life: exactly the next minute, never at/after 15:45
            d, lim, stp, q = order
            order = None
            price = kind = None
            if minute < 945:
                if d * (o - lim) <= 1e-9:
                    price, kind = tickround(o + d * TICK * s, d), "AT_OPEN"
                    if d * (price - lim) > 1e-9:
                        price = lim
                elif (l <= lim - TICK + 1e-9) if d == 1 else (h >= lim + TICK - 1e-9):
                    price, kind = lim, "THROUGH"
            if price is None:
                expired += 1
            else:
                risk = d * (price - stp)
                tgt = tickround(price + d * 2 * max(risk, TICK), -d)
                pos = {"d": d, "entry": price, "stop": stp, "target": tgt, "q": q, "kind": kind, "j": j}
                trades_today += 1
        if pos is not None:
            d, stp, tgt, ex = pos["d"], pos["stop"], pos["target"], None
            stop_hit = (l <= stp + 1e-9) if d == 1 else (h >= stp - 1e-9)
            tgt_hit = (h >= tgt + TICK - 1e-9) if d == 1 else (l <= tgt - TICK + 1e-9)
            if minute >= 945:
                ex = (o - d * TICK * s, "FLAT")
            elif pos["j"] == j and pos["kind"] == "THROUGH":
                if stop_hit:
                    ex = (tickround(stp, -d) - d * TICK * s, "STOP")
                elif d * (c - tgt) >= TICK - 1e-9:
                    ex = (tgt, "TARGET")
            elif pos["j"] != j and d * (o - tgt) >= TICK - 1e-9:
                ex = (tgt, "TARGET")
            elif d * (o - stp) <= 0:
                ex = (o - d * TICK * s, "GAP_STOP")
            elif stop_hit:
                ex = (tickround(stp, -d) - d * TICK * s, "STOP")
            elif tgt_hit:
                ex = (tgt, "TARGET")
            if ex:
                net = d * (ex[0] - pos["entry"]) * PV * pos["q"] - FEE * pos["q"]
                pnl += net
                out.append({"entry": pos["entry"], "kind": pos["kind"], "exit": round(ex[0], 4), "cat": ex[1], "q": pos["q"], "net": round(net, 6)})
                pos, lock_until = None, j
        if j in signals and pos is None and order is None and j > lock_until and trades_today < 2 and pnl - start_pnl > -500:
            d, lim, stp = signals[j]
            cap = min(250., .005 * (50000 + pnl), 500 + (pnl - start_pnl), pnl - floor - 1)
            per = (d * (lim - stp) + 3 * TICK) * PV + FEE
            q = min(10, int(max(0, cap) // per)) if per > 0 else 0
            if d * (lim - stp) > 0 and q >= 1:
                order = (d, lim, stp, q)
    return out, expired


def category(reason):
    return "TARGET" if reason.startswith("TARGET") else "GAP_STOP" if reason.startswith("GAP_STOP") else \
        "FLAT" if "1545" in reason or "FLAT" in reason else "STOP" if reason == "STOP" else reason


@pytest.mark.parametrize("slip", [1, 3])
def test_engine_matches_independent_reference_on_random_sessions(slip):
    checked = trades = 0
    kinds = set()
    for seed in range(200):
        f = scenario(seed)
        data = engine.MinuteData(f)
        info = {"evaluation_sessions": [DAY2], "warmup_sessions": [DAY1], "roll_sessions": []}
        e = resting.RestingLimitV2Engine(data, rule_config_v2("ALL"), info, product="MNQ", slip=slip, strategy_cls=LevelTouchRules, retain_events=True)
        e.run()
        idx = {iso: i for i, iso in enumerate(data.iso_end)}
        sig = {idx[x["signal_time"]]: (x["direction"], x["limit"], x["stop"]) for x in e.events if x.get("kind") == "SIGNAL" or ("signal_time" in x and "limit" in x and x.get("setup"))}
        ref, _ = reference(f, sig, slip)
        got = [{"entry": t["entry"], "kind": t["fill_kind"], "exit": round(t["exit"], 4), "cat": category(t["exit_reason"]),
                "q": t["quantity"], "net": round(t["net_pnl"], 6)} for t in e.trades]
        assert got == ref, f"seed {seed}: engine {got} reference {ref}"
        checked += 1
        trades += len(got)
        kinds |= {(g["kind"], g["cat"]) for g in got}
    assert trades >= 150                                   # the generator exercises the rule, not just empty sessions
    assert {k for k, _ in kinds} >= {"AT_OPEN", "THROUGH"} and {c for _, c in kinds} >= {"TARGET", "STOP", "FLAT"}
