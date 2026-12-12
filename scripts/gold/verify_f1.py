#!/usr/bin/env python3
"""Independent check of F1. A separate pandas implementation recomputes every validation target and the key
features from the raw snapshots, then predictions from the frozen coefficients, the losses, DM tests and Holm.
It also checks the causality stamps, the freeze hashes, the absence of holdout bars, and the registry verdicts.

    .venv/bin/python scripts/gold/verify_f1.py
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as registry  # noqa: E402

CR = ROOT / "reports/futures/claude_research"
OUT = CR / "gold_f1_v1"
ET = "America/New_York"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main() -> int:
    fails = []
    freeze = json.loads((OUT / "freeze.json").read_text())
    if sha(OUT / "freeze.json") != (OUT / "freeze.sha256").read_text().strip() or sha(OUT / "coefficients.json") != freeze["coefficients_sha256"]:
        fails.append("freeze hash")
    # Coefficients were frozen before any validation bar existed.
    first_bar_file = min(p.stat().st_mtime for p in (ROOT / "data/futures/gold_mgc_v1/validation/raw").glob("*/page_*.json.gz"))
    if (OUT / "coefficients.json").stat().st_mtime >= first_bar_file:
        fails.append("coefficients written after validation bars")
    raw_sessions = {r["session_end_date"] for p in (ROOT / "data/futures/gold_mgc_v1/validation/raw").glob("*/page_*.json.gz")
                    for r in json.load(gzip.open(p, "rt"))["results"]}
    if max(raw_sessions) > "2026-06-30" or min(raw_sessions) < "2026-01-02":
        fails.append("validation raw outside its partition")
    v = json.loads((CR / "gold_mgc_validation_v1/admission.json").read_text())
    f = pd.read_csv(ROOT / v["snapshot"])
    f["et"] = pd.to_datetime(f.ts_ns, utc=True).dt.tz_convert(ET)
    saved = json.loads((OUT / "validation_predictions.json").read_text())
    rows, preds = saved["rows"], saved["predictions"]
    coef = json.loads((OUT / "coefficients.json").read_text())
    for r in rows:
        g = f[f.session == r["session"]]
        T = pd.Timestamp(f"{r['session']} 08:20", tz=ET)
        E = pd.Timestamp(f"{r['session']} 13:30", tz=ET)
        if r["max_input_ts_ns"] >= T.value:
            fails.append(("causality", r["session"]))
        pre, hz = g[g.et < T], g[(g.et >= T) & (g.et < E)]
        p0 = float(pre.close.iloc[-1])
        y_mag = math.log((hz.high.max() - hz.low.min()) / p0)
        y_dir = int(float(hz.close.iloc[-1]) > p0)
        on = pre[pre.et >= pd.Timestamp(f"{(pd.Timestamp(r['session']) - pd.Timedelta(days=1)).date()} 18:00", tz=ET)]
        checks = {"p0": (p0, r["p0"]), "y_mag": (y_mag, r["y_mag"]), "y_dir": (y_dir, r["y_dir"]),
                  "f1": (math.log(p0 / float(on.open.iloc[0])), r["f1_overnight_return"]),
                  "hon": (math.log((on.high.max() - on.low.min()) / p0), r["hon"])}
        for k, (a, b) in checks.items():
            if abs(a - b) > 1e-9:
                fails.append((k, r["session"]))
        ann = r["session"] in set(json.loads(json.dumps(__import__("src.backtest.gold.f1_spec", fromlist=["x"]).ANNOUNCEMENT_DAYS)))
        if int(ann) != r["ann"]:
            fails.append(("ann", r["session"]))
    # Recompute predictions and losses independently of f1_eval.
    X = np.array([[r[k] for k in ("f1_overnight_return", "f2_london_return", "f3_prior_window_return", "f4_atr_ratio", "f5_overnight_range_atr", "f6_prior_window_range_atr")] for r in rows])
    Z = (X - np.array(coef["dir_mean"])) / np.array(coef["dir_sd"])
    p = 1 / (1 + np.exp(-(Z @ np.array(coef["dir_coef"]) + coef["dir_intercept"])))
    H = np.column_stack([np.ones(len(rows))] + [[r[k] for r in rows] for k in ("h1", "h5", "h20", "hon", "ann")])
    mag = H @ np.array(coef["mag_beta"])
    if not np.allclose(p, preds["p_model"]) or not np.allclose(mag, preds["mag_model"]):
        fails.append("predictions")
    y = np.array([r["y_mag"] for r in rows])
    base = {"M1": np.full(len(rows), coef["m1_mean"]), "M2": np.array([r["h1"] for r in rows]), "M3": np.log(X[:, 3]) + coef["m3_c"]}
    ps = {}
    for b, bp in base.items():
        dlt = (bp - y) ** 2 - (mag - y) ** 2
        x = dlt - dlt.mean(); n = len(x)
        var = (x @ x / n + sum(2 * (1 - k / 6) * (x[k:] @ x[:-k]) / n for k in range(1, 6))) / n
        ps[b] = 1 - norm.cdf(dlt.mean() / math.sqrt(var))
    order = sorted(ps, key=ps.get)
    holm, run = {}, 0.0
    for i, b in enumerate(order):
        run = max(run, min(1.0, ps[b] * (3 - i))); holm[b] = run
    res = json.loads((OUT / "validation_results.json").read_text())
    if any(abs(holm[b] - res["magnitude"]["holm"][b]) > 1e-9 for b in holm):
        fails.append("magnitude holm")
    verdict = "MAGNITUDE_SKILL_DEMONSTRATED" if all(v < 0.05 for v in holm.values()) and 1 - ((mag - y) ** 2).sum() / ((base["M1"] - y) ** 2).sum() > 0 else "MAGNITUDE_SKILL_NOT_DEMONSTRATED"
    if verdict != res["magnitude"]["verdict"]:
        fails.append("magnitude verdict")
    outs = {r["strategy_id"]: r["outcome"]["verdict"] for r in registry.read_registry() if r["event_type"] == "experiment_outcome" and r.get("strategy_id", "").startswith("TF-GOLD-F1")}
    if outs.get("TF-GOLD-F1-MAGNITUDE-v1") != res["magnitude"]["verdict"] or outs.get("TF-GOLD-F1-DIRECTION-v1") != res["direction"]["verdict"]:
        fails.append("registry verdicts")
    report = {"verified": not fails, "rows_checked": len(rows), "holm_recomputed": holm, "magnitude_verdict_recomputed": verdict, "failures": fails[:20]}
    (OUT / "verification.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(json.dumps(report, indent=1, default=str))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
