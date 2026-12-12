"""M3 pilot: does price stretched from session VWAP revert enough to pay for itself, and only where the survey said?

H1 of market_behaviour_survey_v1/OPPORTUNITY_REPORT.md, frozen as TF-M3-VWAP-STRETCH-v1 before any pilot bar is read.
At each half-hour close from 10:30 to 15:00 ET, z = (close - session VWAP) / daily ATR14. When |z| >= 0.5 the rule
trades toward VWAP with a stop 0.25 ATR beyond the signal close and a fixed 2R (0.5 ATR) target, under
replay_resting_limit_v2 and the frozen Arca account rules. Nothing in the engine is edited: the rule is a strategy
class handed to the engine, as the engine allows.

Six markets, one rule, no parameter choices:
- predicted to work: NVDA, JPM, SMH;
- index checks: QQQ and S&P micro futures;
- a contrast predicted to fail: IWM.

Two windows the survey never read:
- H, the held-back half of development, 2025-09-02 to 2026-01-02;
- E, the 2024-12-03 to 2025-03-14 evaluation sessions of the earlier window.
Other strategies have used E, so both windows are development data, not validation.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_m3_vwap_stretch_pilot.py --freeze
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_m3_vwap_stretch_pilot.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_m3_vwap_stretch_pilot.py
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_m3_vwap_stretch_pilot.py --verify
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_m3_vwap_stretch_pilot.py --record
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_b3_long_earlier_window as b3e  # noqa: E402  (the ES earlier snapshot and its calendar)
import run_c1_earlier_window as earlier  # noqa: E402
import run_cross_market_families as families  # noqa: E402
import run_cross_market_pilot as pilot  # noqa: E402
from src.backtest import replay_engine as base  # noqa: E402
from src.backtest import replay_resting_limit as resting  # noqa: E402
from src.backtest import research_execution as execution  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/m3_vwap_stretch_pilot_v1"
SURVEY = ROOT / "reports/futures/claude_research/market_behaviour_survey_v1"
MICRO = ROOT / "reports/futures/trade_first/micro_extension_v1/DATA_BINDINGS.json"
B3_RESULTS = ROOT / "reports/futures/claude_research/b3_long_earlier_window_v1/results.json"
STRATEGY = "TF-M3-VWAP-STRETCH-v1"
CONFIG = {"id": "VWAP_STRETCH", "family": "VWAP_STRETCH", "tf": 1, "exit": "2R", "reward_risk": 2}
RULE = {"marks_et": "bar closes 10:30, 11:00, ... 15:00", "z_entry": .5, "stop_atr": .25, "target_r": 2, "atr_sessions": 14,
        "vwap": "cumulative (high+low+close)/3 x volume from 09:30 through the signal bar", "limit": "signal close plus one tick toward the trade, resting one minute"}
MARK_STARTS = tuple(range(629, 900, 30))  # 1-minute bars starting 10:29 ... 14:59, closing 10:30 ... 15:00
Z_ENTRY, STOP_ATR, ATR_N = .5, .25, 14
HELD_START, HELD_END = "2025-09-02", "2026-01-02"
WARMUP = 20
MARKETS = {"NVDA": "primary", "JPM": "primary", "SMH": "primary", "QQQ": "index", "MES": "index", "IWM": "contrast"}
PRIMARY = [m for m, role in MARKETS.items() if role == "primary"]
MES_META = {"tick": .25, "point": 5., "fee": 1.22, "max_qty": 10}
SEED = 2026110501
RANDOM_REPS = 500
MIN_PRIMARY_TRADES = 60
DECISION = (f"Primary: NVDA, JPM and SMH pooled over both windows. INSUFFICIENT_EVIDENCE under {MIN_PRIMARY_TRADES} pooled trades at 1 tick. "
            "FURTHER_TESTING_JUSTIFIED only if all hold: pooled net > 0 at 1 tick and at 3 ticks; pooled total R > 0; pooled net > 0 without the "
            "best 5% of trades; pooled net > 0 in each window separately; and pooled net beats matched random half-hour entries, one-sided "
            f"p <= 0.05 over {RANDOM_REPS} replications. Otherwise NO_SUPPORTED_EDGE. QQQ, MES and IWM are reported, never decisive; H1 "
            "predicts IWM's total R is below the primary markets' mean R per trade times its trade count.")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class VwapStretch:
    """H1, one completed minute at a time. Sees nothing after the bar it is handed."""

    def __init__(self, config, evaluation_sessions, tick=.25, plan=None, force_direction=None):
        self.config, self.evaluation, self.tick = config, set(evaluation_sessions), tick
        self.plan, self.force_direction = plan, force_direction
        self.ranges = deque(maxlen=ATR_N)
        self.day = self.contract = None
        self.prev_close = self.prev_contract = None
        self.high = self.low = self.close = None
        self.pv = self.v = 0.
        self.recent = deque(maxlen=5)
        self.emitted: list[dict] = []

    def _roll_day(self, m):
        if self.day is not None:
            same = self.prev_contract == self.contract and self.prev_close is not None
            tr = max(self.high - self.low, abs(self.high - self.prev_close), abs(self.low - self.prev_close)) if same else self.high - self.low
            self.ranges.append(tr)
            self.prev_close, self.prev_contract = self.close, self.contract
        self.day, self.contract = m.session, m.contract
        self.high, self.low, self.pv, self.v = m.high, m.low, 0., 0.
        self.recent.clear()

    def on_minute(self, m, emit):
        if m.session != self.day:
            self._roll_day(m)
        self.high, self.low, self.close = max(self.high, m.high), min(self.low, m.low), m.close
        self.pv += (m.high + m.low + m.close) / 3 * m.volume
        self.v += m.volume
        self.recent.append(m.volume)
        if m.et_minute not in MARK_STARTS or m.session not in self.evaluation or len(self.ranges) < ATR_N or self.v <= 0:
            return None
        atr = float(np.mean(self.ranges))
        vwap = self.pv / self.v
        z = (m.close - vwap) / atr
        if self.plan is not None:
            d = self.plan.get((m.session, m.et_minute))
            if d is None:
                return None
        elif abs(z) >= Z_ENTRY:
            d = self.force_direction or (-1 if z > 0 else 1)
        else:
            return None
        emit("RULE_EVAL", family="VWAP_STRETCH", bar_end=m.iso_end_et, z=round(z, 4), vwap=vwap, atr=atr, direction=d, result="SIGNAL")
        signal = {"config": self.config["id"], "session": m.session, "contract": m.contract, "signal_time": m.iso_end_et, "direction": d,
                  "signal_close": float(m.close), "stop": execution.tickround(m.close - d * STOP_ATR * atr, self.tick, -d),
                  "limit": float(m.close) + d * self.tick, "prior5_volume": float(sum(self.recent)), "htf_aligned": True, "signal_eligible": True,
                  "reason": "ELIGIBLE", "setup": "VWAP_STRETCH", "volatility_regime": "UNCLASSIFIED", "atr": atr, "z": z, "vwap": vwap, "mark": m.et_minute}
        self.emitted.append(signal)
        return signal


def strategy(plan=None, force_direction=None):
    def make(config, evaluation_sessions, tick=.25):
        return VwapStretch(config, evaluation_sessions, tick, plan=plan, force_direction=force_direction)
    return make


def load(market: str, window: str):
    """Bars for one market and window, every source hash-checked, cut to warm-up plus evaluation sessions."""
    if market == "MES" and window == "H":
        info = json.loads(MICRO.read_text())["MES"]
        if sha(ROOT / info["snapshot"]) != info["sha256"]:
            raise SystemExit("MES snapshot hash mismatch")
        frame, rolls, product = pd.read_pickle(ROOT / info["snapshot"]), info["roll_sessions"], "MES"
        source = {"snapshot": info["snapshot"], "sha256": info["sha256"]}
    elif market == "MES":
        path = b3e.OUT / "inputs/ES_earlier.pkl.gz"
        expected = json.loads(B3_RESULTS.read_text())["snapshot_sha256"]
        if sha(path) != expected:
            raise SystemExit("ES earlier snapshot hash mismatch")
        frame, rolls, product = pd.read_pickle(path), b3e.binding()["roll_sessions"], "MES_ES_PROXY"
        source = {"snapshot": str(path.relative_to(ROOT)), "sha256": expected, "proxy": "ES bars with MES economics"}
    elif window == "H":
        frame, _, _ = families.load_market(market)
        expected = families.saved_page_hashes(market)
        pages = sorted((pilot.DATA / "raw" / market).glob("page_*.json.gz"))
        if not expected or {p.name: sha(p) for p in pages if p.name in expected} != expected:
            raise SystemExit(f"{market} raw pages do not match their admission hashes")
        rolls, product, source = [], market, {"raw_pages": len(expected), "page_hashes_checked": True}
    else:
        frame, _, saved = earlier.load_market(market)  # checks its own page hashes
        rolls, product, source = [], market, {"raw_pages": len(saved["raw_page_sha256"]), "page_hashes_checked": True}
    days = sorted(frame.session_end_date.unique())
    if window == "H":
        evaluation = [d for d in days if HELD_START <= d <= HELD_END]
        warm = [d for d in days if d < HELD_START][-WARMUP:]
    else:
        evaluation, warm = days[WARMUP:], days[:WARMUP]
    keep = set(warm) | set(evaluation)
    frame = frame[frame.session_end_date.isin(keep)].reset_index(drop=True)
    assert len(warm) == WARMUP and evaluation and frame.session_end_date.max() <= HELD_END
    info = {"evaluation_sessions": evaluation, "warmup_sessions": warm, "roll_sessions": [r for r in rolls if r in keep]}
    return frame, info, product, source


def engine_for(product: str):
    if product.startswith("MES"):
        execution.PRODUCTS[product] = MES_META
        return resting.RestingLimitV2Engine
    execution.PRODUCTS[product] = pilot.EQUITY_PRODUCT
    return pilot.equity(resting.RestingLimitV2Engine)


def replay(frame, info, product, slip, strategy_cls):
    data = base.MinuteData(frame)
    engine = engine_for(product)(data, CONFIG, info, product=product, slip=slip, strategy_cls=strategy_cls)
    engine.run()
    return engine.trades, engine.decisions, engine.strategy.emitted


def ledger_hash(trades) -> str:
    keys = ("session", "direction", "entry_time", "exit_time", "entry", "exit", "quantity", "net_pnl")
    return hashlib.sha256(json.dumps([[t[k] for k in keys] for t in trades], default=str).encode()).hexdigest()


def random_plan(signals: list[dict], rng) -> dict:
    """Same sessions, same count and directions as the rule's signals, at random half-hour marks."""
    plan, by_day = {}, {}
    for s in signals:
        by_day.setdefault(s["session"], []).append(s["direction"])
    for day, dirs in sorted(by_day.items()):
        marks = rng.choice(MARK_STARTS, size=len(dirs), replace=False)
        for mark, d in zip(marks, dirs):
            plan[(day, int(mark))] = d
    return plan


