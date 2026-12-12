"""C1's frozen decision and execution rules: the paper system against the frozen engine itself, on synthetic markets.

The oracle is `reports/futures/trade_first/v1/engine.py`, loaded read-only exactly as `micro_extension_v1/run_micro.py`
loads it (hash-checked; the file is evidence, gitignored, so the test skips where it is absent). Random markets with
gaps and random C1-shaped signals exercise every rule: IOC refusals, gap stops, targets, the 15:55 flat, one position at
a time, the two-trade cap, the daily lock, roll exclusion, sizing against the account floor, and the liquidity cap.
Both sides see the same minutes and signals; trades and decisions must agree exactly.
"""
import hashlib
import importlib.util
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.backtest.replay_engine import MinuteData
from src.paper_execution import topstep_rules as tr
from src.paper_execution.c1_policy import FROZEN_ENGINE, FROZEN_ENGINE_SHA256, C1DecisionPolicy, C1Rules
from src.paper_execution.report import build
from src.paper_execution.runner import PaperRun

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / FROZEN_ENGINE
pytestmark = pytest.mark.skipif(not ENGINE.exists(), reason="frozen engine (gitignored evidence) not present")
TICK = 0.25
GAP = {"ACCOUNT_GAP_LIQUIDATION", "DAILY_GAP_LIQUIDATION", "GAP_STOP"}


def frozen():
    assert hashlib.sha256(ENGINE.read_bytes()).hexdigest() == FROZEN_ENGINE_SHA256
    spec = importlib.util.spec_from_file_location("frozen_trade_first_engine", ENGINE)
    engine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    engine.PRODUCTS.update({"MNQ": {"tick": .25, "point": 2., "fee": 1.22, "max_qty": 10}})   # as run_micro.py
    return engine


def market(seed: int, n_days: int):
    rng = np.random.default_rng(seed)
    days, d = [], date(2025, 6, 2)
    while len(days) < n_days:
        if d.weekday() < 5:
            days.append(d.isoformat())
        d += timedelta(days=1)
    rows, price = [], 20000.0
    for day in days:
        et = pd.date_range(f"{day} 09:30", periods=390, freq="min", tz="America/New_York")
        price += int(rng.integers(-40, 41)) * TICK                    # overnight gap
        for t in et:
            u = rng.random()                                           # rare minute gaps, some large
            o = price + (int(rng.choice([-16, 16])) * TICK if u < .006 else int(rng.choice([-160, 160])) * TICK
                         if u < .008 else 0)
            c = o + int(rng.integers(-6, 7)) * TICK
            h, lo = max(o, c) + int(rng.integers(0, 4)) * TICK, min(o, c) - int(rng.integers(0, 4)) * TICK
            rows.append({"bar_start_et": t, "bar_start_utc": t.tz_convert("UTC"), "open": o, "high": h, "low": lo,
                         "close": c, "volume": float(rng.integers(5, 400)), "session_end_date": day,
                         "selected_contract": "MNQU5", "instrument": "MNQ"})
            price = c
    frame = pd.DataFrame(rows)
    signals = []
    for day in days:
        g = frame[frame.session_end_date == day].reset_index(drop=True)
        ends = sorted(rng.choice(np.arange(590, 691, 5), size=int(rng.integers(0, 6)), replace=False))
        for end in ends:
            last = g.iloc[end - 1 - 570]                               # the minute that closes the bar
            close = float(last.close)
            d = int(rng.choice([-1, 1]))
            stop = close - d * int(rng.integers(2, 60)) * TICK
            limit = close + d * int(rng.integers(0, 9)) * TICK
            vol = float(g.iloc[end - 575:end - 570].volume.sum())
            signals.append({"config": "C1", "session": day, "contract": "MNQU5", "direction": d,
                            "signal_time": (last.bar_start_et + pd.Timedelta(minutes=1)).isoformat(),
                            "signal_close": close, "atr": 5.0, "stop": stop, "limit": limit,
                            "prior5_volume": vol * float(rng.choice([0.05, 0.2, 1.0, 5.0])), "signal_eligible": True,
                            "reason": "ELIGIBLE", "setup": "synthetic", "volatility_regime": "NORMAL"})
    return days, frame, signals


