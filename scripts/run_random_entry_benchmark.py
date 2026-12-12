#!/usr/bin/env python3
"""Does MNQ-C1's entry signal beat matched random entries under the same rules?

Every actual C1 signal gets one random counterpart in the same session: a random 5-minute
bar close inside C1's own confirmation window, the same stop distance in points, the
same IOC limit rule (0.25 ATR), and the same 5-minute volume measure. Random ledgers then
go through the frozen engine's run_config unchanged: roll exclusion, two trades a day,
one position at a time, risk sizing, account and daily floors, fees, 15:55 flat.

Two nulls, fixed before any random ledger is run:
  N1  random direction and random time   (does the signal beat chance at all?)
  N2  C1's direction, random time        (does C1's timing add anything to its direction?)

Same sessions and the same number of signals per session, so day-to-day clustering is
preserved by construction: the comparison is between whole ledgers, not single trades.
Development data that C1 was selected on, so a pass is necessary, not sufficient.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_random_entry_benchmark.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_random_entry_benchmark.py
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_random_entry_benchmark.py --verify
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_c1_cross_market as c1  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/random_entry_benchmark_v1"
NULLS = {
    "N1": {"direction": "random", "seed": 2026110201, "label": "Random direction, random time"},
    "N2": {"direction": "actual", "seed": 2026110202, "label": "C1 direction, random time"},
}
REPLICATIONS = {1: 1000, 3: 200}
WINDOW = (585, 690)  # C1's confirmation window, bar-end clock minutes ET: 09:45 to 11:30, i>=3 makes it 09:50
PARTITION = "development_only_2025-03-17_2026-01-02; MNQ micro_extension_v1 binding; already consumed"
HYPOTHESIS = {
    "N1": "MNQ-C1's actual signals earn more net than matched entries with random direction and random time inside the same window, same sessions, same stop distance, same rules and costs.",
    "N2": "MNQ-C1's actual signals earn more net than matched entries with C1's own direction but random time inside the same window, same sessions, same stop distance, same rules and costs.",
}
DECISION = ("Primary: N1 at 1 tick. BEATS_RANDOM if the one-sided p, (1 + random nets >= actual) / (1 + replications), is at most 0.05. "
            "Otherwise NOT_DISTINGUISHABLE_FROM_RANDOM. N2 is reported with the same rule, as a diagnostic of timing. "
            "Holm across N1 and N2 is reported. 3-tick results are reported, not decisive. "
            "On development data that C1 was selected on, BEATS_RANDOM is necessary, not sufficient, and never validation.")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def spec() -> dict:
    return {"benchmark": "random_entry_benchmark_v1", "candidate": "TF-TRADEFIRST-MNQ-C1-v1", "engine": "reports/futures/trade_first/v1/engine.py, unedited, loaded as run_c1_cross_market.load_frozen",
            "data": "reports/futures/trade_first/micro_extension_v1/DATA_BINDINGS.json MNQ snapshot, hash-checked", "partition": PARTITION,
            "matching": {"unit": "each actual C1 signal row, including those later rejected by the engine",
                         "session": "same session", "count": "one random signal per actual signal",
                         "time": "uniform over 5-minute bars whose end is 09:50-11:30 ET with a finite positive ATR, independently per signal, then sorted by time within the session",
                         "stop": "random bar close minus direction times the matched signal's stop distance in points, rounded away from entry to the tick",
                         "limit": "random bar close plus direction times 0.25 x that bar's 5-minute ATR, as C1",
                         "volume": "volume of the 5 minutes before the random bar's end, as C1",
                         "everything_else": "frozen run_config: roll exclusion, 2 trades a day, single position, sizing, account and daily floors, fees $1.22, 15:55 flat"},
            "nulls": NULLS, "replications": {f"slip{k}": v for k, v in REPLICATIONS.items()},
            "statistic": "total net per ledger; also trades and mean net per trade",
            "hypotheses": HYPOTHESIS, "decision_rule": DECISION,
            "clustering": "Whole-ledger randomization on the same sessions with the same signal counts keeps each day's trades together, so no trade is treated as independent",
            "limitations": ["Development data; C1 was chosen from 40 configurations on it", "Session choice is part of C1's signal and is held fixed, so this tests within-day entry only",
                            "Fills are simulated from 1-minute bars by the frozen engine"]}


def plan() -> None:
    OUT.mkdir(parents=True, exist_ok=False)
    path = OUT / "SPEC.json"
    with path.open("x") as handle:
        json.dump(spec(), handle, indent=2)
    digest = sha(path)
    stamp = datetime.now(timezone.utc).isoformat()
    for name in NULLS:
        added = registry.register_experiment(
            hypothesis=HYPOTHESIS[name], strategy_id=f"TF-CLAUDE-MNQ-C1-RANDOM-ENTRY-{name}-v1", spec_sha256=digest,
            parameters={"plan_sha256": digest, "null": name, "config": {"family": "SWEEP", "tf": 5, "exit": "2R", "entry": "IOC", "benchmark": f"RANDOM_ENTRY_{name}"},
                        "replications": REPLICATIONS[1]},
            instrument="MNQ", timeframe="1m execution / 5m signals", partition=PARTITION,
            status="REGISTERED_BEFORE_RANDOM_LEDGERS", timestamp=stamp, source=str(path.relative_to(ROOT)))
        print(name, "registered" if added else "already registered")
    print("SPEC sha256", digest)


def load():
    engine, config = c1.load_frozen()
    info = c1.w.read(c1.MICRO / "DATA_BINDINGS.json")["MNQ"]
    if sha(ROOT / info["snapshot"]) != info["sha256"]:
        raise SystemExit("MNQ snapshot hash mismatch")
    minute = pd.read_pickle(ROOT / info["snapshot"])
    frames = engine.features(minute)
    return engine, config, info, minute, frames


def candidates(engine, minute, frames) -> dict:
    """Every bar a C1 signal could have fired on, per session, with C1's own derived fields."""
    tick = engine.PRODUCTS["MNQ"]["tick"]
    out = {}
    for day, b in frames[5].groupby("session_end_date", sort=True):
        b = b.reset_index(drop=True)
        m = minute[minute.session_end_date.eq(day)]
        rows = []
        for i, r in b.iterrows():
            clock = r.bar_end_et.hour * 60 + r.bar_end_et.minute
            if not WINDOW[0] <= clock <= WINDOW[1] or i < 3 or not np.isfinite(r.atr5) or r.atr5 <= 0:
                continue
            end = r.bar_end_et
            rows.append({"signal_time": end.isoformat(), "close": float(r.close), "atr": float(r.atr5), "contract": r.selected_contract,
                         "prior5_volume": float(m[(m.bar_start_et >= end - pd.Timedelta(minutes=5)) & (m.bar_start_et < end)].volume.sum()),
                         "volatility_regime": "HIGH" if r.vol_ratio5 > 1.25 else "LOW" if r.vol_ratio5 < .75 else "NORMAL" if pd.notna(r.vol_ratio5) else "UNKNOWN"})
        out[str(day)] = rows
    out["_tick"] = tick
    return out