def summary(trades: list[dict]) -> dict:
    net = np.array([t["net_pnl"] for t in trades], dtype=float)
    r = np.array([t["net_r"] for t in trades], dtype=float)
    if not len(net):
        return {"trades": 0, "net": 0., "total_r": 0., "status": "UNTESTED_ZERO_FILLS"}
    curve = np.r_[0, net.cumsum()]
    order = np.sort(net)[::-1]
    top = max(1, int(math.ceil(.05 * len(net))))
    gains, losses = net[net > 0].sum(), -net[net < 0].sum()
    return {"trades": int(len(net)), "sessions": len({t["session"] for t in trades}), "net": float(net.sum()), "mean": float(net.mean()),
            "total_r": float(r.sum()), "expectancy_r": float(r.mean()), "win_rate": float((net > 0).mean()), "profit_factor": float(gains / losses) if losses else None,
            "max_drawdown": float(np.max(np.maximum.accumulate(curve) - curve)), "net_without_top_5pct": float(order[top:].sum()), "top_5pct_trades": top,
            "long_trades": int(sum(t["direction"] == 1 for t in trades)), "status": "FILLED"}


def spec() -> dict:
    survey = json.loads((SURVEY / "SPEC.json").read_text())
    return {"study": "m3_vwap_stretch_pilot_v1", "strategy": STRATEGY, "hypothesis_source": "market_behaviour_survey_v1/OPPORTUNITY_REPORT.md, H1",
            "survey_spec_sha256": sha(SURVEY / "SPEC.json"), "robustness_spec_sha256": sha(SURVEY / "robustness/SPEC.json"), "survey_discovery_end": survey["discovery_sessions"],
            "rule": RULE, "config": CONFIG, "execution": "replay_resting_limit_v2 (src/backtest/replay_resting_limit.py RestingLimitV2Engine), unedited; strategy class supplied from this script",
            "account": "Frozen Arca rules in the replay engine: risk cap min($250, 0.5% of equity), 2 trades a day, -$500 daily lock, $2,000 trailing floor, flat at 15:45",
            "costs": {"stocks": pilot.EQUITY_PRODUCT | {"notional_cap_usd": pilot.NOTIONAL_CAP_USD}, "mes": MES_META, "slippage_ticks": [1, 3]},
            "markets": MARKETS, "windows": {"H": f"{HELD_START} to {HELD_END}, after {WARMUP} warm-up sessions; unread by the survey",
                                            "E": f"evaluation sessions 2024-12-03 to 2025-03-14 after {WARMUP} warm-up; S&P is ES bars with MES economics; used before by C1, B3, EMA studies, never by this rule"},
            "baselines": {"random": f"same sessions, count and directions as the rule's signals, at random half-hour marks, same stop and target rule; {RANDOM_REPS} replications at 1 tick, seed {SEED}",
                          "direction": "same trigger times, always long, same stop and target rule (does drift explain it?)",
                          "families": "A2, B3, C1 development results for the same markets from market_intelligence_v1, descriptive, different window"},
            "decision_rule": DECISION,
            "no_trade": "warm-up sessions, sessions before 14 ATR sessions exist, roll sessions, sessions with data gaps, outside 10:30 to 15:00 marks; no news or trend filter",
            "falsified_by": "non-positive pooled primary net, or not beating random marks, or profit only from the top 5% of trades",
            "bounds": "Run once. Six configurations, two windows, no parameter changes, no reruns. All 8 registrations counted."}


