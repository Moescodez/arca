#!/usr/bin/env python3
"""LEVEL-DEPLETION feasibility gate: OUTCOME-BLIND census on owned, consumed development partitions (owner instruction
2026-11-18). Rules frozen beforehand in docs/research/level_depletion/FEASIBILITY_RULES_FROZEN.md (commit adeb2aa).

Reads NQ 2019-05-06..2022-10-21 (C1-hist-B admission, canonical hash checked) and GC 2018-07-02..2024-10-31 (GC admission
snapshot, hash checked; 08:20-13:30 ET). Runs the causal tracker; computes NO outcome (no break/hold label, no post-touch
excursion or return). Writes aggregate counts, dependence and power only to
docs/research/level_depletion/CENSUS_RESULT.json. No registry write.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/level_depletion_census.py
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/research"))
from src.data_acquisition import protected  # noqa: E402
from src.research.event_study import inference, power as P  # noqa: E402
from src.research.level_depletion import GC, NQ, LevelTracker  # noqa: E402

OUT = ROOT / "docs/research/level_depletion/CENSUS_RESULT.json"
RULES = ROOT / "docs/research/level_depletion/FEASIBILITY_RULES_FROZEN.md"
FORBIDDEN = ("break", "hold", "outcome", "mfe", "mae", "return", "pnl", "label", "success")


class Bar(NamedTuple):
    session: str
    contract: str
    et_minute: int
    open: float
    high: float
    low: float
    close: float
    volume: float


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def nq_bars():
    import c1_hist_b as S                                   # the admission script's own loaders (not edited)
    from src.research import c1_hist_b as B
    binding = json.loads(S.ADMISSION_V2.read_text())
    spec, _ = B.load_spec()
    cal = S.calendar(spec)
    S.raw_files_checked()
    adm = B.admit(B.load_raw(S.RAW, S.SYMBOLS), cal["scheduled_sessions"], cal["early_close"])
    frame, frame_sha = B.canonical(adm["frames"])
    if frame_sha != binding["canonical_bars"]["sha256"]:
        raise SystemExit("refused: NQ canonical bars differ from the admission binding")
    ev = set(binding["evaluation_sessions"])
    protected.assert_permitted("NQ", date.fromisoformat(min(frame.session_end_date)), date.fromisoformat(max(frame.session_end_date)))
    et = pd.to_datetime(frame.window_start, utc=True).dt.tz_convert("America/New_York") if "window_start" in frame else None
    mins = (et.dt.hour * 60 + et.dt.minute).to_numpy()
    bars = [Bar(str(s), str(c), int(t), float(o), float(h), float(l), float(cl), float(v))
            for s, c, t, o, h, l, cl, v in zip(frame.session_end_date, frame.selected_contract, mins, frame.open, frame.high,
                                               frame.low, frame.close, frame.volume)]
    return bars, ev, {"canonical_sha256": frame_sha, "admitted_sessions": len(set(frame.session_end_date)), "evaluation_sessions": len(ev)}


def gc_bars():
    adm = json.loads((ROOT / "reports/futures/claude_research/gold_gc_hist_v1/admission_history_v1.json").read_text())
    snap = ROOT / adm["snapshot"]
    if sha(snap) != adm["snapshot_sha256"]:
        raise SystemExit("refused: GC snapshot differs from its admission")
    f = pd.read_csv(snap)
    et = pd.to_datetime(f.ts_ns, unit="ns", utc=True).dt.tz_convert("America/New_York")
    f["m"] = et.dt.hour * 60 + et.dt.minute
    f = f[(et.dt.strftime("%Y-%m-%d") == f.session) & (f.m >= GC.open_minute) & (f.m < GC.close_minute)]
    sessions = sorted(set(f.session))
    protected.assert_permitted("GC", date.fromisoformat(sessions[0]), date.fromisoformat(sessions[-1]))
    bars = [Bar(s, c, int(t), float(o), float(h), float(l), float(cl), float(v))
            for s, c, t, o, h, l, cl, v in zip(f.session, f.contract, f.m, f.open, f.high, f.low, f.close, f.volume)]
    ev = set(sessions[20:])                                  # first 20 sessions are the tracker's warm-up
    return bars, ev, {"snapshot_sha256": adm["snapshot_sha256"], "sessions": len(sessions), "evaluation_sessions": len(ev)}


def census(bars, evaluation, window):
    tr = LevelTracker(window)
    events = []
    for b in bars:
        events += [e for e in tr.on_minute(b) if b.session in evaluation]
    prim = [e for e in events if not e["confluent"]]
    by_session = Counter(e["session"] for e in prim)
    levels = Counter((e["session"], e["level"]) for e in prim)
    half_atr = np.array([e["atr"] / 2 for e in prim])
    out = {"sessions_evaluated": len(evaluation), "events_all": len(events), "events_confluent_excluded": len(events) - len(prim),
           "events_primary": len(prim), "sessions_with_events": len(by_session),
           "events_per_session_with_events": {"mean": round(float(np.mean(list(by_session.values()))), 3),
                                              "median": float(np.median(list(by_session.values()))),
                                              "p90": float(np.quantile(list(by_session.values()), .9))},
           "events_per_session_all_sessions_mean": round(len(prim) / max(len(evaluation), 1), 3),
           "levels_touched": len(levels), "touches_per_touched_level_mean": round(float(np.mean(list(levels.values()))), 3),
           "by_family": dict(Counter(e["family"] for e in prim)), "by_side": dict(Counter(e["side"] for e in prim)),
           "touch_ordinal": {str(k): v for k, v in sorted(Counter(min(e["k"], 5) for e in prim).items())},
           "half_atr_5m_points_quantiles": {q: round(float(np.quantile(half_atr, q)), 4) for q in (.1, .25, .5, .75, .9)},
           "tests": {}}
    tests = {"H1": (lambda e: e["k"] >= 3, lambda e: e["k"] == 1),
             "H2": (lambda e: e["speed_tercile"] == 2, lambda e: e["speed_tercile"] == 0),
             "H3": (lambda e: e["rvol_tercile"] == 2, lambda e: e["rvol_tercile"] == 0)}
    for name, (treated, control) in tests.items():
        g = [e for e in prim if treated(e) or control(e)]
        x = np.array([1.0 if treated(e) else 0.0 for e in g])
        s = np.array([e["session"] for e in g])
        lv = np.array([f"{e['session']}|{e['level']}" for e in g])
        n1, n0 = int(x.sum()), int(len(x) - x.sum())
        per = Counter(s)
        m = float(np.mean(list(per.values()))) if per else 0.0
        rho_s = inference.icc_binary(x, s) if len(g) > 2 else 0.0
        rho_l = inference.icc_binary(x, lv) if len(g) > 2 else 0.0
        deff = 1 + (m - 1) * 0.2 * rho_s
        pw = P.power_two_proportions(.45, .525, n0 * .85, n1 * .85, alpha=.05 / 3, deff=deff)
        pw1 = P.power_two_proportions(.45, .525, n0 * .85, n1 * .85, alpha=.05 / 3, deff=1 + (m - 1) * 0.2)
        mdd = P.minimum_detectable_difference(.45, n0 * .85, n1 * .85, alpha=.05 / 3, deff=deff)
        out["tests"][name] = {"treated_events": n1, "comparison_events": n0, "independent_sessions": len(per),
                              "compared_events_per_session_m": round(m, 3), "condition_rho_within_session": round(rho_s, 4),
                              "condition_rho_within_level": round(rho_l, 4), "design_effect": round(deff, 4),
                              "kish_effective_events": round(len(g) / deff, 1), "power_at_7_5pp": round(pw, 4),
                              "power_sensitivity_rho_1": round(pw1, 4), "minimum_detectable_pp_80": round(100 * mdd, 2),
                              "passes_frozen_rule": bool(pw >= .80)}
    return out


def main():
    rules_sha = sha(RULES)
    res = {"kind": "LEVEL_DEPLETION_OUTCOME_BLIND_CENSUS", "rules_file_sha256": rules_sha,
           "post_touch_quantities_computed": False, "registry_writes": 0, "markets": {}}
    for name, loader, window in (("NQ", nq_bars, NQ), ("GC", gc_bars, GC)):
        bars, ev, prov = loader()
        res["markets"][name] = {"provenance": prov, **census(bars, ev, window)}
        del bars
    nq = res["markets"]["NQ"]["tests"]
    kept = [k for k, v in nq.items() if v["passes_frozen_rule"]]
    res["decision"] = {"nq_tests_kept": kept, "nq_tests_dropped": [k for k in nq if k not in kept],
                       "gc_underpowered": [k for k, v in res["markets"]["GC"]["tests"].items() if not v["passes_frozen_rule"]],
                       "verdict": "FEASIBLE" if kept else "NO-GO (UNDERPOWERED)"}
    res["written_at"] = datetime.now(timezone.utc).isoformat()
    text = json.dumps(res, indent=1, default=str)
    bad = [w for w in FORBIDDEN if f'"{w}' in text.lower()]
    if bad:
        raise SystemExit(f"refused: outcome-like keys in census output {bad}")
    OUT.write_text(text)
    print(text)


if __name__ == "__main__":
    main()
