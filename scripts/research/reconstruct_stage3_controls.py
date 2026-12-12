#!/usr/bin/env python3
"""Validation step 7 (owner approved 2026-11-18: "narrowly scoped access to already-consumed, licensed development price data
to reconstruct the missing Stage-3 control comparisons"). Reproduction only: no new trial, no registry write, saved outcomes
untouched.

Reads ONLY the cached stage-2/3 feature checkpoints (RTY, M2K; 5m and 15m), whose metadata and rows are checked to lie inside
the consumed development partition 2025-03-17..2026-01-02 and outside every protected window; the mixed-partition raw file
is never opened. Re-detects events with the frozen stage-3 detectors (must equal the saved event ids), rebuilds the controls
with the frozen `_control` rule, and compares every column of matched_comparisons.csv. Writes the reconstructed control rows
and the comparison to reports/futures/advanced_price_action/stage3_controls_reconstruction_v1/.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/reconstruct_stage3_controls.py
"""
from __future__ import annotations

import gzip
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.data_acquisition import protected  # noqa: E402
from src.research.advanced_price_action import stage3_patterns as S3  # noqa: E402
from src.research.advanced_price_action.stage234_common import CHECKPOINT_ROOT, apply_holm  # noqa: E402
from src.research.advanced_price_action.stage234_spec import build_stage234_spec  # noqa: E402

BASE = ROOT / "reports/futures/advanced_price_action"
OUT = BASE / "stage3_controls_reconstruction_v1"
PARTITION = (date(2025, 3, 17), date(2026, 1, 2))


def frame(product: str, minutes: int, spec_sha: str) -> pd.DataFrame:
    meta = json.loads((CHECKPOINT_ROOT / f"{product}_{minutes}m_features_v1.json").read_text())
    if meta["spec_sha256"] != spec_sha:
        raise SystemExit(f"{product} {minutes}m checkpoint spec differs; refusing")
    f = pd.read_pickle(CHECKPOINT_ROOT / f"{product}_{minutes}m_features_v1.pkl.gz", compression="gzip")
    days = pd.to_datetime(f.session_end_date.astype(str)).dt.date
    lo, hi = days.min(), days.max()
    if lo < PARTITION[0] or hi > PARTITION[1]:
        raise SystemExit(f"{product} {minutes}m rows {lo}..{hi} leave the consumed development partition; refusing")
    protected.assert_permitted(product, lo, hi)
    return f


def jsonl(p: Path) -> list[dict]:
    with gzip.open(p, "rt") as h:
        return [json.loads(x) for x in h if x.strip()]


def main():
    spec = build_stage234_spec()
    controls_out, results = [], {}
    for kind, root in (("candles", BASE / "f_candlesticks/v1"), ("charts", BASE / "g_chart_patterns/v1")):
        saved_ids = [e["event_id"] for e in jsonl(root / "events.jsonl.gz")]
        events, comps = [], []
        for product in spec["products"]:
            tfs = spec["stage3"]["timeframes_minutes"] if kind == "candles" else [5]
            for tf in tfs:
                f = frame(product, tf, spec["spec_sha256"])
                ev, lab = S3.detect_candles(f, product, tf, spec) if kind == "candles" else S3.detect_charts(f, product, spec)
                patterns = spec["stage3"]["candle_patterns"] if kind == "candles" else spec["stage3"]["chart_patterns"]
                horizon = spec["stage3"]["outcome_horizon_bars"][str(tf)]
                _, c = S3.summarize(f, ev, lab, patterns, product, tf, horizon)
                events.extend(ev)
                comps.extend(c)
                # the control rows themselves (never saved by stage 3): same frozen rule, recorded per event
                ff = f.copy()
                ff["_prior_trend_control"] = ff.groupby(["selected_contract", "session_end_date"], sort=False).trend_state.shift(1)
                occupied = {int(e.evidence["bar_index"]) for e in ev}
                labels = {l.event_id: l for l in lab}
                for e in ev:
                    l = labels[e.event_id]
                    if l.censored or l.continuation_success is None:
                        continue
                    ctl = S3._control(ff, e, occupied, horizon)
                    controls_out.append({"study": kind, "instrument": product, "timeframe": f"{tf}m", "pattern": e.evidence["pattern"],
                                         "event_id": e.event_id, "status": "MATCHED" if ctl else "NO_CONTROL", **(ctl or {})})
                del f, ff
        apply_holm(comps)
        rebuilt = pd.DataFrame(comps)
        saved = pd.read_csv(root / "matched_comparisons.csv")
        rebuilt_cmp = rebuilt.copy()
        rebuilt_cmp["cluster_bootstrap_ci95"] = rebuilt_cmp.cluster_bootstrap_ci95.map(lambda v: str(list(v)) if isinstance(v, (list, tuple)) else str(v))
        saved_cmp = saved.copy()
        saved_cmp["cluster_bootstrap_ci95"] = saved_cmp.cluster_bootstrap_ci95.map(lambda v: str(json.loads(v)) if isinstance(v, str) and v.startswith("[") else str(v))
        cols = list(saved.columns)
        diffs = {}
        for col in cols:
            a, b = saved_cmp[col].astype(str).tolist(), rebuilt_cmp[col].astype(str).tolist()
            bad = [i for i, (x, y) in enumerate(zip(a, b)) if x != y and not (x in ("nan", "None") and y in ("nan", "None"))]
            if bad:
                diffs[col] = {"rows": len(bad), "first": {"row": bad[0], "saved": a[bad[0]], "rebuilt": b[bad[0]]}}
        results[kind] = {"saved_rows": len(saved), "rebuilt_rows": len(rebuilt),
                         "event_ids_identical": [e.event_id for e in events] == saved_ids,
                         "columns_compared": cols, "columns_with_differences": diffs, "exact": not diffs and len(saved) == len(rebuilt)}
        OUT.mkdir(parents=True, exist_ok=True)
        rebuilt.to_csv(OUT / f"{kind}_matched_comparisons_rebuilt.csv", index=False)
    pd.DataFrame(controls_out).to_csv(OUT / "control_rows.csv.gz", index=False, compression="gzip")
    rep = {"kind": "STAGE3_CONTROL_RECONSTRUCTION", "approval": "owner 2026-11-18, validation step 7", "partition": [str(x) for x in PARTITION],
           "data_read": "stage-2/3 feature checkpoints only (RTY, M2K; 5m, 15m)", "new_trials": 0, "registry_writes": 0,
           "saved_outputs_modified": False, "results": results,
           "control_rows": {"total": len(controls_out), "matched": sum(r["status"] == "MATCHED" for r in controls_out)},
           "generated_at": datetime.now(timezone.utc).isoformat()}
    (OUT / "reconstruction.json").write_text(json.dumps(rep, indent=1, default=str))
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "columns_compared"} for k, v in results.items()}, indent=1, default=str))
    print(rep["control_rows"])


if __name__ == "__main__":
    main()
