"""QQQ-LEVEL-ATLAS-v1 stage 2 (descriptive): lifecycle comparisons, run once after the owner's chart check
("levels match, run the atlas", 2026-11-30). Refuses unless QQQ-LEVEL-ATLAS-v1-AMENDMENT-4 pins this script, the stage 2
module and the detector by hash, and refuses if a result exists. Rebuilds the stage 1 levels exactly as
level_atlas_v2_census.py and stops if the census differs from the saved one. Writes COUNTS.json before any comparison.

Output: reports/research/level_atlas_v2/stage2/ (COUNTS.json, RESULT.json, LEVELS.json, charts, STAGE2.html).
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import random
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/research"))
os.environ.setdefault("MPLCONFIGDIR", os.environ.get("TMPDIR", "/tmp") + "/mpl")

from src.data_acquisition.protected import assert_permitted  # noqa: E402
from src.research import level_atlas_stage2 as S  # noqa: E402
from src.research import level_atlas_v2 as A  # noqa: E402
from src.research import qqq_indicators_mtf as I  # noqa: E402
from src.research import qqq_mtf_data as D  # noqa: E402

import level_atlas_v2_parity as PAR  # noqa: E402

STAGE1 = ROOT / "reports/research/level_atlas_v2"
OUT = STAGE1 / "stage2"
AMENDMENT = "QQQ-LEVEL-ATLAS-v1-AMENDMENT-4"
PINNED = ["scripts/research/level_atlas_stage2_run.py", "src/research/level_atlas_stage2.py", "src/research/level_atlas_v2.py",
          "src/research/qqq_indicators_mtf.py", "src/research/qqq_mtf_data.py", "scripts/research/level_atlas_v2_parity.py"]
HORIZON_SESSIONS = 120


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def guard() -> dict:
    from src.backtest.gold import registry_events as events
    if (OUT / "RESULT.json").exists():
        raise SystemExit("stage 2 RESULT.json exists: runs once")
    rows = events.find("research_decision", AMENDMENT)
    if len(rows) != 1:
        raise SystemExit(f"{AMENDMENT} must be recorded before stage 2 runs")
    pins = rows[0]["payload"]["pinned_sha256"]
    bad = [p for p in PINNED if pins.get(p) != sha(ROOT / p)]
    if bad:
        raise SystemExit(f"files changed since {AMENDMENT}: {bad}")
    return rows[0]


def stage1(agg, session_dates):
    """Levels exactly as the stage 1 census (level_atlas_v2_census.py)."""
    out, census = {}, {}
    for tf in ("4h", "1W"):
        bars = agg[tf]
        sd, atr0, seam = PAR.seeds(tf)
        zones, _ = A.detect_zones(bars, tf, seed=sd, atr_seed=atr0, session_counts=A.session_clock(bars, tf, session_dates),
                                  extra_pivots=seam)
        act = [z for z in zones if z.active_from]
        census[tf] = {"bars": len(bars), "levels": len(act), "seeded": sum(z.source != "PYTHON" for z in act),
                      "seam_pivots": len(seam), "candidates_broken": sum(1 for z in zones if z.retired_reason == "CANDIDATE_BROKEN"),
                      "broken_once": sum(1 for z in act if z.breaks), "broken_back": sum(1 for z in act if z.retired_reason == "BROKEN_BACK"),
                      "stale": sum(1 for z in act if z.retired_reason == "STALE"), "active_now": sum(1 for z in act if z.state == "ACTIVE")}
        out[tf] = {"bars": bars, "zones": zones, "levels": act, "atr": A.atr14_continued(bars, atr0), "atr0": atr0}
    return out, census


def main() -> int:
    amend = guard()
    assert_permitted("QQQ", date(2024, 11, 4), date(2026, 11, 26), release="QQQ-2026-PATTERN-EXPLORATION-v1")
    s = D.minutes_by_session(D.read_pages(), "2024-11-04", "2026-11-26")
    adm, refused = D.admit(s)
    agg = D.aggregate(s, adm)
    L, census = stage1(agg, list(s))
    saved = json.loads((STAGE1 / "LEVEL_CENSUS.json").read_text())
    if census != saved:
        raise SystemExit(f"stage 1 census not reproduced: {census} != {saved}")
    bars5 = agg["5m"]
    ind = I.indicators(bars5)
    rvol5 = A.same_time_rvol(bars5)
    OUT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(S.SEED)

    # ---------------- per level: lifecycle, touch bars, approaches ----------------
    levels, touches, approaches = [], [], []
    for tf in ("4h", "1W"):
        bars, atr = L[tf]["bars"], L[tf]["atr"]
        hrv = S.htf_rvol(bars, S.et_slot(D.ET))
        htf_atr_at = {b["end_utc"]: a for b, a in zip(bars, atr) if a}
        htf_atr_at[0] = L[tf]["atr0"]                                         # seeded levels: active from bar 0
        R = A.PIVOT[tf][1]
        for z in L[tf]["levels"]:
            lc = A.lifecycle(z, L[tf]["zones"], bars5, htf_atr_at)
            nxt_edge = None
            if lc["run"] and lc["run"].get("next"):
                o = next(x for x in L[tf]["zones"] if x.zid == lc["run"]["next"])
                nxt_edge = o.bottom if lc["break"]["direction"] == 1 else o.top
            brk = lc["break"]
            levels.append({"tf": tf, "zid": z.zid, "zone": [z.bottom, z.top], "origin": z.origin, "source": z.source,
                           "rejections": len(z.rejections), "active_from": z.active_from, "status": z.retired_reason or z.state,
                           "break": None if not brk else {"date": brk["date"], "direction": brk["direction"], "close": brk["close"],
                                                          "atr": brk["atr"], "rvol": hrv[brk["index"]], "end_utc": brk["end_utc"]},
                           "retest": lc["retest"], "run": lc["run"], "next_edge": nxt_edge,
                           "approaches": [{"start_utc": a["start_utc"], "date": a["date"], "outcome": a["outcome"]} for a in lc["approaches"]]})
            for t in S.touch_bars(z, bars):
                touches.append({"tf": tf, "zid": z.zid, **t, "rvol": hrv[t["index"]]})
            for a in lc["approaches"]:
                i = a["start_index"]
                role = A.role_at(z, bars5[i]["end_utc"])
                confirmed = sum(1 for r in z.rejections
                                if r[0] < 0 or (r[0] + R < len(bars) and bars[r[0] + R]["end_utc"] <= bars5[i]["end_utc"]))
                age = None if not z.active_from_utc else (bars5[i]["end_utc"] - z.active_from_utc) / 86_400_000
                approaches.append({"tf": tf, "zid": z.zid, "outcome": a["outcome"], "role": role, "rejections_then": confirmed,
                                   "age_days": age, **S.fingerprint(i, S.direction(role), bars5, ind, rvol5)})

    breaks = [lv for lv in levels if lv["break"]]
    counts = {"levels": {tf: sum(1 for lv in levels if lv["tf"] == tf) for tf in ("4h", "1W")},
              "touch_bars": {tf: {o: sum(1 for t in touches if t["tf"] == tf and t["outcome"] == o) for o in ("BREAK", "HELD")} for tf in ("4h", "1W")},
              "approaches_5m": {tf: {o: sum(1 for a in approaches if a["tf"] == tf and a["outcome"] == o) for o in ("BROKE", "REJECTED")} for tf in ("4h", "1W")},
              "breaks": {tf: sum(1 for b in breaks if b["tf"] == tf) for tf in ("4h", "1W")},
              "retests": {tf: sum(1 for b in breaks if b["tf"] == tf and b["retest"]) for tf in ("4h", "1W")},
              "runs_with_next_level": {tf: sum(1 for b in breaks if b["tf"] == tf and b["next_edge"] is not None) for tf in ("4h", "1W")},
              "refused_sessions": [r["session"] for r in refused], "amendment_event": amend["event_id"]}
    (OUT / "COUNTS.json").write_text(json.dumps(counts, indent=1) + "\n")          # counts first, before any comparison
    print("COUNTS", json.dumps(counts))

    res, pvals = {"counts": counts}, {}

    # ---------------- 1. volume needed to break ----------------
    tv = [t for t in touches if t["rvol"] is not None]
    rows = [(t["zid"], t["outcome"] == "BREAK", t["rvol"]) for t in tv]
    brk_v = [v for _, g, v in rows if g]
    held_v = [v for _, g, v in rows if not g]
    res["volume_touch_bars"] = {
        "n_break": len(brk_v), "n_held": len(held_v), "median_break": S.median(brk_v), "median_held": S.median(held_v),
        "quantiles_break": S.quantiles(brk_v), "quantiles_held": S.quantiles(held_v),
        "median_diff_cluster_ci": S.cluster_boot_median_diff(rows, rng),
        "share_at_or_above": {str(x): {"break": S.wilson(sum(v >= x for v in brk_v), len(brk_v)),
                                       "held": S.wilson(sum(v >= x for v in held_v), len(held_v))} for x in (1.0, 1.5, 2.0)},
        "by_tf": {tf: {"break": S.median([t["rvol"] for t in tv if t["tf"] == tf and t["outcome"] == "BREAK"]),
                       "held": S.median([t["rvol"] for t in tv if t["tf"] == tf and t["outcome"] == "HELD"]),
                       "n": sum(1 for t in tv if t["tf"] == tf)} for tf in ("4h", "1W")}}
    pvals["touch_rvol"] = S.mwu_p(brk_v, held_v)

    # ---------------- 2. approach fingerprints (5m) ----------------
    fp = {}
    for key in ("rvol_entry", "rvol_4bar", "rsi_break_dir"):
        a = [x[key] for x in approaches if x["outcome"] == "BROKE" and x[key] is not None]
        b = [x[key] for x in approaches if x["outcome"] == "REJECTED" and x[key] is not None]
        r2 = [(x["zid"], x["outcome"] == "BROKE", x[key]) for x in approaches if x[key] is not None]
        fp[key] = {"n_broke": len(a), "n_rejected": len(b), "median_broke": S.median(a), "median_rejected": S.median(b),
                   "median_diff_cluster_ci": S.cluster_boot_median_diff(r2, rng)}
        pvals[f"approach_{key}"] = S.mwu_p(a, b)
    for key in ("vwap_beyond", "ema200_beyond", "sma20_beyond"):
        a = [x[key] for x in approaches if x["outcome"] == "BROKE" and x[key] is not None]
        b = [x[key] for x in approaches if x["outcome"] == "REJECTED" and x[key] is not None]
        fp[key] = {"broke": S.wilson(sum(a), len(a)), "rejected": S.wilson(sum(b), len(b)), "n_broke": len(a), "n_rejected": len(b)}
        pvals[f"approach_{key}"] = S.fisher_p(sum(a), len(a), sum(b), len(b))
    ages = [x["age_days"] for x in approaches if x["age_days"] is not None]
    edges = S.tercile_edges(ages) if len(ages) >= 6 else None
    strength = {"tf": {}, "rejections": {}, "age": {}}
    for tf in ("4h", "1W"):
        g = [x for x in approaches if x["tf"] == tf]
        strength["tf"][tf] = S.wilson(sum(x["outcome"] == "BROKE" for x in g), len(g))
    for lab, f in (("2", lambda x: x["rejections_then"] <= 2), ("3+", lambda x: x["rejections_then"] >= 3)):
        g = [x for x in approaches if f(x)]
        strength["rejections"][lab] = S.wilson(sum(x["outcome"] == "BROKE" for x in g), len(g))
    if edges:
        for lab in ("low", "mid", "high"):
            g = [x for x in approaches if x["age_days"] is not None and S.tercile(x["age_days"], edges) == lab]
            strength["age"][lab] = S.wilson(sum(x["outcome"] == "BROKE" for x in g), len(g))
        strength["age_tercile_edges_days"] = edges
    res["approach_fingerprints"] = fp
    res["break_rate_by_strength"] = strength

    # ---------------- 3. retest timing ----------------
    rt = [b for b in breaks if b["retest"]]
    mins = [b["retest"]["minutes_after_break"] for b in rt]
    held = [b for b in rt if b["retest"]["held"] is not None]
    rv_b = [b["break"]["rvol"] for b in breaks if b["break"]["rvol"] is not None]
    bed = S.tercile_edges(rv_b) if len(rv_b) >= 6 else None
    by_vol = {}
    if bed:
        for lab in ("low", "mid", "high"):
            g = [b for b in breaks if b["break"]["rvol"] is not None and S.tercile(b["break"]["rvol"], bed) == lab]
            gr = [b for b in g if b["retest"]]
            gh = [b for b in gr if b["retest"]["held"] is not None]
            by_vol[lab] = {"breaks": len(g), "retest": S.wilson(len(gr), len(g)),
                           "held": S.wilson(sum(b["retest"]["held"] for b in gh), len(gh))}
    res["retest"] = {"breaks": len(breaks), "retested": S.wilson(len(rt), len(breaks)), "minutes": S.quantiles(mins),
                     "held": S.wilson(sum(b["retest"]["held"] for b in held), len(held)),
                     "by_break_volume_tercile": by_vol, "tercile_edges": bed}

    # ---------------- 4. run to the next level ----------------
    H = HORIZON_SESSIONS * 78
    ends = [b["end_utc"] for b in bars5]
    from bisect import bisect_left
    runs, probs, obs = [], [], 0
    for b in breaks:
        if b["next_edge"] is None:
            continue
        d, brk = b["break"]["direction"], b["break"]
        lo, hi = b["zone"]
        stop = lo - A.BREAK_ATR * brk["atr"] if d == 1 else hi + A.BREAK_ATR * brk["atr"]
        j0 = bisect_left(ends, brk["end_utc"] + 1)
        up, dn = d * (b["next_edge"] - brk["close"]), d * (brk["close"] - stop)
        if up <= 0 or dn <= 0:
            runs.append({"zid": b["zid"], "skipped": "start already beyond the next level or the break-back price"})
            continue
        horizon = min(H, len(bars5) - j0)
        actual = S.first_passage(bars5, j0, d, b["next_edge"], stop, horizon)
        base = S.baseline_reach(bars5, d, up, dn, horizon, rng)
        runs.append({"zid": b["zid"], "tf": b["tf"], "actual": actual, "baseline_reach": base, "up": up, "down": dn,
                     "horizon_bars": horizon, "lifecycle_run": b["run"]})
        if base is not None:
            probs.append(base)
            obs += actual == "REACH"
    pvals["run_vs_random_starts"] = S.poisson_binomial_p(obs, probs, rng) if len(probs) >= S.MIN_N else None
    life = [b for b in breaks if b["run"] and b["run"].get("next")]
    rh = [b for b in life if b["retest"] and b["retest"]["held"]]
    other = [b for b in life if not (b["retest"] and b["retest"]["held"])]
    res["run"] = {"lifecycle_reach": S.wilson(sum(bool(b["run"]["reached"]) for b in life), len(life)),
                  "lifecycle_minutes": S.quantiles([b["run"]["minutes_after_break"] for b in life if b["run"]["reached"]]),
                  "no_next_level": sum(1 for b in breaks if b["run"] and b["run"].get("reason") == "NO_NEXT_LEVEL"),
                  "retest_held": S.wilson(sum(bool(b["run"]["reached"]) for b in rh), len(rh)),
                  "no_held_retest": S.wilson(sum(bool(b["run"]["reached"]) for b in other), len(other)),
                  "first_passage": {"n": len(probs), "observed_reach": obs, "expected_reach_random": sum(probs),
                                    "horizon_sessions": HORIZON_SESSIONS, "draws_per_break": S.BASELINE_DRAWS},
                  "per_break": runs}

    # ---------------- 5. speed ----------------
    if rv_b:
        med = S.median(rv_b)
        sp = {}
        for lab, f in (("fast (break-bar volume >= median)", lambda v: v >= med), ("slow (below median)", lambda v: v < med)):
            g = [b for b in breaks if b["break"]["rvol"] is not None and f(b["break"]["rvol"])]
            gl = [b for b in g if b["run"] and b["run"].get("next")]
            sp[lab] = {"breaks": len(g), "retest": S.wilson(sum(bool(b["retest"]) for b in g), len(g)),
                       "reach": S.wilson(sum(bool(b["run"]["reached"]) for b in gl), len(gl))}
        res["speed"] = {"median_break_rvol": med, "groups": sp}

    res["p_values"] = pvals
    res["holm"] = S.holm(pvals)
    res["limits"] = ["Descriptive, on consumed data (QQQ 2024-11-04..2026-11-25); no trading rule; nothing here is validation.",
                     "Touches and approaches of one level are not independent: medians carry level-clustered bootstrap CIs, but the "
                     "Mann-Whitney and Fisher p-values treat them as independent and are optimistic.",
                     "p-values are shown only when both groups have at least 5 observations; Holm covers every p-value shown.",
                     "5 early-close sessions have no bars; Massive and TradingView prices differ by cents.",
                     "Weekly levels are few (3); weekly results are listed, not compared.",
                     "Approaches are tracked until a level's first break; approaches to a flipped level are its retest only.",
                     "VIX was not computed: the TradingView VIX flags cover the support-break study, not this window's approaches."]
    (OUT / "LEVELS.json").write_text(json.dumps(levels, indent=1, default=str) + "\n")
    (OUT / "APPROACHES.json").write_text(json.dumps(approaches, indent=1, default=str) + "\n")
    (OUT / "TOUCHES.json").write_text(json.dumps(touches, indent=1, default=str) + "\n")
    res["files_sha256"] = {p: sha(OUT / p) for p in ("COUNTS.json", "LEVELS.json", "APPROACHES.json", "TOUCHES.json")}
    res["pinned_sha256"] = {p: sha(ROOT / p) for p in PINNED}
    charts(res, touches, breaks)
    report(res)
    (OUT / "RESULT.json").write_text(json.dumps(res, indent=1, default=str) + "\n")
    print("RESULT", sha(OUT / "RESULT.json"))
    print(json.dumps({k: res[k] for k in ("p_values", "holm")}, indent=1, default=str))
    return 0


def charts(res, touches, breaks):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    (OUT / "charts").mkdir(exist_ok=True)
    fig, ax = plt.subplots(figsize=(8, 4))
    for k, (lab, col) in enumerate((("BREAK", "#6a1b9a"), ("HELD", "#1565c0"))):
        v = [t["rvol"] for t in touches if t["outcome"] == lab and t["rvol"] is not None]
        rr = random.Random(k)
        ax.scatter([k + rr.uniform(-0.15, 0.15) for _ in v], v, s=14, color=col, alpha=0.7, label=f"{lab} (n={len(v)})")
        if v:
            ax.hlines(S.median(v), k - 0.3, k + 0.3, color=col, lw=2)
    ax.set_xticks([0, 1], ["bar broke the level", "bar touched, level held"])
    ax.set_ylabel("volume / same-slot average (20)")
    ax.set_title("QQQ 4h + weekly level touches: volume on breaks vs holds")
    ax.legend(fontsize=8)
    fig.tight_layout(); fig.savefig(OUT / "charts/volume_break_vs_hold.png", dpi=110); plt.close(fig)

    mins = [b["retest"]["minutes_after_break"] / 390 for b in breaks if b["retest"]]
    fig, ax = plt.subplots(figsize=(8, 3.6))
    ax.hist(mins, bins=20, color="#1565c0")
    ax.set_xlabel("sessions from break to first retest (390 min = 1 session)")
    ax.set_ylabel("breaks")
    ax.set_title(f"Time to retest ({len(mins)} of {len(breaks)} breaks retested)")
    fig.tight_layout(); fig.savefig(OUT / "charts/time_to_retest.png", dpi=110); plt.close(fig)

    r = res["run"]
    life_n = r["lifecycle_reach"][0] is not None
    vals = [len(breaks), sum(1 for b in breaks if b["retest"]), sum(1 for b in breaks if b["retest"] and b["retest"]["held"]),
            sum(1 for b in breaks if b["run"] and b["run"].get("reached"))]
    fig, ax = plt.subplots(figsize=(8, 3.6))
    ax.barh(["breaks", "retested", "retest held", "reached next level"][::-1], vals[::-1], color="#2e7d32")
    for y, v in enumerate(vals[::-1]):
        ax.text(v, y, f" {v}", va="center")
    ax.set_title("Break to next level funnel" + ("" if life_n else " (no runs)"))
    fig.tight_layout(); fig.savefig(OUT / "charts/run_funnel.png", dpi=110); plt.close(fig)


def fmt(w):
    if not w or w[0] is None:
        return "n/a"
    return f"{w[0]:.0%} ({w[1]:.0%}–{w[2]:.0%})"


def report(res):
    v = res["volume_touch_bars"]
    r = res["retest"]
    run = res["run"]
    hp = res["holm"]
    rows = "".join(f"<tr><td>{html.escape(k)}</td><td>{'n/a' if p is None else f'{p:.3f}'}</td>"
                   f"<td>{'n/a' if hp.get(k) is None else f'{hp[k]:.3f}'}</td></tr>" for k, p in res["p_values"].items())
    md = v["median_diff_cluster_ci"]
    (OUT / "STAGE2.html").write_text(f"""<!doctype html><meta charset="utf-8"><title>Level atlas stage 2</title>