class Scripted:
    """Returns the given signals at their bar end; sees minutes only in order, like any strategy."""

    def __init__(self, signals):
        self.at = {int(pd.Timestamp(s["signal_time"]).timestamp()): s for s in signals}

    def on_minute(self, m, emit):
        return self.at.get(m.start_utc + 60)


def paper(tmp_path, frame, signals, days, roll, slip):
    policy = C1DecisionPolicy(tick=TICK, point_value=2.0, fee=1.22, roll_sessions=roll, rules=C1Rules())
    run = PaperRun(run_id=f"oracle-{slip}", mode="SYNTHETIC", strategy=Scripted(signals), strategy_config={"id": "C1"},
                   symbol="MNQ", journal_path=tmp_path / f"oracle{slip}.jsonl", calendar=tr.Calendar("synthetic"),
                   kill_path=tmp_path / "KILL", feed={"kind": "synthetic"}, rewards=[2], slip_ticks=slip,
                   entry_eligible_bars=1, flat_et_minute=955, evaluation_sessions=days, policy=policy, entry_kind="IOC")
    run.run(MinuteData(frame))
    rows = [r["event"] for r in run.journal.rows()]
    report = build(run.journal.path)
    trades = {t["client_id"]: t for t in next(iter(report["arms"].values()))["trades"]}
    cancelled = {e["order_id"]: e["reason"] for e in rows if e["type"] == "ORDER_CANCELLED"}
    out = {}
    for e in rows:
        if e["type"] == "DECISION":
            sid = e["signal_id"].split(":", 1)[1]
            if not e["accepted"]:
                out[sid] = (e["reasons"][0], e.get("policy"), None)
            elif e["client_id"] in trades:
                out[sid] = ("FILLED", e.get("policy"), trades[e["client_id"]])
            else:
                out[sid] = (cancelled[e["client_id"]], e.get("policy"), None)
    return out


@pytest.mark.parametrize("seed,slip", [(11, 1), (12, 3), (13, 1), (13, 3), (14, 1), (14, 3)])
def test_paper_system_matches_the_frozen_engine(tmp_path, seed, slip):
    engine = frozen()
    days, frame, signals = market(seed, 30)
    roll = [next(d for d in days[5:] if any(s["session"] == d for s in signals))]   # a roll day with signals
    info = {"evaluation_sessions": days, "roll_sessions": roll}
    config = next(c for c in engine.CONFIGS if c["id"] == "C1")
    trades, decisions, _, _, account = engine.run_config("MNQ", config, frame, signals, info, slip)
    mine = paper(tmp_path, frame, signals, days, roll, slip)
    assert len(mine) == len(decisions) == len(signals)
    kinds = set()
    by_time = {t["signal_time"]: t for t in trades}
    for d in decisions:
        reason, policy, trade = mine[d["signal_time"]]
        kinds.add(d["disposition"])
        if (d["disposition"], reason) == ("ACCOUNT_CLOSED", "POSITION_OPEN"):
            # The frozen engine settles a whole trade before the next signal, so a signal during the trade that later
            # breaches the floor is labelled ACCOUNT_CLOSED: a label from the future. Causally the position is still
            # open. Neither trades it; only before the breach is this allowed.
            assert pd.Timestamp(d["signal_time"]) < pd.Timestamp(account.breach)
            continue
        assert reason == d["disposition"], (d["signal_time"], reason, d["disposition"])
        if "planned_quantity" in d:                                    # sizing was reached: identical floats
            assert policy["planned_quantity"] == d["planned_quantity"] and policy["risk_cap"] == d["risk_cap"]
        if reason == "FILLED":
            f = by_time[d["signal_time"]]
            side = f["direction"]
            assert trade["side"] == side and trade["quantity"] == f["quantity"]
            assert trade["entry_fill"] * TICK == f["entry"] and trade["stop"] * TICK == f["initial_stop"]
            assert trade["target"] * TICK == f["target"] and trade["exit_fill"] * TICK == f["exit"]
            assert pd.Timestamp(trade["exit_at_ms"], unit="ms", tz="UTC") == pd.Timestamp(f["exit_time"])
            assert trade["net_cents"] == round(f["net_pnl"] * 100)
            reason_map = {"STOP": "stop", "TARGET_2R": "target", "FORCED_FLAT_1555": "flat"}
            if f["exit_reason"] in GAP:                                # same price; the frozen label names the floor
                assert trade["exit_kind"] in ("stop", "flat")
            else:
                assert trade["exit_kind"] == reason_map[f["exit_reason"]], f["exit_reason"]
    # The scenarios must actually exercise the rules, not pass vacuously.
    assert {"FILLED", "POSITION_OPEN", "ROLL_SESSION_EXCLUDED"} <= kinds
    assert kinds & {"DAILY_TRADE_CAP", "RISK_OR_LIQUIDITY_CAP", "IOC_PRICE_LIMIT_NOT_FILLED"}


