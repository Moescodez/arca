"""QQQ-SUPPORT-BREAK-v2-TV: v1's tested study with the VIX features taken from TradingView (CBOE:VIX, computed
server-side by tradingview/pine/research/arca_vix_flags_v1.pine; only the two daily flags leave TradingView).
Owner 2026-11-29: "go TradingView v2". Census, then the single run.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/qqq_support_break_run.py --approved
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import random
import sys
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

SPEC = ROOT / "docs/research/qqq_support_break/SPEC_v2_TV.json"
OUT = ROOT / "reports/research/qqq_support_break_v2_tv"
FLAGS = ROOT / "reports/research/qqq_support_break_v2_tv/VIX_FLAGS_TV.json"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def preflight():
    h = sha(SPEC)
    if h != (SPEC.parent / "SPEC_v2_TV.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs")
    spec = json.loads(SPEC.read_text())
    for p, want in spec["code_sha256"].items():
        if sha(ROOT / p) != want:
            raise SystemExit(f"code changed: {p}")
    from src.research.experiment_registry import read_registry
    regs = {r["strategy_id"] for r in read_registry() if r["event_type"] == "experiment_registration" and r.get("spec_sha256") == h}
    if set(spec["registry_ids"]) - regs:
        raise SystemExit("not registered")
    if not FLAGS.exists():
        raise SystemExit("VIX flags not extracted yet")
    if (OUT / "RESULT.json").exists():
        raise SystemExit("RESULT.json exists: runs once")
    return spec, h


def q(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, int(p * len(v)))] if v else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--approved", action="store_true")
    if not ap.parse_args(argv).approved:
        raise SystemExit("needs --approved")
    spec, spec_sha = preflight()
    import numpy as np
    from zoneinfo import ZoneInfo
    from src.data_acquisition.protected import assert_permitted
    from src.research import qqq_indicators_mtf as I
    from src.research import qqq_mtf_data as D
    from src.research import qqq_support_break as S

    assert_permitted("QQQ", date(2024, 11, 4), date(2026, 11, 26), release="QQQ-2026-PATTERN-EXPLORATION-v1")
    ses = D.minutes_by_session(D.read_pages(), "2024-11-04", "2026-11-26")
    adm, _ = D.admit(ses)
    agg = D.aggregate(ses, adm)
    et = ZoneInfo("America/New_York")
    flags = json.loads(FLAGS.read_text())["flags"]          # {date: {"VIX_HIGH": bool|None, "VIX_UP": bool|None}}
    S.vix_state = lambda _vix, day: flags.get(day, {"VIX_HIGH": None, "VIX_UP": None})
    vix = []
    fam_bars = {"INTRA": agg["5m"], "SWING": [{**b, "session": "ALL", "minute": -1} for b in agg["1h"]], "POSITION": agg["1D"]}

    events = []
    for fam, bars in fam_bars.items():
        atr = D.atr14(bars)
        ind = I.indicators(bars)
        wt = S.wedge_armed(bars)
        lv = S.level_schedule(fam, bars, agg["1D"], agg["1W"])
        for ev in S.touches(fam, bars, lv, atr):
            ev["features"] = S.features(fam, bars, ind, wt, ev["touch_index"], vix)
            events.append(ev)

    # ---- census: counts only ----
    census = defaultdict(lambda: defaultdict(int))
    for ev in events:
        census[ev["family"]]["touches"] += 1
        census[ev["family"]][f"score_{ev['features']['SCORE']}"] += 1
        for k, v in ev["features"].items():
            if v is True:
                census[ev["family"]][k] += 1
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "CENSUS.json").write_text(json.dumps({k: dict(v) for k, v in census.items()}, indent=1))

    # ---- outcomes ----
    res = {"study": S.STUDY_ID, "spec_sha256": spec_sha, "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "sessions": len(adm), "families": {}}
    pvals = {}
    for fam in fam_bars:
        evs = [e for e in events if e["family"] == fam]
        resolved = [e for e in evs if e["break"] in ("BREAK", "REJECT")]
        brk = [e for e in evs if e["break"] == "BREAK"]
        fol = [e for e in brk if e.get("follow") in ("REACHED", "RECLAIMED")]
        fr = {"touches": len(evs), "breaks": len(brk), "rejects": sum(e["break"] == "REJECT" for e in evs),
              "no_resolution": sum(e["break"] == "NONE" for e in evs),
              "break_rate_of_resolved": len(brk) / len(resolved) if resolved else None,
              "follow_reached_rate": sum(e["follow"] == "REACHED" for e in fol) / len(fol) if fol else None,
              "follow_resolved": len(fol), "synthetic_next_share": mean(e["next_synthetic"] for e in brk) if brk else None,
              "retest_share_of_breaks": mean(e["retest"] for e in brk) if brk else None}
        tb = [e["touch_to_break_minutes"] for e in brk]
        tn = [e["break_to_next_minutes"] for e in brk if e.get("follow") == "REACHED"]
        fr["timing_minutes"] = {"touch_to_break": {"median": q(tb, .5), "p25": q(tb, .25), "p75": q(tb, .75)},
                                "break_to_next_support": {"median": q(tn, .5), "p25": q(tn, .25), "p75": q(tn, .75)}}
        # retest vs no retest follow-through
        for flag in (True, False):
            g = [e for e in fol if e["retest"] is flag]
            fr[f"follow_reached_rate_retest_{flag}"] = sum(e["follow"] == "REACHED" for e in g) / len(g) if g else None
            fr[f"n_retest_{flag}"] = len(g)
        # feature splits
        splits = {}
        for feat in sorted({k for e in evs for k in e["features"] if k != "SCORE"}):
            for outc, pop, hit in (("BREAK", resolved, lambda e: e["break"] == "BREAK"), ("FOLLOW", fol, lambda e: e["follow"] == "REACHED")):
                yes = [e for e in pop if e["features"].get(feat) is True]
                no = [e for e in pop if e["features"].get(feat) is False]
                if not yes or not no:
                    continue
                ry, rn = sum(map(hit, yes)) / len(yes), sum(map(hit, no)) / len(no)
                p = S.two_prop_p(sum(map(hit, yes)), len(yes), sum(map(hit, no)), len(no))
                key = f"{fam}|{feat}|{outc}"
                splits[key] = {"with_n": len(yes), "without_n": len(no), "with_rate": ry, "without_rate": rn, "diff": ry - rn, "p": p}
                if p is not None:
                    pvals[key] = p
        fr["feature_splits"] = splits
        # score buckets
        fr["by_score"] = {str(sc): {"resolved": len(g := [e for e in resolved if e["features"]["SCORE"] == sc]),
                                    "break_rate": (sum(e["break"] == "BREAK" for e in g) / len(g)) if g else None}
                          for sc in range(6)}
        # logistic model: fit before SPLIT_DATE, score after
        feats = spec["model_features"]
        def mat(rows):
            X = np.array([[1.0 if r["features"].get(f) is True else 0.0 for f in feats] for r in rows])
            y = np.array([1.0 if r["break"] == "BREAK" else 0.0 for r in rows])
            return X, y
        tr = [e for e in resolved if e["date"] < S.SPLIT_DATE]
        te = [e for e in resolved if e["date"] >= S.SPLIT_DATE]
        if len(tr) >= 50 and len(te) >= 30:
            Xtr, ytr = mat(tr); Xte, yte = mat(te)
            w = S.logistic_fit(Xtr, ytr)
            sc = S.predict(w, Xte)
            a = S.auc(yte, sc)
            rng = np.random.default_rng(7)
            boots = []
            for _ in range(1000):
                ix = rng.integers(0, len(yte), len(yte))
                v = S.auc(yte[ix], sc[ix])
                if v is not None:
                    boots.append(v)
            fr["model"] = {"features": feats, "coef": dict(zip(["intercept"] + feats, map(float, w))), "train_n": len(tr), "test_n": len(te),
                           "test_auc": a, "test_auc_ci95": [float(np.quantile(boots, .025)), float(np.quantile(boots, .975))] if boots else None,
                           "test_base_rate": float(yte.mean())}
        else:
            fr["model"] = {"note": "too few resolved touches for the time split", "train_n": len(tr), "test_n": len(te)}
        # entries
        rng = random.Random(20261129)
        atr = D.atr14(fam_bars[fam])
        pools = S.twin_pools(fam, fam_bars[fam], atr)
        ent = {"E1": [], "E2": []}
        for e in brk:
            t1 = S.entry_trade(fam, fam_bars[fam], e["break_index"], e["L"], e["atr"], e["next_support"])
            if t1:
                tw = S.twins(fam, fam_bars[fam], atr, e["break_index"], t1["stop_atr"], t1["target_atr"], rng, pools)
                ent["E1"].append({**t1, "date": e["date"], "retest": e["retest"], "twin_mean_R": mean(tw) if tw else None})
            if "e2_signal_index" in e:
                t2 = S.entry_trade(fam, fam_bars[fam], e["e2_signal_index"], e["L"], e["atr"], e["next_support"])
                if t2:
                    ent["E2"].append({**t2, "date": e["date"]})
        def summ(v):
            if not v:
                return {"n": 0}
            d = {"n": len(v), "mean_net_R": mean(x["net_R"] for x in v), "mean_stress_R": mean(x["stress_R"] for x in v),
                 "hit_target": mean(x["reason"] == "TARGET" for x in v)}
            tw = [x["twin_mean_R"] for x in v if x.get("twin_mean_R") is not None]
            if tw:
                d["twin_mean_R"] = mean(tw)
            return d
        fr["entries"] = {"E1_all": summ(ent["E1"]), "E1_no_retest": summ([x for x in ent["E1"] if not x["retest"]]),
                         "E1_with_retest": summ([x for x in ent["E1"] if x["retest"]]), "E2_retest_entry": summ(ent["E2"])}
        res["families"][fam] = fr
    adj = S.holm(pvals)
    for fam in res["families"].values():
        for k, v in fam["feature_splits"].items():
            v["holm"] = adj.get(k)
    res["holm_family"] = len(pvals)
    res["significant_features"] = sorted(k for k, v in adj.items() if v < 0.05)
    res["vix_flags_sha256"] = sha(FLAGS)
    res["vix_flag_coverage"] = {"touch_dates": len({e["date"] for e in events}),
                                "touch_dates_with_flags": sum(1 for d in {e["date"] for e in events} if d in flags and flags[d]["VIX_HIGH"] is not None)}
    (OUT / "RESULT.json").write_text(json.dumps(res, indent=1, default=float))
    (OUT / "EVENTS.json").write_text(json.dumps(events, default=float))
    print(json.dumps({f: {k: v[k] for k in ("touches", "breaks", "break_rate_of_resolved", "follow_reached_rate", "retest_share_of_breaks")}
                      for f, v in res["families"].items()}, indent=1, default=float))
    print("holm family", len(pvals), "significant:", res["significant_features"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