def freeze() -> None:
    OUT.mkdir(parents=True, exist_ok=False)
    with (OUT / "SPEC.json").open("x") as handle:
        json.dump(spec(), handle, indent=2)
    print("SPEC sha256", sha(OUT / "SPEC.json"))


def frozen_digest() -> str:
    if json.loads((OUT / "SPEC.json").read_text()) != json.loads(json.dumps(spec())):
        raise SystemExit("Code no longer matches the frozen SPEC.json: stop")
    return sha(OUT / "SPEC.json")


def ids() -> dict:
    return {**{m: f"{STRATEGY}-{m}" for m in MARKETS}, "random": f"{STRATEGY}-RANDOM-MARKS-BASELINE", "direction": f"{STRATEGY}-LONG-DIRECTION-BASELINE"}


def plan() -> None:
    digest = frozen_digest()
    stamp = datetime.now(timezone.utc).isoformat()
    for key, strategy_id in ids().items():
        added = registry.register_experiment(
            hypothesis=(f"VWAP-stretch reversion on {key}, role {MARKETS[key]}" if key in MARKETS else f"{key} baseline for {STRATEGY}"),
            strategy_id=strategy_id, spec_sha256=digest, parameters={"plan_sha256": digest, "config": CONFIG, "rule": RULE, "role": MARKETS.get(key, "baseline")},
            instrument=key if key in MARKETS else ",".join(MARKETS), timeframe="1m execution / 30m decisions", partition="development: held-back half H and earlier window E",
            status="REGISTERED_BEFORE_PILOT_BARS", timestamp=stamp, source=str((OUT / "SPEC.json").relative_to(ROOT)))
        print(strategy_id, "registered" if added else "already registered")