def random_signals(engine, actual: list[dict], bars: dict, null: str, rng) -> list[dict]:
    tick = bars["_tick"]
    made = []
    for signal in actual:
        pool = bars.get(signal["session"]) or []
        if not pool:
            raise SystemExit(f"No candidate bars on {signal['session']}")
        bar = pool[int(rng.integers(len(pool)))]
        d = int(rng.choice([-1, 1])) if NULLS[null]["direction"] == "random" else signal["direction"]
        distance = abs(signal["signal_close"] - signal["stop"])
        made.append({"config": "C1", "session": signal["session"], "contract": bar["contract"], "signal_time": bar["signal_time"], "direction": d,
                     "signal_close": bar["close"], "atr": bar["atr"], "stop": engine.tickround(bar["close"] - d * distance, tick, -d),
                     "limit": engine.tickround(bar["close"] + d * .25 * bar["atr"], tick, -d), "prior5_volume": bar["prior5_volume"],
                     "htf_aligned": False, "signal_eligible": True, "reason": "ELIGIBLE", "setup": f"random_{null}", "volatility_regime": bar["volatility_regime"],
                     "matched_signal_time": signal["signal_time"]})
    made.sort(key=lambda s: (s["session"], s["signal_time"]))
    return made


def summary(trades: list[dict]) -> dict:
    net = [t["net_pnl"] for t in trades]
    gains, losses = sum(x for x in net if x > 0), -sum(x for x in net if x < 0)
    return {"trades": len(net), "net": float(sum(net)), "mean": float(np.mean(net)) if net else 0.0,
            "profit_factor": gains / losses if losses else None, "sessions": len({t["session"] for t in trades})}


