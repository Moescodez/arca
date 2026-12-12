"""Do B3's long entries beat random long timing on a window B3 has never seen?

b3_random_entry_benchmark_v1 found MES-B3 as a whole not distinguishable from same-direction random timing (p 0.16).
A post hoc side split put B3's longs in the top 0.8% of random long ledgers and its shorts in the bottom 0.4%. This
tests the long side alone, once, on the only S&P futures window B3 has not run on: ES 1-minute bars over 2024-11-01
to 2025-03-14 (20 warm-up and 63 evaluation sessions), with MES contract economics, through the frozen engine.

The hypothesis was formed after seeing the development results, and MES-B3 was the best of 58 units, so a pass is
the first independent support, never validation. About 21 long trades are expected, so the test is weak: roughly 19%
power at the full development effect. A fail parks B3, it does not refute it.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_b3_long_earlier_window.py --freeze    # writes SPEC.json, opens no bars
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_b3_long_earlier_window.py --plan      # registers, opens no bars
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_b3_long_earlier_window.py             # builds the snapshot, runs once
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_b3_long_earlier_window.py --verify
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_b3_long_earlier_window.py --record
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_b3_random_entry_benchmark as v1  # noqa: E402  (candidates, random_signals, side_summary, MES economics)
import run_c1_cross_market as c1  # noqa: E402
import run_random_entry_benchmark as base  # noqa: E402  (summary, ledger_hash)
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/b3_long_earlier_window_v1"
DATA = ROOT / "data/futures/ema50_reclaim_development_20241101_20250314"
SOURCE = DATA / "normalized/ES_continuous_unadjusted_1min.csv.gz"
MANIFEST = DATA / "manifests/dataset.json"
ROLLS = DATA / "normalized/ES_roll_calendar.csv"
ADMISSION = ROOT / "reports/futures/ema50_failed_breakout_reclaim/v1/session_admission.csv"
START, END = "2024-11-01", "2025-03-14"
PRODUCT = "MES_ES_PROXY"
META = v1.META
WARMUP = 20
MIN_LONG_TRADES = 15
SEED = 2026110401
REPLICATIONS = {1: 1000, 3: 200}
PARTITION = "earlier_development_20241101_20250314; ES bars already used by other strategies, never by B3"
IDS = {"primary": "TF-CLAUDE-MES-B3-LONG-EARLIER-ES-v1", "secondary": "TF-CLAUDE-MES-B3-UNCHANGED-EARLIER-ES-v1"}
HYPOTHESIS = {
    "primary": ("On ES 1-minute bars, 2024-12-03 to 2025-03-14, with MES economics, B3's eligible long signals traded alone under the frozen account "
                "rules earn positive net at 1 tick and more net than same-session random long entries at any bar in B3's window with the same stop distance."),
    "secondary": "Descriptive only: B3 unchanged, both sides, on the same bars, to show whether the development side asymmetry recurs.",
}
DECISION = (f"Primary only, 1 tick. INSUFFICIENT_SAMPLE if long-only B3 makes fewer than {MIN_LONG_TRADES} trades. Otherwise SUPPORTED if its net is positive "
            "and the one-sided p, (1 + random nets >= actual) / (1 + replications), is at most 0.05; NOT_SUPPORTED otherwise. One test, so no "
            "multiplicity adjustment inside the study. 3-tick figures and the unchanged two-sided B3 are reported, never decisive. A 3-tick ledger "
            "with zero fills is UNTESTED.")
CONSEQUENCE = {"SUPPORTED": "First independent support for B3 longs, still exploratory: one window, ES proxy, post hoc hypothesis. Next evidence is a prospective paper record, not more history.",
               "NOT_SUPPORTED": "B3 is parked, not refuted: the test has about 19% power, and no other unseen S&P futures window is admitted or available.",
               "INSUFFICIENT_SAMPLE": "No verdict. B3 is parked for lack of testable data."}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def binding() -> dict:
    """The session calendar from admission metadata only. No bar is read."""
    with ADMISSION.open() as handle:
        rows = [r for r in csv.DictReader(handle) if r["market"] == "ES"]
    excluded = {r["session"]: r for r in rows if r["admitted"] != "True"}
    closed = {day for day, r in excluded.items() if r["expected_minutes"] == "0" and r["observed_minutes"] == "0"}
    weekdays, day = [], date.fromisoformat(START)
    while day <= date.fromisoformat(END):
        if day.weekday() < 5:
            weekdays.append(day.isoformat())
        day += timedelta(days=1)
    scheduled = [d for d in weekdays if d not in closed]
    admitted = [d for d in scheduled if d not in excluded]
    with ROLLS.open() as handle:
        rolls = [r["session_end_date"] for r in csv.DictReader(handle) if r["rolled"] == "True"]
    return {"product": PRODUCT, "scheduled_sessions": scheduled, "admitted_sessions": admitted, "warmup_sessions": admitted[:WARMUP],
            "evaluation_sessions": admitted[WARMUP:], "roll_sessions": [d for d in rolls if d in admitted],
            "excluded_sessions": [{"session": d, "reason": excluded[d]["reason"]} for d in scheduled if d in excluded],
            "closed_sessions": sorted(closed), "no_imputation": True}


def spec() -> dict:
    cal = binding()
    return {"study": "b3_long_earlier_window_v1", "candidate": "TF-TRADEFIRST-MES-B3-v1, eligible long signals only; shorts are dropped before the account path",
            "engine": "reports/futures/trade_first/v1/engine.py, unedited, loaded through run_c1_cross_market.load_frozen with its binding hashes checked",
            "execution": ("Frozen IOC limit entry, as B3 was selected and benchmarked. This is an owner-approved exception to the replay_resting_limit_v2 rule, "
                          "as in c1_earlier_window_v1, because the hypothesis is about the IOC ledger; changing the fill model would change the hypothesis."),
            "origin": ("Post hoc. In b3_random_entry_benchmark_v1 the side split, chosen after the totals were seen, put B3 longs at 0.8% of random long "
                       "ledgers. MES-B3 was itself the best of 58 units in market_intelligence_v1."),
            "data": {"source": str(SOURCE.relative_to(ROOT)), "source_sha256": sha(SOURCE), "manifest": str(MANIFEST.relative_to(ROOT)), "manifest_sha256": sha(MANIFEST),
                     "admission": str(ADMISSION.relative_to(ROOT)), "admission_sha256": sha(ADMISSION), "rolls": str(ROLLS.relative_to(ROOT)), "rolls_sha256": sha(ROLLS),
                     "provider": "Massive, existing subscription, already on disk; nothing is downloaded",
                     "rights": "Owner stated on 2026-11-02 that private research on Massive data may proceed (CLAUDE.md); written scope not yet on file"},
            "proxy": ("ES exact-contract bars with MES economics: tick 0.25, $5 a point, $1.22 a side, at most 10 contracts. MES tracks ES to about a tick. "
                      "The 1%-of-prior-5-minute-volume cap uses ES volume; RISK_OR_LIQUIDITY_CAP decisions are counted and reported."),
            "calendar": {k: (len(v) if isinstance(v, list) and k != "roll_sessions" else v) for k, v in cal.items()},
            "calendar_sessions": cal,
            "prior_use": ("These ES bars were used by ema50_failed_breakout_reclaim_v1 and ema20_breakout_retest_v1, and SPY on these dates by c1_earlier_window_v1. "
                          "B3 has never run here. Unseen by B3, not by the program."),
            "excluded_alternatives": {"SPY": "Same dates, so not independent evidence; not run", "2023-11 to 2024-10": "Reserved for MNQ-C1, whose data scope includes MES",
                                      "2022-11 to 2023-10": "Reserved by TF-MNQ-HTF-RECLAIM-INDEPENDENT-01, and Massive returns no futures bars before 2024",
                                      "2026-01-05 onward": "Reserved validation and holdout partitions"},
            "null": {"name": "N2_long", "matching": v1.spec()["matching"] | {"unit": "each eligible long B3 signal row", "direction": "long"},
                     "seed": SEED, "replications": {f"slip{k}": n for k, n in REPLICATIONS.items()}},
            "hypotheses": HYPOTHESIS, "decision_rule": DECISION, "consequences": CONSEQUENCE, "min_long_trades": MIN_LONG_TRADES,
            "power": ("Bootstrap from the 61 development long trades (mean +0.45R, SD 2.1R) against a random-long mean of about +0.05R: with 21 trades, "
                      "power is about 0.19 at the full development effect and 0.10 at half of it. At the full effect, B3 would still land at or below "
                      "the random median 18% of the time."),
            "clustering": "Whole ledgers on the same sessions with the same signal count, so no trade is treated as independent",
            "bounds": "Run once, never rerun. No other instrument, window, rule or fill model. Every random ledger and both registrations are counted."}


def freeze() -> None:
    OUT.mkdir(parents=True, exist_ok=False)
    with (OUT / "SPEC.json").open("x") as handle:
        json.dump(spec(), handle, indent=2)
    print("SPEC sha256", sha(OUT / "SPEC.json"))


def frozen_digest() -> str:
    path = OUT / "SPEC.json"
    if json.loads(path.read_text()) != json.loads(json.dumps(spec())):
        raise SystemExit("Code or inputs no longer match the frozen SPEC.json: stop")
    return sha(path)


def plan() -> None:
    digest = frozen_digest()
    stamp = datetime.now(timezone.utc).isoformat()
    for role, strategy_id in IDS.items():
        added = registry.register_experiment(
            hypothesis=HYPOTHESIS[role], strategy_id=strategy_id, spec_sha256=digest,
            parameters={"plan_sha256": digest, "role": role, "config": {"family": "PULLBACK", "tf": 5, "exit": "TRAIL", "entry": "IOC", "sides": "LONG" if role == "primary" else "BOTH"},
                        "null": "N2_long" if role == "primary" else None, "replications": REPLICATIONS[1] if role == "primary" else 0},
            instrument=PRODUCT, timeframe="1m execution / 5m signals", partition=PARTITION, status="REGISTERED_BEFORE_BARS", timestamp=stamp,
            source=str((OUT / "SPEC.json").relative_to(ROOT)))
        print(strategy_id, "registered" if added else "already registered")


def registered(digest: str) -> bool:
    rows = registry.read_registry()
    return all(any(r.get("event_type") == "experiment_registration" and r.get("strategy_id") == sid and r.get("spec_sha256") == digest for r in rows)
               for sid in IDS.values())


def snapshot(info: dict) -> pd.DataFrame:
    """Engine input built the way trade_first/v1/prepare.py builds it, from the admitted sessions only."""
    path = OUT / "inputs/ES_earlier.pkl.gz"
    if path.exists():
        return pd.read_pickle(path)
    f = pd.read_csv(SOURCE, usecols=["timestamp_utc", "open", "high", "low", "close", "volume", "session_end_date", "selected_contract", "roll_event"])
    assert f.timestamp_utc.is_monotonic_increasing and not f.timestamp_utc.duplicated().any()
    f["bar_start_utc"] = pd.to_datetime(f.pop("timestamp_utc"), utc=True)
    f["bar_start_et"] = f.bar_start_utc.dt.tz_convert("America/New_York")
    clock = f.bar_start_et.dt.hour * 60 + f.bar_start_et.dt.minute
    days = info["admitted_sessions"]
    f = f[f.session_end_date.isin(days) & f.bar_start_et.dt.strftime("%Y-%m-%d").eq(f.session_end_date) & clock.between(570, 959)].copy().reset_index(drop=True)
    assert f.groupby("session_end_date").size().eq(390).all() and sorted(f.session_end_date.unique()) == days, "admitted session not complete"
    assert f.groupby("session_end_date").selected_contract.nunique().eq(1).all()
    assert f[["open", "high", "low", "close", "volume"]].notna().all().all() and f.volume.ge(0).all()
    assert (f.high >= f[["open", "close", "low"]].max(axis=1)).all() and (f.low <= f[["open", "close", "high"]].min(axis=1)).all()
    daily = f.groupby("session_end_date").selected_contract.first()
    assert daily.index[daily.ne(daily.shift())].tolist()[1:] == info["roll_sessions"], "roll calendar disagrees with the bars"
    f["instrument"] = "ES"
    path.parent.mkdir(exist_ok=True)
    f.to_pickle(path)
    return f


def load():
    engine, _ = c1.load_frozen()
    engine.PRODUCTS.update({PRODUCT: META})
    config = next(c for c in engine.CONFIGS if c["id"] == "B3")
    info = binding()
    minute = snapshot(info)
    return engine, config, info, minute, engine.features(minute)


def ledgers(engine, config, info, minute, signals) -> dict:
    longs = [s for s in signals if s["direction"] == 1]
    out = {}
    for role, rows in (("long_only", longs), ("unchanged", signals)):
        for slip in REPLICATIONS:
            trades, decisions, *_ = engine.run_config(PRODUCT, config, minute, rows, info, slip)
            r = [t["net_pnl"] / t["initial_risk_usd"] for t in trades]
            reasons = pd.Series([d["disposition"] for d in decisions]).value_counts().to_dict() if decisions else {}
            out[f"{role}_slip{slip}"] = {**v1.side_summary(trades), "total_r": float(sum(r)), "mean_r": float(np.mean(r)) if r else None,
                                         "ledger_sha256": base.ledger_hash(trades), "fill_status": "FILLED" if trades else "UNTESTED_ZERO_FILLS",
                                         "decisions": {str(k): int(v) for k, v in reasons.items()}, "trade_rows": trades}
    return out


def decide(actual_long: dict, p: float) -> str:
    if actual_long["trades"] < MIN_LONG_TRADES:
        return "INSUFFICIENT_SAMPLE"
    return "SUPPORTED" if actual_long["net"] > 0 and p <= .05 else "NOT_SUPPORTED"


def evaluate(table: pd.DataFrame, actual: dict, digest: str) -> dict:
    out = {"spec_sha256": digest, "actual": {k: {x: y for x, y in v.items() if x != "trade_rows"} for k, v in actual.items()}, "null": {}}
    for slip in REPLICATIONS:
        part = table[table.slip == slip]
        a = actual[f"long_only_slip{slip}"]
        out["null"][f"slip{slip}"] = {"replications": len(part), "actual_net": a["net"], "actual_trades": a["trades"],
                                      "p_one_sided": (1 + int((part.net >= a["net"] - 1e-9).sum())) / (1 + len(part)),
                                      "random_net_mean": float(part.net.mean()), "random_net_median": float(part.net.median()),
                                      "random_net_p05": float(part.net.quantile(.05)), "random_net_p95": float(part.net.quantile(.95)),
                                      "random_trades_median": float(part.trades.median()), "random_zero_fill_ledgers": int((part.trades == 0).sum()),
                                      "actual_percentile": float((part.net < a["net"]).mean() * 100)}
    p = out["null"]["slip1"]["p_one_sided"]
    verdict = decide(actual["long_only_slip1"], p)
    out["verdict"] = {"primary": verdict, "p_one_sided_slip1": p, "consequence": CONSEQUENCE[verdict],
                      "stress_slip3": actual["long_only_slip3"]["fill_status"]}
    return out


def run() -> None:
    digest = frozen_digest()
    if not registered(digest):
        raise SystemExit("Not registered: run --plan first. No bar was opened.")
    if (OUT / "results.json").exists():
        raise SystemExit("Already ran. It is not rerun.")
    started = time.monotonic()
    engine, config, info, minute, frames = load()
    signals = engine.signals(PRODUCT, config, minute, frames, info)
    actual = ledgers(engine, config, info, minute, signals)
    print({k: (v["trades"], round(v["net"], 2)) for k, v in actual.items()}, flush=True)
    eligible = [s for s in signals if s["signal_eligible"] and s["direction"] == 1]
    bars = v1.candidates(minute, frames)
    rows, samples = [], {}
    for slip, count in REPLICATIONS.items():
        rng = np.random.default_rng([SEED, slip])
        for rep in range(count):
            made = v1.random_signals(engine, eligible, bars, "N2", rng)
            trades, *_ = engine.run_config(PRODUCT, config, minute, made, info, slip)
            rows.append({"slip": slip, "replication": rep, **v1.side_summary(trades), "ledger_sha256": base.ledger_hash(trades)})
            if rep < 3:
                samples[f"slip{slip}_{rep}"] = trades
        print(f"slip{slip}", count, "done", round(time.monotonic() - started), "s", flush=True)
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "replications.csv", index=False)
    with (OUT / "ledgers.json").open("x") as handle:
        json.dump({"actual": {k: v["trade_rows"] for k, v in actual.items()}, "random_samples": samples}, handle, default=str)
    results = evaluate(table, actual, digest)
    results["eligible_long_signals"] = len(eligible)
    results["snapshot_sha256"] = sha(OUT / "inputs/ES_earlier.pkl.gz")
    results["elapsed_seconds"] = round(time.monotonic() - started, 1)
    with (OUT / "results.json").open("x") as handle:
        json.dump(results, handle, indent=2)
    print(json.dumps(results["verdict"], indent=2))


def verify() -> None:
    results = json.loads((OUT / "results.json").read_text())
    table = pd.read_csv(OUT / "replications.csv")
    problems = [] if sha(OUT / "inputs/ES_earlier.pkl.gz") == results["snapshot_sha256"] else ["snapshot changed"]
    if frozen_digest() != results["spec_sha256"]:
        problems.append("spec changed")
    engine, config, info, minute, frames = load()
    signals = engine.signals(PRODUCT, config, minute, frames, info)
    actual = ledgers(engine, config, info, minute, signals)
    problems += [f"{k} differs" for k in actual if actual[k]["ledger_sha256"] != results["actual"][k]["ledger_sha256"]]
    eligible = [s for s in signals if s["signal_eligible"] and s["direction"] == 1]
    bars = v1.candidates(minute, frames)
    for slip in REPLICATIONS:
        rng = np.random.default_rng([SEED, slip])
        for rep in range(5):
            made = v1.random_signals(engine, eligible, bars, "N2", rng)
            assert all(s["direction"] == 1 for s in made) and len(made) == len(eligible), "long exposure not matched"
            trades, *_ = engine.run_config(PRODUCT, config, minute, made, info, slip)
            if base.ledger_hash(trades) != table[(table.slip == slip) & (table.replication == rep)].iloc[0].ledger_sha256:
                problems.append(f"slip{slip} replication {rep} differs")
    if evaluate(table, actual, results["spec_sha256"])["verdict"] != results["verdict"]:
        problems.append("verdict does not recompute")
    receipt = {"verification": "PASSED" if not problems else "FAILED", "problems": problems, "checked_at": datetime.now(timezone.utc).isoformat(),
               "files": {name: sha(OUT / name) for name in ("SPEC.json", "replications.csv", "results.json", "ledgers.json", "inputs/ES_earlier.pkl.gz")}}
    (OUT / "verification.json").write_text(json.dumps(receipt, indent=2))
    print(receipt["verification"], problems)


def record() -> None:
    results = json.loads((OUT / "results.json").read_text())
    if json.loads((OUT / "verification.json").read_text())["verification"] != "PASSED":
        raise SystemExit("Not verified: nothing recorded")
    now = datetime.now(timezone.utc).isoformat()
    source = str((OUT / "results.json").relative_to(ROOT))
    outcomes = {"primary": ({**results["verdict"], **results["null"]["slip1"], "slip3": results["null"]["slip3"]}, results["verdict"]["primary"]),
                "secondary": ({k: results["actual"][k] for k in ("unchanged_slip1", "unchanged_slip3")}, "DESCRIPTIVE_ONLY")}
    for role, (outcome, status) in outcomes.items():
        added = registry.record_experiment_outcome(strategy_id=IDS[role], plan_sha256=results["spec_sha256"], outcome=outcome, status=status, source=source, recorded_at=now)
        print(IDS[role], "recorded" if added else "already recorded")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    for flag in ("--freeze", "--plan", "--verify", "--record"):
        group.add_argument(flag, action="store_true")
    args = parser.parse_args()
    freeze() if args.freeze else plan() if args.plan else verify() if args.verify else record() if args.record else run()
