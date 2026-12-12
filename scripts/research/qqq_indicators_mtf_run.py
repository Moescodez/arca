"""QQQ-INDICATORS-MTF-v1 (phase 2): census, then the single run (owner approval 2026-11-29, "approve phase 2").

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/qqq_indicators_mtf_run.py --approved
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import NormalDist, mean, stdev

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

SPEC = ROOT / "docs/research/qqq_indicators_mtf/SPEC_v1.json"
OUT = ROOT / "reports/research/qqq_indicators_mtf_v1"
P1 = ROOT / "reports/research/qqq_patterns_mtf_v1/RESULT.json"
RELEASE = "QQQ-2026-PATTERN-EXPLORATION-v1"
N = NormalDist()


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def preflight():
    h = sha(SPEC)
    if h != (SPEC.parent / "SPEC_v1.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs")
    spec = json.loads(SPEC.read_text())
    for p, want in spec["code_sha256"].items():
        if sha(ROOT / p) != want:
            raise SystemExit(f"code changed: {p}")
    if sha(P1) != spec["phase1_result_sha256"]:
        raise SystemExit("phase-1 RESULT.json changed")
    from src.research.experiment_registry import read_registry
    regs = {r["strategy_id"] for r in read_registry() if r["event_type"] == "experiment_registration" and r.get("spec_sha256") == h}
    if set(spec["registry_ids"]) - regs:
        raise SystemExit(f"not registered: {sorted(set(spec['registry_ids']) - regs)}")
    if (OUT / "RESULT.json").exists():
        raise SystemExit("RESULT.json exists: runs once")
    return spec, h


def welch_p(a, b):
    if len(a) < 2 or len(b) < 2:
        return None
    se = math.sqrt(stdev(a) ** 2 / len(a) + stdev(b) ** 2 / len(b))
    if se == 0:
        return None
    z = (mean(a) - mean(b)) / se
    return 2 * (1 - N.cdf(abs(z)))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--approved", action="store_true")
    if not ap.parse_args(argv).approved:
        raise SystemExit("needs --approved")
    spec, spec_sha = preflight()
    from src.data_acquisition.protected import assert_permitted
    from src.research import qqq_indicators_mtf as I
    from src.research import qqq_mtf_data as D
    from src.research import qqq_patterns_mtf as Q

    assert_permitted("QQQ", date.fromisoformat("2024-11-04"), date.fromisoformat("2026-11-26"), release=RELEASE)
    s = D.minutes_by_session(D.read_pages(), "2024-11-04", "2026-11-26")
    adm, _ = D.admit(s)
    bars = D.aggregate(s, adm)
    inds = {tf: I.indicators(b) for tf, b in bars.items()}
    sigs = {tf: I.signals(bars[tf], inds[tf], tf) for tf in bars}

    census = {tf: {f"{r}|{'LONG' if d == 1 else 'SHORT'}": {w: sum(1 for t in v if bars[tf][t]["date"] >= st) for w, st in Q.WINDOWS.items()}
                   for (r, d), v in sg.items()} for tf, sg in sigs.items()}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "CENSUS.json").write_text(json.dumps({"sessions": len(adm), "signals": census}, indent=1))

    # ---- part B ----
    trades, cells, fam = {}, {}, {}
    for tf in bars:
        S = I.Series(bars[tf], tf)
        for k, ((rule, d), idx) in enumerate(sorted(sigs[tf].items())):
            key = f"{tf}|{rule}|{'LONG' if d == 1 else 'SHORT'}"
            trades[key] = I.run_rule(S, idx, d, seed=20261129 + k)
    for key, ts in trades.items():
        for w, st in Q.WINDOWS.items():
            c = Q.cell_stats([t for t in ts if t["status"] == "TRADE" and t["date"] >= st])
            c["skipped_overlap"] = sum(1 for t in ts if t["status"] == "SKIPPED_OVERLAP")
            cells[f"{w}|{key}"] = c
            if w == Q.PRIMARY_WINDOW and c["events"] >= Q.MIN_EVENTS and c.get("p_excess_net_R") is not None:
                fam[f"{key}|R"] = c["p_excess_net_R"]
                if c.get("p_excess_hit") is not None:
                    fam[f"{key}|HIT"] = c["p_excess_hit"]
    adj = Q.holm(fam)
    for k, c in cells.items():
        w, key = k.split("|", 1)
        if w == Q.PRIMARY_WINDOW:
            c["holm_R"], c["holm_hit"] = adj.get(f"{key}|R"), adj.get(f"{key}|HIT")
            c["verdict"] = Q.verdict(c, c["holm_R"], c["holm_hit"])
            c["qualifies_v2_economics"] = bool(c["events"] >= Q.MIN_EVENTS and c["mean_net_R"] >= 0.10 and c["mean_stress_R"] >= 0.05)
        else:
            c["verdict"] = "DESCRIPTIVE" if c["events"] >= Q.MIN_EVENTS else "INSUFFICIENT_SAMPLE"

    # ---- part A (descriptive) ----
    p1 = json.loads(P1.read_text())
    part_a, pa = {}, {}
    for tf, ts in p1["trades"].items():
        two = [t for t in ts if t["date"] >= Q.WINDOWS[Q.PRIMARY_WINDOW]]
        by_pat = defaultdict(list)
        for t in two:
            by_pat[t["pattern"]].append(t)
        for pat, tt in by_pat.items():
            if len(tt) < Q.MIN_EVENTS:
                continue
            conds = [(t, I.conditions_at(inds[tf], bars[tf], t["confirm_index"], t["direction"], tf)) for t in tt]
            for cname in conds[0][1]:
                yes = [t["net_R"] for t, c in conds if c.get(cname) is True]
                no = [t["net_R"] for t, c in conds if c.get(cname) is False]
                yh = [float(t["target_first"]) for t, c in conds if c.get(cname) is True]
                nh = [float(t["target_first"]) for t, c in conds if c.get(cname) is False]
                key = f"{tf}|{pat}|{cname}"
                row = {"with_n": len(yes), "without_n": len(no),
                       "with_net_R": mean(yes) if yes else None, "without_net_R": mean(no) if no else None,
                       "with_hit": mean(yh) if yh else None, "without_hit": mean(nh) if nh else None}
                if len(yes) >= 15 and len(no) >= 15:
                    row["diff_net_R"] = row["with_net_R"] - row["without_net_R"]
                    row["p_two_sided"] = welch_p(yes, no)
                    if row["p_two_sided"] is not None:
                        pa[key] = row["p_two_sided"]
                part_a[key] = row
    adj_a = Q.holm(pa)
    for k, row in part_a.items():
        row["holm"] = adj_a.get(k)

    status = {k: {s_: sum(1 for t in v if t["status"] == s_) for s_ in ("TRADE", "SKIPPED_OVERLAP")} for k, v in trades.items()}
    (OUT / "RESULT.json").write_text(json.dumps({"study": I.STUDY_ID, "spec_sha256": spec_sha, "release": RELEASE,
        "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "sessions": len(adm), "holm_family_B": len(fam),
        "holm_family_A": len(pa), "status": status, "cells": cells, "part_a": part_a,
        "trades": {k: [t for t in v if t["status"] == "TRADE"] for k, v in trades.items()}}, default=float))
    prim = {k: c for k, c in cells.items() if k.startswith("2y|")}
    print(json.dumps({"B_family": len(fam), "A_family": len(pa),
                      "verdicts": {v: sum(1 for c in prim.values() if c["verdict"] == v) for v in ("CANDIDATE", "ACCURACY_ONLY", "NO_INFORMATION", "INSUFFICIENT_SAMPLE")},
                      "qualify_economics": [k for k, c in prim.items() if c.get("qualifies_v2_economics")],
                      "A_holm_below_0_05": [k for k, r in part_a.items() if r.get("holm") is not None and r["holm"] < 0.05]}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