def ledger_hash(trades: list[dict]) -> str:
    keys = ("session", "direction", "entry_time", "exit_time", "entry", "exit", "quantity", "net_pnl")
    return hashlib.sha256(json.dumps([[t[k] for k in keys] for t in trades], default=str).encode()).hexdigest()


def reproduce(engine, config, info, minute, actual) -> dict:
    report = {}
    for slip in (1, 3):
        trades, *_ = engine.run_config("MNQ", config, minute, actual, info, slip)
        saved = pd.read_csv(c1.MICRO / f"results/MNQ/C1/slip{slip}/trades.csv")
        same = len(saved) == len(trades) and all(abs(s - t["net_pnl"]) < 1e-6 for s, t in zip(saved.net_pnl, trades)) and list(saved.entry_time) == [t["entry_time"] for t in trades]
        report[f"slip{slip}"] = {**summary(trades), "identical_to_saved": bool(same), "ledger_sha256": ledger_hash(trades)}
        if not same:
            raise SystemExit(f"C1 did not reproduce at {slip} tick(s): stop")
    return report


def check_signals(made: list[dict], actual: list[dict], bars: dict) -> None:
    want = pd.Series([s["session"] for s in actual]).value_counts().to_dict()
    got = pd.Series([s["session"] for s in made]).value_counts().to_dict()
    assert want == got, "signal counts per session differ"
    for s in made:
        assert s["signal_time"] in {b["signal_time"] for b in bars[s["session"]]}, "signal outside the candidate bars"
        assert s["direction"] * (s["signal_close"] - s["stop"]) > 0, "stop on the wrong side"


def run() -> None:
    spec_path = OUT / "SPEC.json"
    digest = sha(spec_path)
    if json.loads(spec_path.read_text()) != json.loads(json.dumps(spec())):
        raise SystemExit("Code no longer matches the frozen SPEC.json: stop")
    if (OUT / "results.json").exists():
        raise SystemExit("Benchmark already ran. It is not rerun.")
    started = time.monotonic()
    engine, config, info, minute, frames = load()
    actual = engine.signals("MNQ", config, minute, frames, info)
    base = reproduce(engine, config, info, minute, actual)
    print("C1 reproduced:", base, flush=True)
    bars = candidates(engine, minute, frames)
    rows, samples = [], {}
    for null, setup in NULLS.items():
        for slip, count in REPLICATIONS.items():
            rng = np.random.default_rng([setup["seed"], slip])
            for rep in range(count):
                made = random_signals(engine, actual, bars, null, rng)
                check_signals(made, actual, bars)
                trades, decisions, *_ = engine.run_config("MNQ", config, minute, made, info, slip)
                rows.append({"null": null, "slip": slip, "replication": rep, **summary(trades), "ledger_sha256": ledger_hash(trades),
                             "rejected": sum(d["disposition"] != "FILLED" for d in decisions)})
                if rep < 3:
                    samples[f"{null}_slip{slip}_{rep}"] = trades
            print(null, f"slip{slip}", count, "done", round(time.monotonic() - started), "s", flush=True)
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "replications.csv", index=False)
    with (OUT / "sample_ledgers.json").open("x") as handle:
        json.dump(samples, handle, default=str)
    results = evaluate(table, base, digest)
    results["elapsed_seconds"] = round(time.monotonic() - started, 1)
    with (OUT / "results.json").open("x") as handle:
        json.dump(results, handle, indent=2)
    print(json.dumps(results["verdicts"], indent=2))


