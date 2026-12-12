#!/usr/bin/env python3
"""Structural feasibility of G3-QUIET with GC inputs and MGC execution (GOLD-G3-QUIET-GC-INPUT-PROPOSAL-1).

Computes, for 2018-07-02..2024-10-31, from pre-08:20 inputs, structure and liquidity only:
1. eligible sessions and minute coverage per year for GC and MGC;
2. F1 forecast availability on GC and MGC (frozen coefficients, causal build_row), the first session with 120 earlier
   forecasts, and the number of quiet days per year (aggregate counts; no per-day label is stored);
3. GC vs MGC compatibility of F1 inputs and forecasts on sessions where both exist, and GC features against F1's
   2025 training range;
4. MGC execution coverage on GC-quiet days: MGC session, matching contract month, 08:55-11:30 minutes, volume against the
   frozen 1%-of-prior-5-minutes liquidity cap, and the GC-MGC price basis.
No G3 signal, trade, return or strategy outcome is computed. Writes reports/futures/claude_research/gold_gc_hist_v1/feasibility.json.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.backtest.gold import f1_eval, f1_features as ff, gc_hist as gh, hist_calendar as hc, hist_specs as hs, registry_events as events  # noqa: E402
from src.backtest.gold.session_engine import Market  # noqa: E402

CR = ROOT / "reports/futures/claude_research"
ET = "America/New_York"
MAG = ff.MAGNITUDE_FEATURES


def load(name, table_path):
    adm = events.require("dataset_admission", name)["payload"]
    frame = pd.read_csv(ROOT / adm["snapshot"])
    table = pd.read_csv(table_path)
    return frame, table


def feature_rows(m: Market, eligible: set, coef: dict):
    """build_row for every eligible session in order (as F1CausalProvider), keeping the features. Counts and features only."""
    rows, skipped, covered = {}, {}, []
    ann = hc.announcement_days()
    for s in m.order:
        if s in eligible:
            r, why = ff.build_row(m, s, ann, covered)
            if r is None:
                skipped[s] = why
            else:
                r["log_range"] = float(f1_eval.predict(coef, [r])["mag_model"][0])
                rows[s] = r
        if ff.horizon_stats(m, s) is not None:
            covered.append(s)
    return rows, skipped


def quiet_counts(rows: dict, window=120, pct=100 / 3):
    """Aggregate quiet-day counts per year under the frozen filter rule; returns (first session with history, per-year counts, set)."""
    order = sorted(rows)
    first, per_year, quiet = None, Counter(), set()
    for i, s in enumerate(order):
        if i < window or hs.partition_of(s) != "validation":
            continue
        first = first or s
        q = float(np.percentile([rows[x]["log_range"] for x in order[i - window:i]], pct))
        if rows[s]["log_range"] <= q:
            per_year[s[:4]] += 1
            quiet.add(s)
    return first, dict(sorted(per_year.items())), quiet


def window_stats(frame: pd.DataFrame, a="08:55", b="11:30"):
    et = pd.to_datetime(frame.ts_ns, utc=True).dt.tz_convert(ET)
    mins = et.dt.hour * 60 + et.dt.minute
    lo, hi = int(a[:2]) * 60 + int(a[3:]), int(b[:2]) * 60 + int(b[3:])
    w = frame[(et.dt.strftime("%Y-%m-%d") == frame.session) & (mins >= lo) & (mins < hi)].copy()
    w["m"] = mins[w.index]
    out = {}
    for s, g in w.groupby("session"):
        gaps = np.diff(np.concatenate([[lo - 1], g.m.to_numpy(), [hi]])) - 1
        v5 = g[g.m < 10 * 60 + 30].groupby(g.m // 5).volume.sum()
        out[s] = {"minutes": len(g), "longest_gap": int(gaps.max()), "median_5min_volume": float(v5.median()) if len(v5) else 0.0}
    return out, w.set_index(["session", "m"]).close


def main() -> int:
    events.require("research_decision", gh.PROPOSAL)
    coef = json.loads((CR / "gold_f1_v1/coefficients.json").read_text())
    gcf, gct = load("GOLD-GC-HIST-ADMISSION-v1-history", CR / "gold_gc_hist_v1/admission_sessions_history_v1.csv")
    mgf, mgt = load("GOLD-MGC-HIST-ADMISSION-v2-history", CR / "gold_mgc_hist_v1/admission_sessions_history_v2.csv")
    out = {"proposal": gh.PROPOSAL, "computed": "structure, liquidity, pre-08:20 inputs and forecasts in aggregate; no G3 signal, trade or return"}
    elig = {}
    for name, t in (("GC", gct), ("MGC", mgt)):
        e = t[~t.roll_event & ~t.early_close]
        elig[name] = set(e.session)
        out[f"{name}_sessions"] = {y: {"sessions": int(len(g)), "eligible": int(len(g[~g.roll_event & ~g.early_close])), "median_minutes": float(g.minutes.median()),
                                       "pct_gap_over_5": round(100 * float((g.longest_gap_minutes > 5).mean()), 1)} for y, g in t.groupby(t.session.str[:4])}
    rows, skipped = {}, {}
    for name, f, t in (("GC", gcf, gct), ("MGC", mgf, mgt)):
        m = Market(f, t[["session"]].copy())
        rows[name], skipped[name] = feature_rows(m, elig[name], coef)
        by = {}
        for s in sorted(elig[name]):
            by.setdefault(s[:4], Counter())["forecast" if s in rows[name] else skipped[name].get(s, "?")] += 1
        out[f"{name}_forecast_availability"] = {y: dict(c) for y, c in by.items()}
    first, per_year, quiet = quiet_counts(rows["GC"])
    out["GC_filter"] = {"first_validation_session_with_120_earlier_forecasts": first, "quiet_days_per_year": per_year, "quiet_days_total": len(quiet),
                        "validation_sessions_with_forecast_after_history": sum(1 for s in rows["GC"] if first and s >= first and hs.partition_of(s) == "validation")}
    mfirst, mper, mquiet = quiet_counts(rows["MGC"])
    out["MGC_filter_for_reference"] = {"first": mfirst, "quiet_days_total": len(mquiet)}
    # compatibility
    both = sorted(set(rows["GC"]) & set(rows["MGC"]))
    comp = {"sessions_with_both": len(both)}
    for k in MAG[:-1] + ["log_range", "p0"]:
        g, mm = np.array([rows["GC"][s][k] for s in both]), np.array([rows["MGC"][s][k] for s in both])
        comp[k] = {"pearson": float(np.corrcoef(g, mm)[0, 1]), "spearman": float(pd.Series(g).rank().corr(pd.Series(mm).rank())),
                   "median_abs_diff": float(np.median(np.abs(g - mm))), "median_gc": float(np.median(g)), "median_mgc": float(np.median(mm))}
    comp["ann_equal"] = float(np.mean([rows["GC"][s]["ann"] == rows["MGC"][s]["ann"] for s in both])) if both else None
    if mfirst:
        span = [s for s in both if s >= max(first, mfirst) and hs.partition_of(s) == "validation"]
        comp["quiet_label_agreement"] = {"sessions": len(span), "agree": float(np.mean([(s in quiet) == (s in mquiet) for s in span])) if span else None}
    dev = json.loads((CR / "gold_f1_v1/development_rows.json").read_text())["rows"]
    rng = {k: (min(r[k] for r in dev), max(r[k] for r in dev)) for k in MAG[:-1]}
    comp["gc_outside_f1_training_range"] = {k: float(np.mean([not (rng[k][0] <= rows["GC"][s][k] <= rng[k][1]) for s in rows["GC"]])) for k in rng}
    comp["f1_training_range"] = rng
    out["compatibility"] = comp
    # MGC execution coverage on GC-quiet days
    mw, mclose = window_stats(mgf)
    gw, gclose = window_stats(gcf)
    gfront, mfront = gct.set_index("session").contract, mgt.set_index("session").contract
    ex = {}
    for s in sorted(quiet):
        y = s[:4]
        e = ex.setdefault(y, Counter())
        e["gc_quiet_days"] += 1
        if s not in mfront.index:
            e["no_mgc_session"] += 1
            continue
        if mfront[s][3:] != gfront[s][2:]:
            e["different_contract_month"] += 1
        w = mw.get(s)
        if w is None:
            e["no_mgc_window_minutes"] += 1
            continue
        full = w["minutes"] >= 0.98 * 155 and w["longest_gap"] <= 5
        e["mgc_window_ok"] += full
        e["mgc_5min_vol_ge_100"] += w["median_5min_volume"] >= 100
        e["mgc_5min_vol_ge_300"] += w["median_5min_volume"] >= 300
        e["mgc_window_ok_and_vol_ge_300"] += full and w["median_5min_volume"] >= 300
    out["mgc_execution_on_gc_quiet_days"] = {y: dict(c) for y, c in ex.items()}
    j = pd.concat([gclose.rename("gc"), mclose.rename("mgc")], axis=1, join="inner")
    j = j[j.index.get_level_values(0).isin(quiet)]
    basis = (j.gc - j.mgc).abs() / 0.1
    out["gc_mgc_basis_ticks_on_quiet_days"] = {"minutes": int(len(basis)), "median": float(basis.median()) if len(basis) else None,
                                               "p95": float(basis.quantile(0.95)) if len(basis) else None, "share_within_2_ticks": float((basis <= 2).mean()) if len(basis) else None}
    (CR / "gold_gc_hist_v1/feasibility.json").write_text(json.dumps(out, indent=1, default=str) + "\n")
    print(json.dumps(out, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