def test_rules_are_exercised_across_the_seeds(tmp_path):
    engine = frozen()
    seen = set()
    config = next(c for c in engine.CONFIGS if c["id"] == "C1")
    for seed in (11, 12, 13, 14):
        days, frame, signals = market(seed, 30)
        roll = [next(d for d in days[5:] if any(s["session"] == d for s in signals))]
        _, decisions, *_ = engine.run_config("MNQ", config, frame, signals,
                                              {"evaluation_sessions": days, "roll_sessions": roll}, 1)
        seen |= {d["disposition"] for d in decisions}
    assert {"FILLED", "POSITION_OPEN", "DAILY_TRADE_CAP", "RISK_OR_LIQUIDITY_CAP", "ROLL_SESSION_EXCLUDED",
            "IOC_PRICE_LIMIT_NOT_FILLED", "ACCOUNT_CLOSED"} <= seen, seen


def test_daily_loss_lock_after_a_gap_matches_the_frozen_engine(tmp_path):
    """A gap far through the stop loses more than $500 in one trade; the next signal that day must meet the lock."""
    engine = frozen()
    day = "2025-06-03"
    rows = []
    for t in pd.date_range(f"{day} 09:30", periods=390, freq="min", tz="America/New_York"):
        price = 20000.0 if t.hour * 60 + t.minute < 605 else 19960.0          # a 40-point gap at the 10:05 open
        rows.append({"bar_start_et": t, "bar_start_utc": t.tz_convert("UTC"), "open": price, "high": price + .25,
                     "low": price - .25, "close": price, "volume": 100.0, "session_end_date": day,
                     "selected_contract": "MNQU5", "instrument": "MNQ"})
    frame = pd.DataFrame(rows)

    def signal(clock, close):
        return {"config": "C1", "session": day, "contract": "MNQU5", "direction": 1, "signal_time": f"{day}T{clock}:00-04:00",
                "signal_close": close, "atr": 5.0, "stop": close - 1.0, "limit": close + 0.5, "prior5_volume": 10_000.0,
                "signal_eligible": True, "reason": "ELIGIBLE", "setup": "synthetic", "volatility_regime": "NORMAL"}
    signals = [signal("10:00", 20000.0), signal("10:30", 19960.0)]
    config = next(c for c in engine.CONFIGS if c["id"] == "C1")
    trades, decisions, *_ = engine.run_config("MNQ", config, frame, signals, {"evaluation_sessions": [day]}, 1)
    assert [d["disposition"] for d in decisions] == ["FILLED", "DAILY_RISK_LOCK"]
    assert trades[0]["exit_reason"] == "DAILY_GAP_LIQUIDATION" and trades[0]["net_pnl"] < -500
    mine = paper(tmp_path, frame, signals, [day], [], 1)
    assert [mine[s["signal_time"]][0] for s in signals] == ["FILLED", "DAILY_RISK_LOCK"]
    t = mine[signals[0]["signal_time"]][2]
    assert t["exit_fill"] * TICK == trades[0]["exit"] and t["net_cents"] == round(trades[0]["net_pnl"] * 100)
    assert t["exit_kind"] == "stop" and t["exit_tag"] == "GAP_STOP"                # same price; frozen names the floor
