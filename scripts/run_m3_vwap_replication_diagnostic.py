"""Post hoc diagnostic for TF-M3-VWAP-STRETCH-v1: did the survey's VWAP behaviour itself recur in the pilot windows?

The pilot found no supported edge. This asks the survey's exact descriptive question on the pilot's own bars: at each
half-hour mark from 10:30 to 15:00, the next 30-minute return toward VWAP, net of one round trip, by |z| bucket.
It separates "the behaviour vanished" from "the bracket rule could not capture it". Registered before it ran,
descriptive only, and it changes nothing about the pilot's verdict.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_m3_vwap_replication_diagnostic.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_m3_vwap_replication_diagnostic.py
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_m3_vwap_stretch_pilot as pilot  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = pilot.OUT / "replication_diagnostic"
STRATEGY_ID = "ARCA-M3-VWAP-BEHAVIOUR-REPLICATION-DIAGNOSTIC-v1"
COST = {"MES": 2 * (.25 + 1.22 / 5)}  # points per round trip; stocks use 2 x ($0.01 + $0.01)
HYPOTHESIS = "Post hoc descriptive: the survey's next-30-minute VWAP reversion by |z| bucket, recomputed on the pilot's evaluation sessions."


def spec() -> dict:
    return {"study": "m3_vwap_stretch_pilot_v1/replication_diagnostic", "pilot_spec_sha256": pilot.sha(pilot.OUT / "SPEC.json"), "purpose": HYPOTHESIS,
            "measure": "same as market_behaviour_survey_v1/robustness vwap_reversion: z = (close - VWAP) / prior ATR14 at marks 10:30 to 15:00; next 30-minute move toward VWAP minus one round trip, in bps",
            "sessions": "the pilot's evaluation sessions in windows H and E, all six markets", "status": "post hoc, after the pilot verdict; descriptive only"}


def plan() -> None:
    OUT.mkdir(parents=False, exist_ok=False)
    with (OUT / "SPEC.json").open("x") as handle:
        json.dump(spec(), handle, indent=2)
    digest = pilot.sha(OUT / "SPEC.json")
    added = registry.register_experiment(hypothesis=HYPOTHESIS, strategy_id=STRATEGY_ID, spec_sha256=digest, parameters={"plan_sha256": digest, "kind": "post_hoc_descriptive"},
                                         instrument=",".join(pilot.MARKETS), timeframe="1m", partition="pilot windows H and E, already consumed by the pilot",
                                         status="REGISTERED_BEFORE_COMPUTATION", timestamp=datetime.now(timezone.utc).isoformat(), source=str((OUT / "SPEC.json").relative_to(ROOT)))
    print(STRATEGY_ID, "registered" if added else "already registered", digest)


def observations(market: str, window: str) -> list[dict]:
    frame, info, _, _ = pilot.load(market, window)
    daily = frame.groupby("session_end_date", sort=True).agg(high=("high", "max"), low=("low", "min"), close=("close", "last"), contract=("selected_contract", "first"))
    same = daily.contract.eq(daily.contract.shift())
    tr = np.where(same, np.maximum(daily.high - daily.low, np.maximum((daily.high - daily.close.shift()).abs(), (daily.low - daily.close.shift()).abs())), daily.high - daily.low)
    atr = pd.Series(tr, index=daily.index).rolling(pilot.ATR_N).mean().shift()
    rows, evaluation = [], set(info["evaluation_sessions"])
    for day, g in frame.groupby("session_end_date", sort=True):
        if day not in evaluation or not np.isfinite(atr[day]):
            continue
        c, v = g.close.to_numpy(), g.volume.to_numpy()
        vwap = np.cumsum((g.high.to_numpy() + g.low.to_numpy() + c) / 3 * v) / np.maximum(np.cumsum(v), 1e-9)
        cost = COST.get(market, 2 * (.01 + .01))
        for i in range(59, 359, 30):
            z = (c[i] - vwap[i]) / atr[day]
            rows.append({"market": market, "window": window, "day": day, "z": z, "revert_bps": (-np.sign(c[i] - vwap[i]) * (c[i + 30] - c[i]) - cost) / c[i] * 1e4})
    return rows


def run() -> None:
    digest = pilot.sha(OUT / "SPEC.json")
    if json.loads((OUT / "SPEC.json").read_text()) != json.loads(json.dumps(spec())):
        raise SystemExit("Code no longer matches SPEC.json: stop")
    if not any(r.get("strategy_id") == STRATEGY_ID and r.get("spec_sha256") == digest for r in registry.read_registry()):
        raise SystemExit("Not registered: run --plan first")
    if (OUT / "results.json").exists():
        raise SystemExit("Already ran. It is not rerun.")
    data = pd.DataFrame([row for m in pilot.MARKETS for w in ("H", "E") for row in observations(m, w)])
    data.to_csv(OUT / "observations.csv", index=False)
    buckets = pd.cut(data.z.abs(), [0, .25, .5, 1, 10], labels=["<0.25", "0.25-0.5", "0.5-1", ">1"], include_lowest=True)
    out = {"spec_sha256": digest, "pooled": {}, "by_market_z_over_0.5": {}}
    for b in buckets.cat.categories:
        d = data[buckets == b].groupby("day").revert_bps.mean()
        out["pooled"][str(b)] = {"observations": int((buckets == b).sum()), "days": len(d), "mean_bps": float(d.mean()), "t_day_clustered": float(d.mean() / (d.std() / np.sqrt(len(d)))) if len(d) > 2 else None}
    for (m, w), g in data[data.z.abs() > .5].groupby(["market", "window"]):
        out["by_market_z_over_0.5"][f"{m}_{w}"] = {"observations": len(g), "mean_bps": float(g.revert_bps.mean())}
    with (OUT / "results.json").open("x") as handle:
        json.dump(out, handle, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    plan() if args.plan else run()