<style>body{{font:14px system-ui;margin:16px;max-width:900px;background:#fff;color:#111}}img{{max-width:100%}}td,th{{padding:3px 8px;border-bottom:1px solid #ddd;text-align:left}}</style>
<h1>QQQ level atlas, stage 2 (descriptive)</h1>
<p>Levels: DEFINITIONS v2 (4h and weekly), QQQ 2024-11-04..2026-11-25. Counts: {html.escape(json.dumps(res['counts']['levels']))} levels,
{html.escape(json.dumps(res['counts']['breaks']))} breaks. Nothing here is a trading rule or validation.</p>
<h2>1. Volume needed to break</h2>
<p>Touch bars that broke the level: median volume ratio {v['median_break']}, n={v['n_break']}. Touch bars where it held: {v['median_held']}, n={v['n_held']}.
Difference {md['diff']} (level-clustered 95% CI {md['lo']} to {md['hi']}).</p>
<p>Share at or above 1.5x: breaks {fmt(v['share_at_or_above']['1.5']['break'])}, holds {fmt(v['share_at_or_above']['1.5']['held'])}.
At or above 2x: breaks {fmt(v['share_at_or_above']['2.0']['break'])}, holds {fmt(v['share_at_or_above']['2.0']['held'])}.</p>
<img src="charts/volume_break_vs_hold.png" alt="volume on breaks vs holds">
<h2>2. Retest</h2>
<p>Retested: {fmt(r['retested'])} of {r['breaks']} breaks. Minutes to retest: {html.escape(json.dumps(r['minutes']))}. Held: {fmt(r['held'])}.</p>
<img src="charts/time_to_retest.png" alt="time to retest">
<h2>3. Run to the next level</h2>
<p>Reached (lifecycle): {fmt(run['lifecycle_reach'])}. After a held retest: {fmt(run['retest_held'])}; otherwise: {fmt(run['no_held_retest'])}.
First passage within {run['first_passage']['horizon_sessions']} sessions: {run['first_passage']['observed_reach']} reached of {run['first_passage']['n']},
against {run['first_passage']['expected_reach_random']:.2f} expected from random starts with the same distances.</p>
<img src="charts/run_funnel.png" alt="run funnel">
<h2>p-values</h2><table><tr><th>test</th><th>p</th><th>Holm</th></tr>{rows}</table>
<h2>Limits</h2><ul>{''.join(f'<li>{html.escape(x)}</li>' for x in res['limits'])}</ul>
""")


if __name__ == "__main__":
    raise SystemExit(main())
