#!/usr/bin/env python3
"""Is MES-B3's profit entry timing, or just the market's direction?

MES-B3 (trend pullback, trailing exit) earned +$2,329 on 89 development trades, all of it from longs. Every
eligible B3 signal gets one random counterpart in the same session, with the SAME direction, so long and short
exposure is matched exactly and only the timing is random:

  N1  same direction, random time among bars whose 15-minute trend agrees with that direction
      (keeps B3's trend filter; asks whether the pullback-reclaim trigger adds anything)
  N2  same direction, random time among all bars in B3's window
      (asks whether B3's whole entry timing beats same-direction exposure at random times)

Same window, same stop distance in points, same 0.25 ATR IOC limit and 5-minute volume measure, and the frozen
engine's run_config unchanged: trailing exit, 2 trades a day, one position, sizing, floors, fees, 15:55 flat.
MES-B3 was selected as the best of 58 matrix units after its results were seen, so a pass is necessary, not
sufficient. Development data only.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_b3_random_entry_benchmark.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_b3_random_entry_benchmark.py
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_b3_random_entry_benchmark.py --verify
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_b3_random_entry_benchmark.py --record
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
import run_random_entry_benchmark as base  # noqa: E402  (summary, ledger_hash, evaluate-style helpers)
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/b3_random_entry_benchmark_v1"
PRODUCT = "MES"
META = {"tick": .25, "point": 5., "fee": 1.22, "max_qty": 10}
SAVED = c1.MICRO / "results/MES/B3"
NULLS = {"N1": {"bars": "trend_aligned", "seed": 2026110301, "label": "Same direction, random time, trend filter kept"},
         "N2": {"bars": "any", "seed": 2026110302, "label": "Same direction, random time, no trend filter"}}
REPLICATIONS = {1: 1000, 3: 200}
WINDOW = (585, 690)
PARTITION = "development_only_2025-03-17_2026-01-02; MES micro_extension_v1 binding; already consumed"
HYPOTHESIS = {
    "N1": "MES-B3's eligible signals earn more net than same-direction entries at random trend-aligned bars in the same window and sessions, with the same stop distance, rules and costs.",
    "N2": "MES-B3's eligible signals earn more net than same-direction entries at random bars in the same window and sessions, with the same stop distance, rules and costs.",
}
DECISION = ("Primary: N2 at 1 tick, B3's whole entry timing against same-direction random timing. BEATS_SAME_DIRECTION_RANDOM if the one-sided p, "
            "(1 + random nets >= actual) / (1 + replications), is at most 0.05, otherwise DIRECTION_EXPOSURE_EXPLAINS_RESULT. N1 is reported with the same "
            "rule, as a diagnostic of the pullback trigger beyond the trend filter. Holm across N1 and N2 is reported; 3-tick results are reported, not decisive. "
            "MES-B3 was selected as the best of 58 units after its results were seen, so BEATS is necessary, not sufficient, and never validation.")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def spec() -> dict:
    return {"benchmark": "b3_random_entry_benchmark_v1", "candidate": "TF-TRADEFIRST-MES-B3-v1", "engine": "reports/futures/trade_first/v1/engine.py, unedited",
            "data": "reports/futures/trade_first/micro_extension_v1/DATA_BINDINGS.json MES snapshot, hash-checked", "partition": PARTITION,
            "data_rights": "Massive development bars; owner confirmed private research may proceed on 2026-11-02 (CLAUDE.md); written scope not yet on file",
            "matching": {"unit": "each eligible (trend-aligned) B3 signal row", "session": "same session", "count": "one random signal per eligible signal",
                         "direction": "same as the matched signal, so long and short exposure is identical",
                         "time": "uniform over 5-minute bars ending 09:50-11:30 ET with finite positive ATR; N1 also requires the 15-minute trend sign to equal the direction",
                         "stop": "random bar close minus direction times the matched signal's stop distance, rounded away from entry",
                         "limit": "random bar close plus direction times 0.25 x that bar's ATR", "atr": "the random bar's ATR, which also sets the trailing stop",
                         "everything_else": "frozen run_config, unchanged"},
            "selection": "MES-B3 was the best of 58 comparable units in market_intelligence_v1, chosen after its results were seen",
            "nulls": NULLS, "replications": {f"slip{k}": v for k, v in REPLICATIONS.items()}, "hypotheses": HYPOTHESIS, "decision_rule": DECISION,
            "clustering": "Whole ledgers on the same sessions with the same signal counts, so no trade is treated as independent"}


def plan() -> None:
    OUT.mkdir(parents=True, exist_ok=False)
    path = OUT / "SPEC.json"
    with path.open("x") as handle:
        json.dump(spec(), handle, indent=2)
    digest = sha(path)
    stamp = datetime.now(timezone.utc).isoformat()
    for name in NULLS:
        added = registry.register_experiment(
            hypothesis=HYPOTHESIS[name], strategy_id=f"TF-CLAUDE-MES-B3-RANDOM-ENTRY-{name}-v1", spec_sha256=digest,
            parameters={"plan_sha256": digest, "null": name, "config": {"family": "PULLBACK", "tf": 5, "exit": "TRAIL", "entry": "IOC", "benchmark": f"RANDOM_ENTRY_{name}"},
                        "replications": REPLICATIONS[1]},
            instrument=PRODUCT, timeframe="1m execution / 5m signals", partition=PARTITION, status="REGISTERED_BEFORE_RANDOM_LEDGERS", timestamp=stamp,
            source=str(path.relative_to(ROOT)))
        print(name, "registered" if added else "already registered")
    print("SPEC sha256", digest)


def load():
    engine, _ = c1.load_frozen()
    engine.PRODUCTS.update({PRODUCT: META})
    config = next(c for c in engine.CONFIGS if c["id"] == "B3")
    info = c1.w.read(c1.MICRO / "DATA_BINDINGS.json")[PRODUCT]
    if sha(ROOT / info["snapshot"]) != info["sha256"]:
        raise SystemExit("MES snapshot hash mismatch")
    minute = pd.read_pickle(ROOT / info["snapshot"])
    return engine, config, info, minute, engine.features(minute)


def candidates(minute, frames) -> dict:
    out = {}
    for day, b in frames[5].groupby("session_end_date", sort=True):
        b = b.reset_index(drop=True)
        m = minute[minute.session_end_date.eq(day)]
        bars = []
        for i, r in b.iterrows():
            clock = r.bar_end_et.hour * 60 + r.bar_end_et.minute
            if not WINDOW[0] <= clock <= WINDOW[1] or i < 3 or not np.isfinite(r.atr5) or r.atr5 <= 0:
                continue
            end = r.bar_end_et
            bars.append({"signal_time": end.isoformat(), "close": float(r.close), "atr": float(r.atr5), "contract": r.selected_contract,
                         "htf_sign": int(r.htf_sign) if pd.notna(r.htf_sign) else 0,
                         "prior5_volume": float(m[(m.bar_start_et >= end - pd.Timedelta(minutes=5)) & (m.bar_start_et < end)].volume.sum()),
                         "volatility_regime": "HIGH" if r.vol_ratio5 > 1.25 else "LOW" if r.vol_ratio5 < .75 else "NORMAL" if pd.notna(r.vol_ratio5) else "UNKNOWN"})
        out[str(day)] = bars
    return out


def random_signals(engine, eligible: list[dict], bars: dict, null: str, rng) -> list[dict]:
    tick = META["tick"]
    made = []
    for signal in eligible:
        d = signal["direction"]
        pool = [b for b in bars.get(signal["session"], []) if NULLS[null]["bars"] == "any" or b["htf_sign"] == d]
        if not pool:
            raise SystemExit(f"No candidate bars for {signal['session']} {null}")
        bar = pool[int(rng.integers(len(pool)))]
        distance = abs(signal["signal_close"] - signal["stop"])
        made.append({"config": "B3", "session": signal["session"], "contract": bar["contract"], "signal_time": bar["signal_time"], "direction": d,
                     "signal_close": bar["close"], "atr": bar["atr"], "stop": engine.tickround(bar["close"] - d * distance, tick, -d),
                     "limit": engine.tickround(bar["close"] + d * .25 * bar["atr"], tick, -d), "prior5_volume": bar["prior5_volume"],
                     "htf_aligned": True, "signal_eligible": True, "reason": "ELIGIBLE", "setup": f"random_{null}", "volatility_regime": bar["volatility_regime"]})
    made.sort(key=lambda s: (s["session"], s["signal_time"]))
    return made


def reproduce(engine, config, info, minute, actual) -> dict:
    report = {}
    for slip in (1, 3):
        trades, *_ = engine.run_config(PRODUCT, config, minute, actual, info, slip)
        saved = pd.read_csv(SAVED / f"slip{slip}/trades.csv")
        same = len(saved) == len(trades) and all(abs(s - t["net_pnl"]) < 1e-6 for s, t in zip(saved.net_pnl, trades)) and list(saved.entry_time) == [t["entry_time"] for t in trades]
        long_r = [t["net_pnl"] / t["initial_risk_usd"] for t in trades if t["direction"] == 1]
        report[f"slip{slip}"] = {**base.summary(trades), "identical_to_saved": bool(same), "ledger_sha256": base.ledger_hash(trades),
                                 "long_trades": len(long_r), "long_net": round(sum(t["net_pnl"] for t in trades if t["direction"] == 1), 2),
                                 "short_net": round(sum(t["net_pnl"] for t in trades if t["direction"] == -1), 2)}
        if not same:
            raise SystemExit(f"MES-B3 did not reproduce at {slip} tick(s): stop")
    return report


def side_summary(trades: list[dict]) -> dict:
    return {**base.summary(trades), "long_net": float(sum(t["net_pnl"] for t in trades if t["direction"] == 1)),
            "short_net": float(sum(t["net_pnl"] for t in trades if t["direction"] == -1)), "long_trades": sum(t["direction"] == 1 for t in trades)}


def evaluate(table: pd.DataFrame, actual: dict, digest: str) -> dict:
    out = {"spec_sha256": digest, "actual": actual, "nulls": {}}
    for null in NULLS:
        out["nulls"][null] = {}
        for slip in REPLICATIONS:
            part = table[(table.null == null) & (table.slip == slip)]
            a = actual[f"slip{slip}"]["net"]
            out["nulls"][null][f"slip{slip}"] = {
                "replications": len(part), "actual_net": a, "p_one_sided": (1 + int((part.net >= a - 1e-9).sum())) / (1 + len(part)),
                "random_net_mean": float(part.net.mean()), "random_net_p05": float(part.net.quantile(.05)), "random_net_p95": float(part.net.quantile(.95)),
                "random_long_net_mean": float(part.long_net.mean()), "random_short_net_mean": float(part.short_net.mean()),
                "actual_long_net": actual[f"slip{slip}"]["long_net"], "actual_short_net": actual[f"slip{slip}"]["short_net"],
                "p_long_side": (1 + int((part.long_net >= actual[f"slip{slip}"]["long_net"] - 1e-9).sum())) / (1 + len(part)),
                "random_trades_median": float(part.trades.median()), "actual_percentile": float((part.net < a).mean() * 100)}
    p = {null: out["nulls"][null]["slip1"]["p_one_sided"] for null in NULLS}
    order = sorted(p, key=p.get)
    holm, running = {}, 0.0
    for rank, null in enumerate(order):
        running = max(running, min(1.0, p[null] * (len(order) - rank)))
        holm[null] = running
    out["holm_slip1"] = holm
    verdict = {null: "BEATS_SAME_DIRECTION_RANDOM" if p[null] <= .05 else "DIRECTION_EXPOSURE_EXPLAINS_RESULT" for null in NULLS}
    out["verdicts"] = {null: {"label": NULLS[null]["label"], "p_one_sided_slip1": p[null], "holm": holm[null], "verdict": verdict[null]} for null in NULLS}
    out["primary"] = verdict["N2"]
    return out


def run() -> None:
    spec_path = OUT / "SPEC.json"
    digest = sha(spec_path)
    if json.loads(spec_path.read_text()) != json.loads(json.dumps(spec())):
        raise SystemExit("Code no longer matches the frozen SPEC.json: stop")
    if (OUT / "results.json").exists():
        raise SystemExit("Benchmark already ran. It is not rerun.")
    started = time.monotonic()
    engine, config, info, minute, frames = load()
    signals = engine.signals(PRODUCT, config, minute, frames, info)
    actual = reproduce(engine, config, info, minute, signals)
    print("MES-B3 reproduced:", actual, flush=True)
    eligible = [s for s in signals if s["signal_eligible"]]
    bars = candidates(minute, frames)
    rows, samples = [], {}
    for null, setup in NULLS.items():
        for slip, count in REPLICATIONS.items():
            rng = np.random.default_rng([setup["seed"], slip])
            for rep in range(count):
                made = random_signals(engine, eligible, bars, null, rng)
                trades, *_ = engine.run_config(PRODUCT, config, minute, made, info, slip)
                rows.append({"null": null, "slip": slip, "replication": rep, **side_summary(trades), "ledger_sha256": base.ledger_hash(trades)})
                if rep < 3:
                    samples[f"{null}_slip{slip}_{rep}"] = trades
            print(null, f"slip{slip}", count, "done", round(time.monotonic() - started), "s", flush=True)
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "replications.csv", index=False)
    with (OUT / "sample_ledgers.json").open("x") as handle:
        json.dump(samples, handle, default=str)
    results = evaluate(table, actual, digest)
    results["elapsed_seconds"] = round(time.monotonic() - started, 1)
    with (OUT / "results.json").open("x") as handle:
        json.dump(results, handle, indent=2)
    print(json.dumps(results["verdicts"], indent=2))


def verify() -> None:
    results = json.loads((OUT / "results.json").read_text())
    table = pd.read_csv(OUT / "replications.csv")
    engine, config, info, minute, frames = load()
    signals = engine.signals(PRODUCT, config, minute, frames, info)
    actual = reproduce(engine, config, info, minute, signals)
    problems = [f"actual {k} differs" for k in actual if actual[k]["ledger_sha256"] != results["actual"][k]["ledger_sha256"]]
    eligible = [s for s in signals if s["signal_eligible"]]
    bars = candidates(minute, frames)
    for null, setup in NULLS.items():
        for slip in REPLICATIONS:
            rng = np.random.default_rng([setup["seed"], slip])
            for rep in range(5):
                made = random_signals(engine, eligible, bars, null, rng)
                assert sorted(s["direction"] for s in made) == sorted(s["direction"] for s in eligible), "direction exposure not matched"
                trades, *_ = engine.run_config(PRODUCT, config, minute, made, info, slip)
                saved = table[(table.null == null) & (table.slip == slip) & (table.replication == rep)].iloc[0]
                if base.ledger_hash(trades) != saved.ledger_sha256:
                    problems.append(f"{null} slip{slip} replication {rep} differs")
    if evaluate(table, results["actual"], results["spec_sha256"])["verdicts"] != results["verdicts"]:
        problems.append("verdicts do not recompute")
    receipt = {"verification": "PASSED" if not problems else "FAILED", "problems": problems, "checked_at": datetime.now(timezone.utc).isoformat(),
               "files": {name: sha(OUT / name) for name in ("SPEC.json", "replications.csv", "results.json", "sample_ledgers.json")}}
    (OUT / "verification.json").write_text(json.dumps(receipt, indent=2))
    print(receipt["verification"], problems)


def record() -> None:
    results = json.loads((OUT / "results.json").read_text())
    if json.loads((OUT / "verification.json").read_text())["verification"] != "PASSED":
        raise SystemExit("Not verified: nothing recorded")
    for null in NULLS:
        v = results["verdicts"][null]
        outcome = {"verdict": v["verdict"], "p_one_sided_slip1": v["p_one_sided_slip1"], "holm": v["holm"], **results["nulls"][null]["slip1"], "slip3": results["nulls"][null]["slip3"]}
        added = registry.record_experiment_outcome(strategy_id=f"TF-CLAUDE-MES-B3-RANDOM-ENTRY-{null}-v1", plan_sha256=results["spec_sha256"], outcome=outcome,
                                                   status=v["verdict"], source=str((OUT / "results.json").relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
        print(null, "recorded" if added else "already recorded")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--plan", action="store_true")
    group.add_argument("--verify", action="store_true")
    group.add_argument("--record", action="store_true")
    args = parser.parse_args()
    plan() if args.plan else verify() if args.verify else record() if args.record else run()