def evaluate(table: pd.DataFrame, base: dict, digest: str) -> dict:
    out = {"spec_sha256": digest, "actual": base, "nulls": {}}
    for null in NULLS:
        out["nulls"][null] = {}
        for slip in REPLICATIONS:
            part = table[(table.null == null) & (table.slip == slip)]
            actual = base[f"slip{slip}"]["net"]
            beat = int((part.net >= actual - 1e-9).sum())
            out["nulls"][null][f"slip{slip}"] = {
                "replications": len(part), "actual_net": actual, "p_one_sided": (1 + beat) / (1 + len(part)),
                "random_net_mean": float(part.net.mean()), "random_net_median": float(part.net.median()),
                "random_net_p05": float(part.net.quantile(.05)), "random_net_p95": float(part.net.quantile(.95)),
                "share_random_positive": float((part.net > 0).mean()), "random_trades_median": float(part.trades.median()),
                "random_mean_per_trade": float(part.net.sum() / max(part.trades.sum(), 1)), "actual_percentile": float((part.net < actual).mean() * 100)}
    p = {null: out["nulls"][null]["slip1"]["p_one_sided"] for null in NULLS}
    order = sorted(p, key=p.get)
    holm, running = {}, 0.0
    for rank, null in enumerate(order):
        running = max(running, min(1.0, p[null] * (len(order) - rank)))
        holm[null] = running
    out["holm_slip1"] = holm
    out["verdicts"] = {null: {"label": NULLS[null]["label"], "p_one_sided_slip1": p[null], "holm": holm[null],
                              "verdict": "BEATS_RANDOM" if p[null] <= .05 else "NOT_DISTINGUISHABLE_FROM_RANDOM"} for null in NULLS}
    out["primary"] = out["verdicts"]["N1"]["verdict"]
    return out


def verify() -> None:
    """Recompute replications 0-4 of each null and slip, and the actual ledgers, from scratch."""
    results = json.loads((OUT / "results.json").read_text())
    table = pd.read_csv(OUT / "replications.csv")
    engine, config, info, minute, frames = load()
    actual = engine.signals("MNQ", config, minute, frames, info)
    base = reproduce(engine, config, info, minute, actual)
    problems = [f"actual {k} hash differs" for k in base if base[k]["ledger_sha256"] != results["actual"][k]["ledger_sha256"]]
    bars = candidates(engine, minute, frames)
    for null, setup in NULLS.items():
        for slip, count in REPLICATIONS.items():
            rng = np.random.default_rng([setup["seed"], slip])
            for rep in range(5):
                made = random_signals(engine, actual, bars, null, rng)
                trades, *_ = engine.run_config("MNQ", config, minute, made, info, slip)
                saved = table[(table.null == null) & (table.slip == slip) & (table.replication == rep)].iloc[0]
                if ledger_hash(trades) != saved.ledger_sha256:
                    problems.append(f"{null} slip{slip} replication {rep} differs")
    recomputed = evaluate(table, results["actual"], results["spec_sha256"])
    if recomputed["verdicts"] != results["verdicts"]:
        problems.append("verdicts do not recompute from replications.csv")
    if len(table) != 2 * sum(REPLICATIONS.values()):
        problems.append("replication count differs from the spec")
    receipt = {"verification": "PASSED" if not problems else "FAILED", "problems": problems, "checked_at": datetime.now(timezone.utc).isoformat(),
               "files": {name: sha(OUT / name) for name in ("SPEC.json", "replications.csv", "results.json", "sample_ledgers.json")}}
    (OUT / "verification.json").write_text(json.dumps(receipt, indent=2))
    print(receipt["verification"], problems)


def record() -> None:
    results = json.loads((OUT / "results.json").read_text())
    if json.loads((OUT / "verification.json").read_text())["verification"] != "PASSED":
        raise SystemExit("Not verified: nothing recorded")
    for null in NULLS:
        verdict = results["verdicts"][null]
        outcome = {"verdict": verdict["verdict"], "p_one_sided_slip1": verdict["p_one_sided_slip1"], "holm": verdict["holm"],
                   "actual_net_slip1": results["actual"]["slip1"]["net"], **{k: v for k, v in results["nulls"][null]["slip1"].items() if k.startswith("random_")},
                   "slip3": results["nulls"][null]["slip3"]}
        added = registry.record_experiment_outcome(strategy_id=f"TF-CLAUDE-MNQ-C1-RANDOM-ENTRY-{null}-v1", plan_sha256=results["spec_sha256"], outcome=outcome,
                                                   status=verdict["verdict"], source=str((OUT / "results.json").relative_to(ROOT)),
                                                   recorded_at=datetime.now(timezone.utc).isoformat())
        print(null, "recorded" if added else "already recorded")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--plan", action="store_true")
    group.add_argument("--verify", action="store_true")
    group.add_argument("--record", action="store_true")
    args = parser.parse_args()
    plan() if args.plan else verify() if args.verify else record() if args.record else run()