def registered(digest: str) -> bool:
    rows = registry.read_registry()
    return all(any(r.get("event_type") == "experiment_registration" and r.get("strategy_id") == sid and r.get("spec_sha256") == digest for r in rows) for sid in ids().values())


def decide(results: dict) -> dict:
    p = results["pooled_primary"]
    checks = {"sample": p["slip1"]["trades"] >= MIN_PRIMARY_TRADES, "net_1tick": p["slip1"]["net"] > 0, "net_3tick": p["slip3"]["net"] > 0,
              "total_r": p["slip1"]["total_r"] > 0, "without_top_5pct": p["slip1"]["net_without_top_5pct"] > 0,
              "each_window": all(v > 0 for v in p["by_window_net_slip1"].values()), "beats_random": results["random"]["p_one_sided"] <= .05}
    if not checks["sample"]:
        verdict = "INSUFFICIENT_EVIDENCE"
    else:
        verdict = "FURTHER_TESTING_JUSTIFIED" if all(checks.values()) else "NO_SUPPORTED_EDGE"
    return {"verdict": verdict, "checks": checks}


def run() -> None:
    digest = frozen_digest()
    if not registered(digest):
        raise SystemExit("Not registered: run --plan first. No pilot bar was opened.")
    if (OUT / "results.json").exists():
        raise SystemExit("Already ran. It is not rerun.")
    started = time.monotonic()
    ledgers, signals, sources, results = {}, {}, {}, {"spec_sha256": digest, "cells": {}}
    loaded = {}
    for market in MARKETS:
        for window in ("H", "E"):
            frame, info, product, sources[f"{market}_{window}"] = load(market, window)
            loaded[(market, window)] = (frame, info, product)
            cell = {"evaluation_sessions": len(info["evaluation_sessions"]), "first": info["evaluation_sessions"][0], "last": info["evaluation_sessions"][-1]}
            for slip in (1, 3):
                trades, decisions, emitted = replay(frame, info, product, slip, strategy())
                ledgers[f"{market}_{window}_slip{slip}"] = trades
                cell[f"slip{slip}"] = {**summary(trades), "ledger_sha256": ledger_hash(trades),
                                       "decisions": pd.Series([d["disposition"] for d in decisions]).value_counts().to_dict() if decisions else {}}
                if slip == 1:
                    signals[f"{market}_{window}"] = emitted
            trades, *_ = replay(frame, info, product, 1, strategy(force_direction=1))
            ledgers[f"{market}_{window}_long_direction"] = trades
            cell["long_direction_slip1"] = {**summary(trades), "ledger_sha256": ledger_hash(trades)}
            results["cells"][f"{market}_{window}"] = cell
            print(market, window, cell["slip1"]["trades"], round(cell["slip1"]["net"], 2), round(time.monotonic() - started), "s", flush=True)
    pooled = lambda keys, slip: summary([t for k in keys for t in ledgers[f"{k}_slip{slip}"]])  # noqa: E731
    cells = [f"{m}_{w}" for m in PRIMARY for w in ("H", "E")]
    results["pooled_primary"] = {"slip1": pooled(cells, 1), "slip3": pooled(cells, 3), "long_direction_slip1": summary([t for k in cells for t in ledgers[f"{k}_long_direction"]]),
                                 "by_window_net_slip1": {w: float(sum(t["net_pnl"] for m in PRIMARY for t in ledgers[f"{m}_{w}_slip1"])) for w in ("H", "E")}}
    results["by_market"] = {m: {"slip1": pooled([f"{m}_H", f"{m}_E"], 1), "slip3": pooled([f"{m}_H", f"{m}_E"], 3)} for m in MARKETS}
    rows = []
    for rep in range(RANDOM_REPS):
        total, per = 0., {}
        for market in MARKETS:
            for window in ("H", "E"):
                frame, info, product = loaded[(market, window)]
                rng = np.random.default_rng([SEED, rep, list(MARKETS).index(market), 0 if window == "H" else 1])
                trades, *_ = replay(frame, info, product, 1, strategy(plan=random_plan(signals[f"{market}_{window}"], rng)))
                per[f"{market}_{window}"] = float(sum(t["net_pnl"] for t in trades))
                per[f"{market}_{window}_trades"] = len(trades)
                if rep < 2:
                    ledgers[f"random_{rep}_{market}_{window}"] = trades
        rows.append({"replication": rep, "primary_net": sum(per[c] for c in cells), "primary_trades": sum(per[f"{c}_trades"] for c in cells), **per})
        if rep % 50 == 49:
            print("random", rep + 1, round(time.monotonic() - started), "s", flush=True)
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "random_replications.csv", index=False)
    actual = results["pooled_primary"]["slip1"]["net"]
    results["random"] = {"replications": RANDOM_REPS, "actual_primary_net": actual, "p_one_sided": (1 + int((table.primary_net >= actual - 1e-9).sum())) / (1 + RANDOM_REPS),
                         "random_primary_net_mean": float(table.primary_net.mean()), "random_primary_net_p05": float(table.primary_net.quantile(.05)),
                         "random_primary_net_p95": float(table.primary_net.quantile(.95)), "random_primary_trades_median": float(table.primary_trades.median()),
                         "per_market_p": {m: (1 + int((table[f"{m}_H"] + table[f"{m}_E"] >= results["by_market"][m]["slip1"]["net"] - 1e-9).sum())) / (1 + RANDOM_REPS) for m in MARKETS}}
    results["decision"] = decide(results)
    contrast = results["by_market"]["IWM"]["slip1"]
    results["market_specificity"] = {"iwm_total_r": contrast["total_r"], "primary_expectancy_r_times_iwm_trades": results["pooled_primary"]["slip1"]["expectancy_r"] * contrast["trades"],
                                     "prediction_held": contrast["total_r"] < results["pooled_primary"]["slip1"]["expectancy_r"] * contrast["trades"]}
    results["sources"] = sources
    results["elapsed_seconds"] = round(time.monotonic() - started, 1)
    with (OUT / "ledgers.json").open("x") as handle:
        json.dump({"ledgers": ledgers, "signals": signals}, handle, default=str)
    with (OUT / "results.json").open("x") as handle:
        json.dump(results, handle, indent=2, default=str)
    print(json.dumps(results["decision"], indent=2))


