#!/usr/bin/env python3
"""Independent audit of ThesisIQ's recorded weekly forecasts. Read-only; owner request of 2026-11-12.

Inputs, all already recorded by the running system (none is edited here):
  data/journal/validation_scores.jsonl                 the forecasts, appended at logging time
  data/journal/validation_outcomes.jsonl               the system's scored outcomes (Yahoo daily closes)
  data/journal/validation_accuracy.json                the reported summary (55.2% non-overlapping)
  data/research/companies/<T>/scenario_history.jsonl   a second, separately written record of each range
No price bars are opened, so no reserved or sealed window is touched. No model, rule or forecast is created,
tuned or changed. Output: reports/research/thesisiq_forecast_audit_v1/audit.json.

Tests fixed before any outcome was read (this header was written first):
 A. Integrity
   A1 logged_at never decreases in file order; the date field equals the logging date
   A2 every scored window starts at a close final at or before logging and ends at a close after logging
   A3 logging time against the US session (ET): pre-open, intraday, after close, non-trading day; rows whose
      scored window includes a session already completed when the forecast was logged
   A4 recorded arithmetic: return = end/base - 1; a ticker's close on a date agrees across rows
   A5 cross-record: each forecast has a scenario snapshot with the same low and high generated at or before
      logging; that snapshot's reference price against the scorer's base close
   A6 stale ranges: forecasts identical to the same ticker's previous forecast
 B. Sample: rows, tickers, sessions; tilt and outcome class balance; average pairwise correlation of returns and
    of hits across tickers on the same base date; effective independent observations
 C. Range benchmarks (paired, same rows): a zero-centred range of the same width; the same ranges circularly
    shifted in time within ticker (same mix, wrong timing); all five non-overlapping offsets
 D. Direction benchmarks (tilted rows): 50%; circular-shift tilts within ticker; own trailing 5-session return
    (momentum) and its opposite; same-date basket trailing return; tilt against the return relative to the
    same-date equal-weight basket of the seven tickers (market-neutral)
 E. Inference: moving-block bootstrap over base dates (block 10 sessions, 10,000 draws, seed 20261112), every
    ticker of a date kept together. z from the bootstrap standard error. Holm over the headline family:
    H1 range hit minus zero-centred hit (all rows), H2 the same on non-overlapping rows, H3 direction vs 50% (all),
    H4 direction vs 50% (non-overlapping), H5 direction minus circular-shift mean, H6 relative direction vs 50%,
    H7 mean gross signed return > 0.
 F. Economics: long on an up tilt, short on a down tilt, 5-session close-to-close hold. Costs 10 bp round trip
    (assumption: spread plus slippage on these large caps, zero commission) plus 1 bp borrow on shorts; stress
    30 bp. Weekly equal-weight non-overlapping portfolios (all five offsets): mean, t, annualised Sharpe, max
    drawdown; market-neutral version against the same-date basket. Clean sensitivity: return from the snapshot's
    reference price instead of the scorer's base close.
 G. Family overlap: tilt sources from matched snapshots (technical_bias, fundamental_tilt).
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
J = ROOT / "data" / "journal"
FORECASTS = J / "validation_scores.jsonl"
OUTCOMES = J / "validation_outcomes.jsonl"
SUMMARY = J / "validation_accuracy.json"
COMPANIES = ROOT / "data" / "research" / "companies"
OUT = ROOT / "reports" / "research" / "thesisiq_forecast_audit_v1" / "audit.json"
ET = ZoneInfo("America/New_York")
SEED, DRAWS, BLOCK, H = 20261112, 10_000, 10, 5
COST, BORROW, STRESS = 0.10, 0.01, 0.30          # percent per round trip
TILT_DEADBAND = 0.5


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def jl(p: Path):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def close_time(day: str) -> datetime:
    d = datetime.strptime(day, "%Y-%m-%d")
    return datetime(d.year, d.month, d.day, 16, 0, tzinfo=ET)


def holm(ps):
    order = sorted(range(len(ps)), key=lambda i: ps[i])
    adj, run = [0.0] * len(ps), 0.0
    for rank, i in enumerate(order):
        run = max(run, min(1.0, (len(ps) - rank) * ps[i]))
        adj[i] = run
    return adj


def norm_p(z):
    return math.erfc(abs(z) / math.sqrt(2))


class Boot:
    """Moving-block bootstrap over base dates; a statistic is a ratio of per-date sums."""

    def __init__(self, dates, rng):
        self.dates = sorted(set(dates))
        self.idx = {d: i for i, d in enumerate(self.dates)}
        n = len(self.dates)
        nb = math.ceil(n / BLOCK)
        starts = rng.integers(0, max(1, n - BLOCK + 1), size=(DRAWS, nb))
        W = np.zeros((DRAWS, n))
        for b in range(nb):
            for k in range(BLOCK):
                pos = b * BLOCK + k
                if pos >= n:
                    break
                np.add.at(W, (np.arange(DRAWS), np.minimum(starts[:, b] + k, n - 1)), 1.0)
        self.W = W

    def stat(self, rows, value):
        S, C = np.zeros(len(self.dates)), np.zeros(len(self.dates))
        for r in rows:
            v = value(r)
            if v is None:
                continue
            i = self.idx[r["base_date"]]
            S[i] += v
            C[i] += 1
        est = S.sum() / C.sum() if C.sum() else float("nan")
        with np.errstate(invalid="ignore", divide="ignore"):
            draws = (self.W @ S) / (self.W @ C)
        draws = draws[np.isfinite(draws)]
        se = float(draws.std(ddof=1))
        lo, hi = np.percentile(draws, [2.5, 97.5])
        return {"estimate": round(float(est), 4), "n": int(C.sum()), "boot_se": round(se, 4),
                "ci95": [round(float(lo), 4), round(float(hi), 4)]}


def test(block, null):
    z = (block["estimate"] - null) / block["boot_se"] if block["boot_se"] > 0 else float("nan")
    return {**block, "null": null, "z": round(z, 2), "p_two_sided": round(norm_p(z), 4)}


def main():
    rng = np.random.default_rng(SEED)
    raw = jl(FORECASTS)
    outcomes = {o["validation_id"]: o for o in jl(OUTCOMES)}
    reported = json.loads(SUMMARY.read_text())
    res = {"inputs": {p.name: {"sha256": sha(p), "rows": len(jl(p)) if p.suffix == ".jsonl" else None}
                      for p in (FORECASTS, OUTCOMES, SUMMARY)},
           "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
           "method": __doc__.split("Tests fixed", 1)[1].strip()}

    # ---------------- A1, selection identical to the scorer
    la = [r["logged_at"] for r in raw]
    seen, chosen = set(), []
    for r in sorted(raw, key=lambda r: r.get("logged_at") or ""):
        t, d = str(r.get("ticker") or "").upper(), r.get("date")
        if not t or " " in t or not d or (t, d) in seen or r.get("scenario_band_low_pct") is None:
            continue
        seen.add((t, d))
        chosen.append(r)
    res["A1_records"] = {
        "rows": len(raw), "multi_ticker_rows": sum(" " in str(r.get("ticker")) for r in raw),
        "duplicate_same_day_rows_dropped": len(raw) - sum(" " in str(r.get("ticker")) for r in raw) - len(chosen),
        "forecasts_used": len(chosen), "scored": sum(r["validation_id"] in outcomes for r in chosen),
        "pending_or_unpriced": sum(r["validation_id"] not in outcomes for r in chosen),
        "file_order_timestamp_reversals": sum(b < a for a, b in zip(la, la[1:])),
        "date_field_not_logging_date": sum(r["date"] != r["logged_at"][:10] for r in raw),
        "outcome_fields_in_forecast_file_ever_filled": sum(r.get(k) is not None for r in raw
                                                           for k in ("price_at_7d", "band_hit", "thesis_correct")),
        "first_logged": la[0], "last_logged": la[-1],
        "external_timestamp_proof": "none: file is gitignored and excluded from scripts/backup_thesisforge.py",
    }

    rows = []
    for r in chosen:
        o = outcomes.get(r["validation_id"])
        if not o:
            continue
        x = dict(o)
        x["logged_at"] = r["logged_at"]
        lo, hi = x["band_low_pct"], x["band_high_pct"]
        x["centre"], x["width"] = (lo + hi) / 2, hi - lo
        rows.append(x)
    rows.sort(key=lambda x: (x["ticker"], x["date"]))
    tickers = sorted({x["ticker"] for x in rows})
    calendar = sorted({x["base_date"] for x in rows} | {x["end_date"] for x in rows})
    calset = set(calendar)

    # ---------------- A2, A3
    classes, known_inside, a2_bad = Counter(), 0, 0
    for x in rows:
        lg = ts(x["logged_at"]).astimezone(ET)
        if not (close_time(x["base_date"]) <= lg < close_time(x["end_date"])):
            a2_bad += 1
        day = lg.strftime("%Y-%m-%d")
        if day not in calset:
            c = "non_trading_day"
        elif lg.hour * 60 + lg.minute < 570:
            c = "pre_open"
        elif lg.hour < 16:
            c = "intraday"
        else:
            c = "after_close"
        x["log_class"] = c
        classes[c] += 1
        last_known = max(d for d in calendar if close_time(d) <= lg)
        x["known_sessions_in_window"] = sum(1 for d in calendar if x["base_date"] < d <= last_known)
        known_inside += x["known_sessions_in_window"] > 0
    res["A2_window_order_violations"] = a2_bad
    res["A3_logging_time"] = {"classes": dict(classes), "rows_with_completed_session_inside_window": known_inside,
                              "note": "intraday rows also know part of the logging day's move"}

    # ---------------- A4
    bad_ret = sum(abs(round((x["end_close"] / x["base_close"] - 1) * 100, 3) - x["return_pct"]) > 0.0011 for x in rows)
    closes = defaultdict(list)
    for x in rows:
        closes[(x["ticker"], x["base_date"])].append(x["base_close"])
        closes[(x["ticker"], x["end_date"])].append(x["end_close"])
    worst = max((max(v) / min(v) - 1) for v in closes.values())
    res["A4_arithmetic"] = {"return_mismatches": bad_ret, "ticker_dates": len(closes),
                            "max_relative_close_disagreement": round(worst, 6)}

    # ---------------- A5 cross-record
    snaps = {}
    for t in tickers:
        p = COMPANIES / t / "scenario_history.jsonl"
        snaps[t] = sorted(((ts(s["generated_at"]), s) for s in jl(p) if s.get("weekly_range_pct")), key=lambda z: z[0]) if p.is_file() else []
    lags, gaps, matched = [], [], 0
    for x in rows:
        lg = ts(x["logged_at"])
        cand = [s for g, s in snaps[x["ticker"]]
                if lg - timedelta(days=1) <= g <= lg
                and abs((s["weekly_range_pct"].get("low") or 1e9) - x["band_low_pct"]) < 0.006
                and abs((s["weekly_range_pct"].get("high") or 1e9) - x["band_high_pct"]) < 0.006]
        if cand:
            s = cand[-1]
            matched += 1
            x["snap"] = s
            lags.append((lg - ts(s["generated_at"])).total_seconds())
            if s.get("current_price"):
                gaps.append((s["current_price"] / x["base_close"] - 1) * 100)
                x["clean_ret"] = (x["end_close"] / s["current_price"] - 1) * 100
    # added after the first run: how old is the snapshot's reference price? (matched to recorded closes)
    close_of = {k: v[0] for k, v in closes.items()}
    ages, future, unmatched_price = [], 0, 0
    for x in rows:
        cp = (x.get("snap") or {}).get("current_price")
        if not cp:
            continue
        hits = [d for (t, d), c in close_of.items() if t == x["ticker"] and abs(c / cp - 1) < 0.0005]
        lg_day = ts(x["logged_at"]).astimezone(ET).strftime("%Y-%m-%d")
        past = [d for d in hits if d <= lg_day]
        if hits and not past:
            future += 1
        if not past:
            unmatched_price += 1
            continue
        d = max(past)
        ages.append(calendar.index(x["base_date"]) - calendar.index(d))
    later = sum(1 for x in rows if "snap" not in x and any(
        abs((s["weekly_range_pct"].get("low") or 1e9) - x["band_low_pct"]) < 0.006 and g > ts(x["logged_at"])
        for g, s in snaps[x["ticker"]]))
    ga = np.abs(np.array(gaps)) if gaps else np.array([0.0])
    res["A5_cross_record"] = {
        "matched_snapshot_at_or_before_logging": matched, "of": len(rows),
        "unmatched_with_identical_range_only_after_logging": later,
        "lag_seconds_median": round(float(np.median(lags)), 1) if lags else None,
        "lag_seconds_max": round(float(np.max(lags)), 1) if lags else None,
        "reference_price_vs_base_close_abs_pct": {"median": round(float(np.median(ga)), 3),
                                                   "p90": round(float(np.percentile(ga, 90)), 3),
                                                   "max": round(float(ga.max()), 3),
                                                   "share_over_0.5pct": round(float((ga > 0.5).mean()), 3)},
        "reference_price_age_sessions_before_base_close": {
            "matched_to_a_recorded_close": len(ages), "median": float(np.median(ages)) if ages else None,
            "p90": float(np.percentile(ages, 90)) if ages else None, "max": max(ages) if ages else None,
            "zero_age": sum(a == 0 for a in ages)},
        "reference_price_matches_only_a_later_close": future,
        "reference_price_not_matched_to_any_recorded_close": unmatched_price,
        "note": ("recorded closes start 2026-06-18, so older reference prices cannot be dated. Later-close matches were "
                 "inspected: near-misses within 0.05% (e.g. 544.60 vs 544.43), consistent with intraday quotes; "
                 "the snapshot is written before logging, so they are not look-ahead"),
    }

    # ---------------- A6 stale
    stale, prev = 0, {}
    for x in rows:
        key = (x["band_low_pct"], x["band_high_pct"])
        stale += prev.get(x["ticker"]) == key
        prev[x["ticker"]] = key
    res["A6_identical_to_previous_forecast"] = stale

    # ---------------- reproduce the reported figures
    by_t = defaultdict(list)
    for x in rows:
        by_t[x["ticker"]].append(x)
    nonov = [x for t in tickers for x in by_t[t][::H]]
    rep = reported["non_overlapping"]
    res["reported_reproduced"] = {
        "overall_hit": [reported["overall"]["hit_rate"], round(np.mean([x["band_hit"] for x in rows]), 4)],
        "non_overlapping_hit": [rep["hit_rate"], round(np.mean([x["band_hit"] for x in nonov]), 4)],
        "non_overlapping_n": [rep["n"], len(nonov)],
        "what_55_2_measures": "share of weeks whose 5-session return fell inside the logged range; not direction",
    }
    spacing = []
    for t in tickers:
        sel = by_t[t][::H]
        for a, b in zip(sel, sel[1:]):
            spacing.append(calendar.index(b["base_date"]) - calendar.index(a["base_date"]))
    res["non_overlapping_spacing_sessions"] = {"min": min(spacing), "pairs_closer_than_5": sum(s < H for s in spacing),
                                               "pairs": len(spacing)}

    # ---------------- B sample
    for x in rows:
        c = x["centre"]
        x["tilt"] = "up" if c > TILT_DEADBAND else "down" if c < -TILT_DEADBAND else "flat"
    tilted = [x for x in rows if x["tilt"] != "flat"]
    dates = sorted({x["base_date"] for x in rows})
    grid_r = {(x["base_date"], x["ticker"]): x for x in rows}

    def pairwise(value):
        cs = []
        for i, a in enumerate(tickers):
            for b in tickers[i + 1:]:
                va, vb = [], []
                for d in dates:
                    if (d, a) in grid_r and (d, b) in grid_r:
                        va.append(value(grid_r[(d, a)]))
                        vb.append(value(grid_r[(d, b)]))
                if len(va) > 10 and np.std(va) > 0 and np.std(vb) > 0:
                    cs.append(float(np.corrcoef(va, vb)[0, 1]))
        return float(np.mean(cs))

    rho_r, rho_h = pairwise(lambda x: x["return_pct"]), pairwise(lambda x: float(x["band_hit"]))
    m = len(tickers)
    indep_sessions = len(dates) / H
    res["B_sample"] = {
        "scored_rows": len(rows), "tickers": tickers, "base_dates": len(dates),
        "first_base": dates[0], "last_end": max(x["end_date"] for x in rows),
        "tilt_classes": dict(Counter(x["tilt"] for x in rows)),
        "tilt_classes_by_ticker": {t: dict(Counter(x["tilt"] for x in by_t[t])) for t in tickers},
        "up_weeks_share": round(np.mean([x["return_pct"] > 0 for x in rows]), 4),
        "mean_return_pct": round(float(np.mean([x["return_pct"] for x in rows])), 3),
        "avg_pairwise_corr_returns": round(rho_r, 3), "avg_pairwise_corr_hits": round(rho_h, 3),
        "independent_weeks": round(indep_sessions, 1),
        "effective_n_returns": round(indep_sessions * m / (1 + (m - 1) * rho_r), 1),
        "effective_n_hits": round(indep_sessions * m / (1 + (m - 1) * rho_h), 1),
    }

    boot = Boot([x["base_date"] for x in rows], rng)

    # ---------------- C range benchmarks
    zero_hit = lambda x: float(abs(x["return_pct"]) <= x["width"] / 2)
    res["C_range"] = {
        "hit_all": boot.stat(rows, lambda x: float(x["band_hit"])),
        "zero_centred_all": boot.stat(rows, zero_hit),
        "hit_minus_zero_all": test(boot.stat(rows, lambda x: float(x["band_hit"]) - zero_hit(x)), 0.0),
        "hit_nonoverlap": boot.stat(nonov, lambda x: float(x["band_hit"])),
        "zero_centred_nonoverlap": boot.stat(nonov, zero_hit),
        "hit_minus_zero_nonoverlap": test(boot.stat(nonov, lambda x: float(x["band_hit"]) - zero_hit(x)), 0.0),
    }
    offs = {}
    for k in range(H):
        sub = [x for t in tickers for x in by_t[t][k::H]]
        tl = [x for x in sub if x["tilt"] != "flat"]
        offs[str(k)] = {"n": len(sub), "hit": round(np.mean([x["band_hit"] for x in sub]), 4),
                        "zero_centred": round(np.mean([zero_hit(x) for x in sub]), 4),
                        "direction_n": len(tl),
                        "direction": round(np.mean([(x["return_pct"] > 0) == (x["tilt"] == "up") for x in tl]), 4)}
    res["C_offsets"] = offs

    def circular(stat_fn, n_draws=5000):
        out = []
        for _ in range(n_draws):
            shifted = []
            for t in tickers:
                seq = by_t[t]
                n = len(seq)
                k = int(rng.integers(H, n - H))
                for i, x in enumerate(seq):
                    src = seq[(i + k) % n]
                    shifted.append((x, src))
            out.append(stat_fn(shifted))
        return np.array(out)

    circ_hit = circular(lambda pairs: np.mean([src["band_low_pct"] <= x["return_pct"] <= src["band_high_pct"] for x, src in pairs]))
    obs_hit = float(np.mean([x["band_hit"] for x in rows]))
    res["C_range"]["circular_shift"] = {"observed": round(obs_hit, 4), "shift_mean": round(float(circ_hit.mean()), 4),
                                        "shift_p95": round(float(np.percentile(circ_hit, 95)), 4),
                                        "share_of_shifts_at_or_above_observed": round(float((circ_hit >= obs_hit).mean()), 4)}

    # ---------------- D direction
    correct = lambda x: float((x["return_pct"] > 0) == (x["tilt"] == "up"))
    trailing = {}
    for x in rows:
        trailing.setdefault((x["ticker"], x["end_date"]), x["return_pct"])
    basket_trail = defaultdict(list)
    for (t, d), v in trailing.items():
        basket_trail[d].append(v)
    same_date = defaultdict(list)
    for x in rows:
        same_date[x["base_date"]].append(x["return_pct"])
    for x in rows:
        x["trail"] = trailing.get((x["ticker"], x["base_date"]))
        bt = basket_trail.get(x["base_date"])
        x["basket_trail"] = float(np.mean(bt)) if bt and len(bt) >= 4 else None
        sd = same_date[x["base_date"]]
        x["rel"] = x["return_pct"] - float(np.mean(sd)) if len(sd) >= 4 else None
    tilted_nonov = [x for x in nonov if x["tilt"] != "flat"]
    circ_dir = circular(lambda pairs: np.mean([(x["return_pct"] > 0) == (src["tilt"] == "up")
                                               for x, src in pairs if src["tilt"] != "flat"]))
    obs_dir = float(np.mean([correct(x) for x in tilted]))
    mom = lambda x: None if x["trail"] is None else float((x["return_pct"] > 0) == (x["trail"] > 0))
    res["D_direction"] = {
        "tilt_up": sum(x["tilt"] == "up" for x in tilted), "tilt_down": sum(x["tilt"] == "down" for x in tilted),
        "up_weeks_among_tilted": round(np.mean([x["return_pct"] > 0 for x in tilted]), 4),
        "vs_50_all": test(boot.stat(tilted, correct), 0.5),
        "vs_50_nonoverlap": test(boot.stat(tilted_nonov, correct), 0.5),
        "circular_shift": {"observed": round(obs_dir, 4), "shift_mean": round(float(circ_dir.mean()), 4),
                           "shift_p95": round(float(np.percentile(circ_dir, 95)), 4),
                           "share_of_shifts_at_or_above_observed": round(float((circ_dir >= obs_dir).mean()), 4)},
        "minus_circular_mean": test(boot.stat(tilted, lambda x: correct(x) - float(circ_dir.mean())), 0.0),
        "benchmark_momentum_same_rows": boot.stat(tilted, mom),
        "benchmark_reversal_same_rows": boot.stat(tilted, lambda x: None if mom(x) is None else 1 - mom(x)),
        "benchmark_basket_momentum_same_rows": boot.stat(tilted, lambda x: None if x["basket_trail"] is None else float((x["return_pct"] > 0) == (x["basket_trail"] > 0))),
        "hindsight_always_down_same_rows": round(1 - np.mean([x["return_pct"] > 0 for x in tilted]), 4),
        "relative_to_basket_vs_50": test(boot.stat(tilted, lambda x: None if x["rel"] is None else float((x["rel"] > 0) == (x["tilt"] == "up"))), 0.5),
        "by_log_class": {c: {"n": len(v), "direction": round(np.mean([correct(x) for x in v]), 4)}
                         for c in sorted(classes) for v in [[x for x in tilted if x["log_class"] == c]] if v},
        "stale_reference_diagnostic_NOT_A_TEST": boot.stat([x for x in tilted if "clean_ret" in x],
                                               lambda x: float((x["clean_ret"] > 0) == (x["tilt"] == "up"))),
    }
    per = {}
    for t in tickers:
        tl = [x for x in tilted if x["ticker"] == t]
        if len(tl) < 10:
            per[t] = {"n": len(tl), "note": "too few tilted forecasts"}
            continue
        b = Boot([x["base_date"] for x in tl], rng)
        per[t] = {**test(b.stat(tl, correct), 0.5),
                  "range_hit": round(np.mean([x["band_hit"] for x in by_t[t]]), 4),
                  "zero_centred_hit": round(np.mean([zero_hit(x) for x in by_t[t]]), 4),
                  "mean_width": round(np.mean([x["width"] for x in by_t[t]]), 2)}
    ps = [v["p_two_sided"] for v in per.values() if "p_two_sided" in v]
    for (t, v), a in zip([(t, v) for t, v in per.items() if "p_two_sided" in v], holm(ps)):
        v["p_holm_7"] = round(a, 4)
    res["D_per_ticker"] = per

    # added after the first run (descriptive): how often does a ticker's call change?
    persist = {}
    for t in tickers:
        seq = by_t[t]
        persist[t] = {"tilt_changes": sum(a["tilt"] != b["tilt"] for a, b in zip(seq, seq[1:])),
                      "range_changes": sum((a["band_low_pct"], a["band_high_pct"]) != (b["band_low_pct"], b["band_high_pct"]) for a, b in zip(seq, seq[1:])),
                      "forecasts": len(seq), "dominant_tilt": Counter(x["tilt"] for x in seq).most_common(1)[0]}
    res["D_persistence"] = persist
    agree = [x for x in tilted if x["trail"] is not None]
    res["D_tilt_agrees_with_trailing_5_session_sign"] = {"n": len(agree), "share": round(np.mean([(x["trail"] > 0) == (x["tilt"] == "up") for x in agree]), 4)}
    mean_w = {t: float(np.mean([x["width"] for x in by_t[t]])) for t in tickers}
    res["C_range"]["constant_width_zero_centred_all_posthoc"] = boot.stat(rows, lambda x: float(abs(x["return_pct"]) <= mean_w[x["ticker"]] / 2))

    # ---------------- F economics
    def signed(x, r=None):
        r = x["return_pct"] if r is None else r
        return r if x["tilt"] == "up" else -r

    def net(x, cost, r=None):
        return signed(x, r) - cost - (BORROW if x["tilt"] == "down" else 0.0)

    eco = {
        "gross_signed_pct": test(boot.stat(tilted, lambda x: signed(x)), 0.0),
        "net_10bp_pct": boot.stat(tilted, lambda x: net(x, COST)),
        "net_30bp_pct": boot.stat(tilted, lambda x: net(x, STRESS)),
        "market_neutral_gross_pct": boot.stat(tilted, lambda x: None if x["rel"] is None else signed(x, x["rel"])),
        "stale_reference_diagnostic_NOT_A_TEST_pct": boot.stat([x for x in tilted if "clean_ret" in x], lambda x: signed(x, x["clean_ret"])),
        "per_trade_sd_pct": round(float(np.std([signed(x) for x in tilted], ddof=1)), 3),
    }
    ports = {}
    for k in range(H):
        series, series_mn = [], []
        for d in dates[k::H]:
            day = [x for x in tilted if x["base_date"] == d]
            if not day:
                continue
            series.append(np.mean([net(x, COST) for x in day]))
            mn = [signed(x, x["rel"]) - 2 * COST for x in day if x["rel"] is not None]
            if mn:
                series_mn.append(np.mean(mn))
        s = np.array(series)
        eq = np.cumprod(1 + s / 100)
        dd = float((eq / np.maximum.accumulate(eq) - 1).min() * 100)
        ports[str(k)] = {"weeks": len(s), "mean_net_pct": round(float(s.mean()), 3),
                         "t": round(float(s.mean() / s.std(ddof=1) * math.sqrt(len(s))), 2),
                         "sharpe_annual": round(float(s.mean() / s.std(ddof=1) * math.sqrt(52)), 2),
                         "total_net_pct": round(float((eq[-1] - 1) * 100), 2), "max_drawdown_pct": round(dd, 2),
                         "market_neutral_mean_net_pct": round(float(np.mean(series_mn)), 3) if series_mn else None}
    eco["weekly_portfolios_by_offset"] = ports
    eco["weekly_portfolios_mean_of_offsets_pct"] = round(float(np.mean([v["mean_net_pct"] for v in ports.values()])), 3)
    eco["per_ticker_mean_signed_pct"] = {t: {"n": len(v), "mean_signed": round(float(np.mean([signed(x) for x in v])), 3)}
                                         for t in tickers for v in [[x for x in tilted if x["ticker"] == t]] if v}
    res["F_economics"] = eco

    # ---------------- G sources
    src = Counter()
    for x in tilted:
        s = x.get("snap") or {}
        src[(x["tilt"], s.get("technical_bias"), s.get("fundamental_tilt"))] += 1
    res["G_tilt_sources"] = [{"tilt": k[0], "technical_bias": k[1], "fundamental_tilt": k[2], "n": v}
                             for k, v in src.most_common()]
    by_tech = defaultdict(list)
    for x in tilted:
        by_tech[(x.get("snap") or {}).get("technical_bias")].append(correct(x))
    res["G_direction_by_technical_bias"] = {str(k): {"n": len(v), "direction": round(float(np.mean(v)), 4)}
                                            for k, v in by_tech.items()}

    # ---------------- headline family, Holm
    fam = {"H1": res["C_range"]["hit_minus_zero_all"], "H2": res["C_range"]["hit_minus_zero_nonoverlap"],
           "H3": res["D_direction"]["vs_50_all"], "H4": res["D_direction"]["vs_50_nonoverlap"],
           "H5": res["D_direction"]["minus_circular_mean"], "H6": res["D_direction"]["relative_to_basket_vs_50"],
           "H7": res["F_economics"]["gross_signed_pct"]}
    adj = holm([v["p_two_sided"] for v in fam.values()])
    res["E_headline_holm"] = {k: {"estimate": v["estimate"], "n": v["n"], "ci95": v["ci95"],
                                  "p": v["p_two_sided"], "p_holm": round(a, 4)} for (k, v), a in zip(fam.items(), adj)}

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1, default=str) + "\n", encoding="utf-8")
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
