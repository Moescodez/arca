#!/usr/bin/env python3
"""ThesisIQ forecast audit v2: the 561 recorded forecasts classified under the schema-2 eligibility rules. Read-only.

v1 (scripts/research/thesisiq_forecast_audit.py, evidence reports/research/thesisiq_forecast_audit_v1/) is kept as
it was. v2 adds one question: which recorded forecasts would be eligible for valid scoring under the rules fixed in
src/learning/journal_scoring.py on 2026-11-12 (reference price within 0.1% of the scored close; ATR at most 5
sessions old; risk-plan levels at most 21 sessions old; an input without a provable date is never assumed current).

Evidence used for schema-1 forecasts, which did not log these fields (nothing is repaired or rewritten):
  * reference price: the range snapshot in data/research/companies/<T>/scenario_history.jsonl written 0-1 s before
    each forecast (matched on the exact range in v1: 510 of 510);
  * ATR date: the 1D indicator cache the range code reads first (data/cache/chart_watch/<T>_1D_indicators.json). All
    seven files were last written 2026-06-18, so every forecast after that read the same bar date. Check: META's
    neutral ranges imply exactly the cached June ATR from 2026-06-25 to 2026-10-09;
  * levels date: unknowable for schema-1 rows. risk_plan.updated_at is not a valid date: the snapshots show the levels
    recomputed almost daily while updated_at stayed fixed (COIN 2026-10-12, AMD 2026-06-16). Levels are therefore
    "unverified" for every schema-1 row, and the result is also shown with that rule set aside.
Statistics on any eligible subset reuse v1's block bootstrap. Output: reports/research/thesisiq_forecast_audit_v2/.
"""
from __future__ import annotations

import importlib.util
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("audit_v1", ROOT / "scripts/research/thesisiq_forecast_audit.py")
v1 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v1)

OUT = ROOT / "reports/research/thesisiq_forecast_audit_v2/audit_v2.json"
PRICE_TOL, MAX_ATR, MAX_LEVELS = 0.1, 5, 21


def busdays(a, b):
    return max(0, int(np.busday_count(a, b))) if a and b else None


