#!/usr/bin/env python3
"""Validation step 6 (owner approved 2026-11-18): causal direction-only baselines for the D1 discovery trials and the
H5-NQ validation, beside the original figures (which are preserved, not overwritten). Read-only over saved exports;
writes only reports/research/direction_baseline_v1/.

    .venv/bin/python scripts/research/direction_baseline_report.py
    .venv/bin/python scripts/research/direction_baseline_report.py --closes NQ=path/NQ1_daily.csv --closes GC=path/GC1_daily.csv

The actual-path baseline needs the back-adjusted daily closes the study used (TradingView NQ1! and GC1!, daily, back-
adjusted, exported by the owner: columns time and close). Without them it is reported as pending. Every window used is
outside every protected window (NQ 1999-07..2022-10; GC 1990..2007); the script refuses closes inside a protected window.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/research"))
sys.path.insert(0, str(ROOT / "scripts/tradingview"))
from src.data_acquisition import protected  # noqa: E402
from src.research import direction_baseline as DB  # noqa: E402

R = ROOT / "reports/research"
OUT = R / "direction_baseline_v1"
TRIALS = [("D1 disc NQ", "d1_longer_horizon_v1/export_NQ-D1-DISC.csv", ("19990701", "20121228"), "NQ", ("H4N20", "H4N55", "H5", "H6")),
          ("D1 disc GC", "d1_longer_horizon_v1/export_GC-D1-DISC.csv", ("19900101", "20071228"), "GC", ("H4N20", "H4N55", "H5")),
          ("D1 VALIDATION NQ", "d1_h5_validation_v1/export_NQ-D1-H5-VAL.csv", ("20130102", "20221028"), "NQ", ("H5",))]


def _dc_rows(path: Path):
    """Rows from an owner export of tradingview/pine/arca_d1_daily_closes_v1.pine: 'Signal' cells 'DC|MKT|yyyymmdd:close;...'."""
    out = {}
    with open(path, newline="", encoding="utf-8-sig") as h:
        for r in csv.DictReader(h):
            sig = r.get("Signal") or ""
            if sig.startswith("DC|"):
                for item in sig.split("|", 2)[2].split(";"):
                    if ":" in item:
                        d, c = item.split(":")
                        out[d] = float(c.replace(",", ""))
    return sorted(out.items())


def load_closes(path: Path, market: str, window: tuple[str, str]):
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as h:
        is_dc = "Signal" in (h.readline() or "")
    if is_dc:
        rows = _dc_rows(path)
    else:
      with open(path, newline="") as h:
        for r in csv.DictReader(h):
            t = str(r.get("time") or r.get("date") or r.get("Date"))
            d = (datetime.fromtimestamp(int(t), timezone.utc).date() if t.isdigit() else date.fromisoformat(t[:10]))
            rows.append((d.strftime("%Y%m%d"), float(r.get("close") or r.get("Close"))))
    rows.sort()
    if not rows:
        raise SystemExit(f"no closes parsed from {path}")
    # refuse the whole file if ANY row is protected (a file containing protected bars must not be used at all)
    protected.assert_permitted(market, date.fromisoformat(f"{rows[0][0][:4]}-{rows[0][0][4:6]}-{rows[0][0][6:]}"),
                               date.fromisoformat(f"{rows[-1][0][:4]}-{rows[-1][0][4:6]}-{rows[-1][0][6:]}"))
    lo, hi = window
    # allow a short tail after the window for holds that end after it, but never into a protected window
    rows = [x for x in rows if lo <= x[0] <= str(int(hi[:4]) + 1) + hi[4:]]
    protected.assert_permitted(market, date.fromisoformat(f"{rows[0][0][:4]}-{rows[0][0][4:6]}-{rows[0][0][6:]}"),
                               date.fromisoformat(f"{rows[-1][0][:4]}-{rows[-1][0][4:6]}-{rows[-1][0][6:]}"))
    return [d for d, _ in rows], [c for _, c in rows]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--closes", action="append", default=[], help="MARKET=path to an owner-exported daily CSV")
    a = ap.parse_args()
    closes_path = dict(x.split("=", 1) for x in a.closes)
    import d1_longer_horizon_v1 as D
    orig = json.loads((R / "attribution_v1/attribution.json").read_text())["rows"]
    out, sources = {}, {}
    # earlier years are causal information wherever they were recorded: pool each market's yearly records across its
    # exports, so the 2013 validation trades can use 1999-2012 drift
    pooled = {}
    for label, rel, window, market, pats in TRIALS:
        recs, _ = D.load(R / rel, window)
        for r in recs:
            if r["kind"] == "Y":
                pooled.setdefault(market, {}).setdefault(r["y"], r)
    for label, rel, window, market, pats in TRIALS:
        p = R / rel
        sources[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        recs, _ = D.load(p, window)
        years = [r for r in recs if r["kind"] == "Y"]
        drift = DB.yearly_log_drift(list(pooled[market].values()))
        series = None
        if market in closes_path:
            # extend the window back one year so a decision on the first day has a close
            series = load_closes(Path(closes_path[market]), market, window)
            sources[closes_path[market]] = hashlib.sha256(Path(closes_path[market]).read_bytes()).hexdigest()
        for pat in pats:
            tr = [r for r in recs if r["kind"] == "C" and r["pat"] == pat and r.get("R") is not None]
            key = f"{label} {pat}"
            row = {"n_trades": len(tr), "mean_r": sum(t["R"] for t in tr) / len(tr) if tr else None,
                   "original_direction_only_lookahead": orig.get(key, {}).get("direction_only"),
                   "reproduced_lookahead": DB.summarise(tr, [DB.lookahead_year_drift_r(t, years) for t in tr]),
                   "causal_prior_years_drift": DB.summarise(tr, [DB.causal_drift_r(t, drift) for t in tr]),
                   "causal_trailing_5y_drift": DB.summarise(tr, [DB.causal_drift_r(t, drift, last_years=5) for t in tr])}
            if series:
                row["actual_path_same_hold"] = DB.summarise(tr, [DB.path_direction_r(t, *series) for t in tr])
                med = sorted(t["n"] for t in tr)[len(tr) // 2]
                row["actual_path_fixed_median_hold"] = {"hold_days": med, **DB.summarise(tr, [DB.path_direction_r(t, *series, hold=med) for t in tr])}
            else:
                row["actual_path_same_hold"] = "pending: needs the owner's back-adjusted daily export for " + market
            out[key] = row
    OUT.mkdir(parents=True, exist_ok=True)
    rep = {"kind": "READ_ONLY_DIRECTION_BASELINE", "step": "validation step 6", "sources_sha256": sources, "rows": out,
           "originals_preserved": "reports/research/attribution_v1/attribution.json is not modified",
           "generated_at": datetime.now(timezone.utc).isoformat()}
    (OUT / "direction_baseline.json").write_text(json.dumps(rep, indent=1, default=str))
    f = lambda v: "—" if v is None else f"{v:+.3f}"
    print("| Trial | n | Mean R | Original direction-only (look-ahead) | Reproduced | Causal (prior years): n used | Mean R, same trades | Causal direction-only (all prior years) | Increment | Causal (trailing 5 y) | Increment | Actual path |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for k, r in out.items():
        ap_ = r["actual_path_same_hold"]
        apv = f(ap_["mean_r"]) if isinstance(ap_, dict) else "pending"
        print(f"| {k} | {r['n_trades']} | {f(r['mean_r'])} | {f((r['original_direction_only_lookahead'] or {}).get('mean_r'))} | "
              f"{f(r['reproduced_lookahead']['mean_r'])} | {r['causal_prior_years_drift']['n']} | {f(r['causal_prior_years_drift']['trial_mean_r_same_trades'])} | {f(r['causal_prior_years_drift']['mean_r'])} | "
              f"{f(r['causal_prior_years_drift']['increment_over_direction_only'])} | {f(r['causal_trailing_5y_drift']['mean_r'])} | "
              f"{f(r['causal_trailing_5y_drift']['increment_over_direction_only'])} | {apv} |")


if __name__ == "__main__":
    main()