def verify() -> None:
    results = json.loads((OUT / "results.json").read_text())
    saved = json.loads((OUT / "ledgers.json").read_text())["ledgers"]
    problems = [] if frozen_digest() == results["spec_sha256"] else ["spec changed"]
    table = pd.read_csv(OUT / "random_replications.csv")
    for market in MARKETS:
        for window in ("H", "E"):
            frame, info, product, _ = load(market, window)
            for slip in (1, 3):
                trades, _, emitted = replay(frame, info, product, slip, strategy())
                if ledger_hash(trades) != results["cells"][f"{market}_{window}"][f"slip{slip}"]["ledger_sha256"]:
                    problems.append(f"{market} {window} slip{slip} differs")
                if slip == 1:
                    signals = emitted
                    for s in emitted:  # causal check: the trigger recomputes from bars up to the signal minute only
                        day = frame[(frame.session_end_date == s["session"]) & (frame.bar_start_et.dt.hour * 60 + frame.bar_start_et.dt.minute <= s["mark"])]
                        vwap = float(((day.high + day.low + day.close) / 3 * day.volume).sum() / day.volume.sum())
                        if abs(vwap - s["vwap"]) > 1e-6 * max(1, abs(vwap)):
                            problems.append(f"{market} {window} {s['signal_time']} VWAP not causal")
                            break
            for rep in range(2):
                rng = np.random.default_rng([SEED, rep, list(MARKETS).index(market), 0 if window == "H" else 1])
                trades, *_ = replay(frame, info, product, 1, strategy(plan=random_plan(signals, rng)))
                if abs(sum(t["net_pnl"] for t in trades) - table.loc[rep, f"{market}_{window}"]) > 1e-6:
                    problems.append(f"random {rep} {market} {window} differs")
            del frame
    for key, trades in saved.items():
        for t in trades:
            if abs(t["net_pnl"] - (t["gross_pnl"] - t["fees"])) > 1e-6:
                problems.append(f"{key} arithmetic")
                break
    if decide(results) != results["decision"]:
        problems.append("decision does not recompute")
    receipt = {"verification": "PASSED" if not problems else "FAILED", "problems": problems, "checked_at": datetime.now(timezone.utc).isoformat(),
               "files": {n: sha(OUT / n) for n in ("SPEC.json", "results.json", "ledgers.json", "random_replications.csv")}}
    (OUT / "verification.json").write_text(json.dumps(receipt, indent=2))
    print(receipt["verification"], problems[:10])