def main():
    rng = np.random.default_rng(v1.SEED)
    raw = v1.jl(v1.FORECASTS)
    outcomes = {o["validation_id"]: o for o in v1.jl(v1.OUTCOMES)}
    seen, chosen = set(), []
    for r in sorted(raw, key=lambda r: r.get("logged_at") or ""):
        t, d = str(r.get("ticker") or "").upper(), r.get("date")
        if not t or " " in t or not d or (t, d) in seen or r.get("scenario_band_low_pct") is None:
            continue
        seen.add((t, d))
        chosen.append(r)
    tickers = sorted({r["ticker"] for r in chosen})
    atr_cache = {}
    for t in tickers:
        p = ROOT / "data/cache/chart_watch" / f"{t}_1D_indicators.json"
        d = json.loads(p.read_text())
        atr_cache[t] = {"bar_date": str(d.get("bar_date"))[:10], "atr_14": (d.get("volatility") or {}).get("atr_14"),
                        "file_mtime": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")}
    plans = {t: (json.loads((ROOT / "data/research/companies" / t / "risk_plan.json").read_text()).get("risk_plan") or {})
             for t in tickers}
    snaps = {t: [json.loads(l) for l in (ROOT / "data/research/companies" / t / "scenario_history.jsonl").read_text().splitlines() if l.strip()]
             for t in tickers}

    rows, reasons = [], Counter()
    for r in chosen:
        o = outcomes.get(r["validation_id"])
        if not o:
            continue
        lg = r["logged_at"]
        cand = [s for s in snaps[r["ticker"]] if s.get("generated_at", "") <= lg and s.get("weekly_range_pct")
                and abs(s["weekly_range_pct"]["low"] - o["band_low_pct"]) < 0.006
                and abs(s["weekly_range_pct"]["high"] - o["band_high_pct"]) < 0.006]
        s = cand[-1] if cand else {}
        ref = s.get("current_price")
        gap = (ref / o["base_close"] - 1) * 100 if ref else None
        price_ok = gap is not None and abs(gap) <= PRICE_TOL
        atr_age = busdays(atr_cache[r["ticker"]]["bar_date"], o["base_date"])
        lv_age = None                      # see header: no valid date exists for schema-1 levels
        problems = []
        if not price_ok:
            problems.append("stale_reference_price")
        if atr_age is None or atr_age > MAX_ATR:
            problems.append("stale_atr")
        if lv_age is None:
            problems.append("levels_unverified")
        elif lv_age > MAX_LEVELS:
            problems.append("stale_levels")
        x = dict(o)
        x.update(logged_at=lg, ref=ref, gap=gap, atr_age=atr_age, levels_age=lv_age, status="+".join(problems) or "eligible",
                 width=o["band_high_pct"] - o["band_low_pct"], centre=(o["band_low_pct"] + o["band_high_pct"]) / 2)
        if price_ok:
            x["ret_ref"] = (x["end_close"] / ref - 1) * 100
        reasons.update(problems or ["eligible"])
        rows.append(x)

    eligible = [x for x in rows if x["status"] == "eligible"]
    eligible_ignoring_levels = [x for x in rows if x["status"] in ("eligible", "levels_unverified")]
    price_ok = [x for x in rows if "stale_reference_price" not in x["status"]]
    for x in rows:
        x["tilt"] = "up" if x["centre"] > 0.5 else "down" if x["centre"] < -0.5 else "flat"

    def wilson(k, n):
        if not n:
            return None
        z, p = 1.96, k / n
        c = (p + z * z / (2 * n)) / (1 + z * z / n)
        h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
        return [round(float(c - h), 4), round(float(c + h), 4)]

    def describe(sub, label):
        if not sub:
            return {"label": label, "n": 0}
        ret = lambda x: x.get("ret_ref", x["return_pct"])
        hit = [x["band_low_pct"] <= ret(x) <= x["band_high_pct"] for x in sub]
        zero = [abs(ret(x)) <= x["width"] / 2 for x in sub]
        tl = [x for x in sub if x["tilt"] != "flat"]
        dirs = [(ret(x) > 0) == (x["tilt"] == "up") for x in tl]
        dates = {x["base_date"] for x in sub}
        out = {"label": label, "n": len(sub), "tickers": dict(Counter(x["ticker"] for x in sub)), "base_dates": len(dates),
               "first_base": min(dates), "last_base": max(dates), "independent_weeks": round(len(dates) / 5, 1),
               "coverage": round(float(np.mean(hit)), 4), "zero_centred": round(float(np.mean(zero)), 4),
               "mean_width_pct": round(float(np.mean([x["width"] for x in sub])), 2),
               "direction": round(float(np.mean(dirs)), 4) if dirs else None, "direction_n": len(dirs),
               "interval_note": ("binomial 95% intervals that ignore overlap and cross-ticker correlation, so they are "
                                 "too narrow; there are too few dates for the block bootstrap"),
               "coverage_ci95_optimistic": wilson(sum(hit), len(hit)),
               "direction_ci95_optimistic": wilson(sum(dirs), len(dirs))}
        if len(dates) >= 4 * v1.BLOCK:
            boot = v1.Boot([x["base_date"] for x in sub], rng)
            out["coverage_minus_zero_block_bootstrap"] = v1.test(boot.stat(sub, lambda x: float(x["band_low_pct"] <= ret(x) <= x["band_high_pct"]) - float(abs(ret(x)) <= x["width"] / 2)), 0.0)
        return out

    # width calibration (descriptive): the ranges carry no stated probability, so coverage by width tercile is shown
    widths = np.array([x["width"] for x in rows])
    cuts = np.percentile(widths, [33.3, 66.7])
    terciles = {}
    for name, lo, hi in (("narrow", -1, cuts[0]), ("middle", cuts[0], cuts[1]), ("wide", cuts[1], 1e9)):
        sub = [x for x in rows if lo < x["width"] <= hi]
        terciles[name] = {"n": len(sub), "width_range_pct": [round(min(x["width"] for x in sub), 2), round(max(x["width"] for x in sub), 2)],
                          "coverage": round(float(np.mean([x["band_hit"] for x in sub])), 4),
                          "mean_abs_move_pct": round(float(np.mean([abs(x["return_pct"]) for x in sub])), 2)}

    v1_ev = json.loads((ROOT / "reports/research/thesisiq_forecast_audit_v1/audit.json").read_text())
    res = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "inputs": {p.name: v1.sha(p) for p in (v1.FORECASTS, v1.OUTCOMES)},
        "rules": {"reference_price_tolerance_pct": PRICE_TOL, "max_atr_age_sessions": MAX_ATR, "max_levels_age_sessions": MAX_LEVELS},
        "counts": {"recorded_rows": len(raw), "unique_forecasts": len(chosen), "scored_outcomes": len(rows),
                   "pending": len(chosen) - len(rows), "eligible_under_rules": len(eligible),
                   "eligible_if_levels_rule_set_aside": len(eligible_ignoring_levels),
                   "reference_price_fresh": len(price_ok), "problem_counts": dict(reasons)},
        "status_breakdown": dict(Counter(x["status"] for x in rows)),
        "atr_cache": atr_cache,
        "atr_age_sessions": {"min": min(x["atr_age"] for x in rows), "median": float(np.median([x["atr_age"] for x in rows])),
                             "max": max(x["atr_age"] for x in rows), "within_5": sum(x["atr_age"] <= MAX_ATR for x in rows)},
        "risk_plan_updated_at_field_not_a_valid_date": {t: plans[t].get("updated_at") for t in tickers},
        "eligible": describe(eligible, "all rules met"),
        "eligible_if_levels_rule_set_aside": describe(eligible_ignoring_levels, "price and ATR current; levels undatable"),
        "reference_price_fresh_only": describe(price_ok, "price fresh; ATR or levels may be stale (secondary)"),
        "width_terciles_all_rows": terciles,
        "carried_from_v1_all_510_rows_invalid_inputs": {k: v1_ev["E_headline_holm"][k] for k in v1_ev["E_headline_holm"]},
        "dependence_v1": {k: v1_ev["B_sample"][k] for k in ("independent_weeks", "avg_pairwise_corr_returns", "effective_n_returns", "effective_n_hits")},
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1, default=str) + "\n")
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
