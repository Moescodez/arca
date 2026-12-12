"""M3 discovery addendum: do the survey's behaviours survive without April 2025, and are they tradeable after costs?

Same discovery half and markets as market_behaviour_survey_v1, read through its loaders. Registered before it ran.
The survey showed large-gap fades come mostly from April 2025, so every figure here is reported with and without it.
Descriptive only: about 50 more statistics on the same sessions, so it generates hypotheses and supports none.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_market_behaviour_robustness.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_market_behaviour_robustness.py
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

import run_market_behaviour_survey as survey  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/market_behaviour_survey_v1/robustness"
STRATEGY_ID = "ARCA-M3-BEHAVIOUR-SURVEY-ROBUSTNESS-v1"
MARKS = list(range(59, 359, 30))  # bar indexes closing 10:30, 11:00, ... 15:00 ET
HYPOTHESIS = "Descriptive addendum on the survey's discovery half: April 2025 dependence, 30-minute reversal and VWAP-deviation reversion net of costs."


def spec() -> dict:
    return {"study": "market_behaviour_survey_v1/robustness", "parent_spec_sha256": survey.sha(survey.OUT / "SPEC.json"), "purpose": HYPOTHESIS,
            "sessions": f"discovery half only, to {survey.LAST_DISCOVERY}; every figure with and without 2025-04",
            "measures": {"variance_ratio_by_month": "VR of 5-minute returns at 30 minutes, per month",
                         "fade_30m": "at each half-hour mark 10:30 to 15:00, the next 30-minute return against the sign of the last 30-minute return, net of one round trip",
                         "vwap_reversion": "at the same marks, z = (close - session VWAP) / prior-session ATR14; next 30-minute return toward VWAP by |z| bucket, net of one round trip",
                         "late_reversal": "prior close to 10:00 return against 15:30 to 16:00 return, net of one round trip"},
            "clustering": "means are averaged across markets per session day before the day-clustered t"}


def plan() -> None:
    OUT.mkdir(parents=False, exist_ok=False)
    with (OUT / "SPEC.json").open("x") as handle:
        json.dump(spec(), handle, indent=2)
    digest = survey.sha(OUT / "SPEC.json")
    added = registry.register_experiment(hypothesis=HYPOTHESIS, strategy_id=STRATEGY_ID, spec_sha256=digest, parameters={"plan_sha256": digest, "kind": "descriptive_survey"},
                                         instrument=",".join([*survey.FUTURES, *survey.STOCKS]), timeframe="1m", partition=f"development discovery half, to {survey.LAST_DISCOVERY}",
                                         status="REGISTERED_BEFORE_COMPUTATION", timestamp=datetime.now(timezone.utc).isoformat(), source=str((OUT / "SPEC.json").relative_to(ROOT)))
    print(STRATEGY_ID, "registered" if added else "already registered", digest)


def rows(market: str) -> pd.DataFrame:
    frame, scheduled, cost, _ = survey.load(market)
    s = survey.sessions(frame, scheduled, cost).set_index("day")
    out = []
    for day, g in frame.groupby("session_end_date", sort=True):
        atr, prev = s.at[day, "atr14"], s.at[day, "prev_close"]
        if not np.isfinite(atr):
            continue
        c, v = g.close.to_numpy(), g.volume.to_numpy()
        typical = (g.high.to_numpy() + g.low.to_numpy() + c) / 3
        vwap = np.cumsum(typical * v) / np.maximum(np.cumsum(v), 1e-9)
        rt = s.at[day, "cost"]
        for i in MARKS:
            nxt, last = c[i + 30] - c[i], c[i] - c[i - 30]
            z = (c[i] - vwap[i]) / atr
            out.append({"market": market, "day": day, "kind": "mark", "fade_bps": (-np.sign(last) * nxt - rt) / c[i] * 1e4,
                        "z": z, "revert_bps": (-np.sign(c[i] - vwap[i]) * nxt - rt) / c[i] * 1e4})
        if np.isfinite(prev):
            r1 = np.log(c[29] / prev)
            out.append({"market": market, "day": day, "kind": "late", "late_bps": (-np.sign(r1) * (c[-1] - c[359]) - rt) / c[359] * 1e4})
    del frame
    return pd.DataFrame(out), s


def clustered(frame: pd.DataFrame, column: str) -> dict:
    d = frame.groupby("day")[column].mean().dropna()
    return {"days": len(d), "observations": int(frame[column].notna().sum()), "mean_bps": float(d.mean()), "t_day_clustered": float(d.mean() / (d.std() / np.sqrt(len(d)))) if len(d) > 2 else None}


def run() -> None:
    digest = survey.sha(OUT / "SPEC.json")
    if json.loads((OUT / "SPEC.json").read_text()) != json.loads(json.dumps(spec())):
        raise SystemExit("Code no longer matches SPEC.json: stop")
    if not any(r.get("strategy_id") == STRATEGY_ID and r.get("spec_sha256") == digest for r in registry.read_registry()):
        raise SystemExit("Not registered: run --plan first")
    if (OUT / "results.json").exists():
        raise SystemExit("Already ran. It is not rerun.")
    parts, vr = [], {}
    for market in [*survey.FUTURES, *survey.STOCKS]:
        r, s = rows(market)
        parts.append(r)
        s = s.reset_index()
        s["month"] = s.day.str[:7]
        vr[market] = {m: float(g.r30_var.mean() / (6 * g.r5_var.mean())) for m, g in s.groupby("month")}
        print(market, len(r), flush=True)
    data = pd.concat(parts)
    data.to_csv(OUT / "observations.csv", index=False)
    results = {"spec_sha256": digest, "variance_ratio_by_month": vr, "pooled": {}, "by_market": {}}
    for label, subset in (("all", data), ("ex_2025_04", data[~data.day.str.startswith("2025-04")])):
        marks, late = subset[subset.kind == "mark"], subset[subset.kind == "late"]
        buckets = pd.cut(marks.z.abs(), [0, .25, .5, 1, 10], labels=["<0.25", "0.25-0.5", "0.5-1", ">1"], include_lowest=True)
        results["pooled"][label] = {"fade_30m": clustered(marks, "fade_bps"), "late_reversal": clustered(late, "late_bps"),
                                    "vwap_reversion_by_z": {str(b): clustered(marks[buckets == b], "revert_bps") for b in buckets.cat.categories}}
        results["by_market"][label] = {m: {"fade_30m_bps": float(g[g.kind == "mark"].fade_bps.mean()), "late_reversal_bps": float(g[g.kind == "late"].late_bps.mean()),
                                           "vwap_revert_z_over_0.5_bps": float(g[(g.kind == "mark") & (g.z.abs() > .5)].revert_bps.mean()),
                                           "vwap_z_over_0.5_count": int(((g.kind == "mark") & (g.z.abs() > .5)).sum())} for m, g in subset.groupby("market")}
    with (OUT / "results.json").open("x") as handle:
        json.dump(results, handle, indent=2)
    print(json.dumps(results["pooled"], indent=1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    plan() if args.plan else run()