def record() -> None:
    results = json.loads((OUT / "results.json").read_text())
    if json.loads((OUT / "verification.json").read_text())["verification"] != "PASSED":
        raise SystemExit("Not verified: nothing recorded")
    now, source = datetime.now(timezone.utc).isoformat(), str((OUT / "results.json").relative_to(ROOT))
    verdict = results["decision"]["verdict"]
    outcomes = {**{m: ({**results["by_market"][m], "role": MARKETS[m], "pilot_verdict": verdict}, f"PILOT_{verdict}" if MARKETS[m] == "primary" else "DESCRIPTIVE_ONLY") for m in MARKETS},
                "random": (results["random"], "BENCHMARK"), "direction": ({"long_direction_slip1": results["pooled_primary"]["long_direction_slip1"]}, "BENCHMARK")}
    for key, strategy_id in ids().items():
        outcome, status = outcomes[key]
        added = registry.record_experiment_outcome(strategy_id=strategy_id, plan_sha256=results["spec_sha256"], outcome=outcome, status=status, source=source, recorded_at=now)
        print(strategy_id, "recorded" if added else "already recorded")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    for flag in ("--freeze", "--plan", "--verify", "--record"):
        group.add_argument(flag, action="store_true")
    args = parser.parse_args()
    freeze() if args.freeze else plan() if args.plan else verify() if args.verify else record() if args.record else run()
