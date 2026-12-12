#!/usr/bin/env python3
"""Event-study engine demonstration on ALREADY-CONSUMED research (owner request 2026-11-18, research priority 1).
Not a trial: stage 3 already read these outcomes (spec d590af38..., development 2025-03-17..2026-01-02). It shows what
the engine reports and refuses on real saved events. No price data is read; inputs are the saved stage-3 candlestick
events and labels and the step-7 reconstructed control rows. Writes only reports/research/event_study_demo_v1/.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/event_study_demo_stage3.py
"""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research.event_study import engine, spec as S  # noqa: E402
from src.research.event_study.outcomes import from_stage234_label  # noqa: E402

BASE = ROOT / "reports/futures/advanced_price_action"
OUT = ROOT / "reports/research/event_study_demo_v1"


def jl(p):
    with gzip.open(p, "rt") as h:
        return [json.loads(x) for x in h if x.strip()]


def main():
    raw = jl(BASE / "f_candlesticks/v1/events.jsonl.gz")
    events = pd.DataFrame([{"event_id": e["event_id"], "instrument": e["instrument"], "session": e["evidence"]["session_end_date"],
                            "available_at": e["available_at"], "direction": e["direction"]} for e in raw])
    feats = []
    for e in raw:
        ev, t = e["evidence"], e["available_at"]
        feats.append({"event_id": e["event_id"], "feature": "volume_state", "value": ev["volume_state"], "feature_available_at": t})
        feats.append({"event_id": e["event_id"], "feature": "with_prior_trend",
                      "value": int((e["direction"], ev["prior_trend"]) in {("BULLISH", "BULLISH"), ("BEARISH", "BEARISH")}), "feature_available_at": t})
        if ev.get("relative_volume") is not None:
            feats.append({"event_id": e["event_id"], "feature": "relative_volume", "value": float(ev["relative_volume"]), "feature_available_at": t})
    features = pd.DataFrame(feats)
    labels = pd.DataFrame([from_stage234_label(l) for l in jl(BASE / "f_candlesticks/v1/outcome_labels.jsonl.gz")])

    # B1 controls from step 7. Strict causal rule: a control may use its event's direction only if it lies AFTER the event's
    # session; earlier-session controls become NO_CANDIDATE (a date rule, decided before any control outcome is read).
    c = pd.read_csv(BASE / "stage3_controls_reconstruction_v1/control_rows.csv.gz")
    c = c[c.study == "candles"]
    ev_at = dict(zip(events.event_id, events.available_at))
    ev_sess = dict(zip(events.event_id, events.session))
    rows = []
    for eid in events.event_id:
        r = c[c.event_id == eid]
        if r.empty or r.iloc[0].status != "MATCHED" or str(r.iloc[0].session) <= str(ev_sess[eid]):
            rows.append({"event_id": eid, "status": "NO_CANDIDATE", "session": None, "control_time": ev_at[eid],
                         "direction_known_at": ev_at[eid], "selection_known_at": ev_at[eid], "outcome_class": None})
        else:
            r = r.iloc[0]
            ct = f"{r.session}T{ev_at[eid][11:]}"
            rows.append({"event_id": eid, "status": "MATCHED", "session": str(r.session), "control_time": ct,
                         "direction_known_at": ev_at[eid], "selection_known_at": ct,
                         "outcome_class": "FAVORABLE_FIRST" if r.directional_success == 1 else "ADVERSE_FIRST"})
    controls = pd.DataFrame(rows)

    spec = {"study": "event-study-demo-stage3-candles-v1", "events_sha256": S.table_sha(events), "features_sha256": S.table_sha(features),
            "conditions": [{"name": "elevated_or_exceptional_volume", "feature": "volume_state", "op": "in", "value": ["ELEVATED_VOLUME", "EXCEPTIONAL_VOLUME"]},
                           {"name": "with_prior_trend", "feature": "with_prior_trend", "op": "==", "value": 1},
                           {"name": "relative_volume_top_tercile_causal", "feature": "relative_volume", "op": "causal_quantile_bin",
                            "quantile_range": [2 / 3, 1.0], "min_history": 30}],
            "outcome": "stage234 v1 continuation within the frozen horizon (ambiguity not separable)", "alpha": 0.05,
            "registration_ref": "DEMONSTRATION ONLY on consumed stage-3 outcomes (spec d590af383dff...); not a trial; no claim",
            "partition": "consumed development 2025-03-17..2026-01-02 (RTY, M2K; 5m and 15m candlestick events)"}
    OUT.mkdir(parents=True, exist_ok=True)
    ledger = OUT / "spec_ledger.jsonl"
    if ledger.exists():
        ledger.unlink()        # demonstration ledger only; the run is reproducible from saved inputs
    token = S.freeze(spec, ledger)
    rep = engine.run(spec, token, ledger, events, features, labels, controls=controls, out_dir=OUT)
    q4 = [{k: r.get(k) for k in ("condition", "metric", "baseline", "event_count", "baseline_count", "difference", "cluster_bootstrap_ci95",
                                  "bootstrap_sign_p", "holm_adjusted_p", "minimum_sample_met", "control_coverage")} for r in rep["Q4_comparisons"]]
    print(json.dumps({"Q1": rep["Q1_event_rate"], "ALL": rep["Q2_Q3_cells"]["ALL"], "dependence_ALL": rep["Q3_distributions"]["ALL"].get("dependence"),
                      "Q4": q4, "B2_sign_flip": rep.get("B2_sign_flip"), "family_size": rep["family_size"], "Q5": rep["Q5_net_expectancy"],
                      "footer": rep["footer"]}, indent=1, default=str))


if __name__ == "__main__":
    main()
