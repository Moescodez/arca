"""QQQ-PATTERNS-MTF-v1: admission, outcome-blind census, then the single run (owner approval 2026-11-27, "approve 1–4").

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/qqq_patterns_mtf_run.py --approved

The run refuses when:
- the spec hash differs from SPEC_v1.sha256;
- pinned code has changed;
- the registrations are missing;
- a downloaded page differs from DOWNLOAD.json;
- RESULT.json already exists.

The census (CENSUS.json, counts only) is written before any outcome is computed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

SPEC = ROOT / "docs/research/qqq_patterns_mtf/SPEC_v1.json"
OUTDIR = ROOT / "reports/research/qqq_patterns_mtf_v1"
RELEASE = "QQQ-2026-PATTERN-EXPLORATION-v1"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def preflight() -> dict:
    spec_sha = sha(SPEC)
    if spec_sha != (SPEC.parent / "SPEC_v1.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs")
    spec = json.loads(SPEC.read_text())
    for path, want in spec["code_sha256"].items():
        if sha(ROOT / path) != want:
            raise SystemExit(f"code changed since freeze: {path}")
    from src.research.experiment_registry import read_registry
    regs = {r["strategy_id"] for r in read_registry() if r["event_type"] == "experiment_registration" and r.get("spec_sha256") == spec_sha}
    missing = sorted(set(spec["registry_ids"]) - regs)
    if missing:
        raise SystemExit(f"not registered: {missing}")
    dl = json.loads((OUTDIR / "DOWNLOAD.json").read_text())
    for name, h in dl["pages"].items():
        if sha(ROOT / "data/equity_qqq_2026_v1/raw/QQQ" / name) != h:
            raise SystemExit(f"downloaded page changed: {name}")
    if (OUTDIR / "RESULT.json").exists():
        raise SystemExit("RESULT.json exists: the study runs once")
    return {"spec": spec, "spec_sha256": spec_sha}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--approved", action="store_true")
    args = ap.parse_args(argv)
    if not args.approved:
        raise SystemExit("needs --approved")
    pf = preflight()
    spec = pf["spec"]
    from src.data_acquisition.protected import assert_permitted
    from src.research import qqq_mtf_data as D
    from src.research import qqq_patterns_mtf as Q

    first, last = spec["data"]["first"], spec["data"]["last"]
    assert_permitted("QQQ", date.fromisoformat(first), date.fromisoformat(last), release=RELEASE)
    sessions = D.minutes_by_session(D.read_pages(), first, last)
    admitted, refused = D.admit(sessions)
    bars = D.aggregate(sessions, admitted)
    admission = {"first": admitted[0], "last": admitted[-1], "admitted": len(admitted), "refused": refused,
                 "bars": {tf: len(b) for tf, b in bars.items()}}

    # ---- census (counts only, no outcome) ----
    detections = {tf: Q.detect(b) for tf, b in bars.items()}
    census = {"admission": admission, "by_timeframe": {}}
    for tf, det in detections.items():
        by = {}
        for w, start in Q.WINDOWS.items():
            evs = [e for e in det["events"] if e["date"] >= start]
            by[w] = {}
            for e in evs:
                by[w][e["pattern"]] = by[w].get(e["pattern"], 0) + 1
        census["by_timeframe"][tf] = {"armed_total_full_series": det["armed_by"], "confirmed_by_window": by,
                                      "states_full_series": det["states"]}
    OUTDIR.mkdir(parents=True, exist_ok=True)
    (OUTDIR / "CENSUS.json").write_text(json.dumps(census, indent=1))

    # ---- outcomes ----
    trades = {tf: Q.measure(bars[tf], detections[tf]["events"], tf) for tf in bars}
    cells, pr, ph = {}, {}, {}
    for w, start in Q.WINDOWS.items():
        for tf, ts in trades.items():
            for pat in sorted({t["pattern"] for t in ts}):
                key = f"{w}|{tf}|{pat}"
                s = Q.cell_stats([t for t in ts if t["pattern"] == pat and t["date"] >= start])
                cells[key] = s
                if w == Q.PRIMARY_WINDOW and s["events"] >= Q.MIN_EVENTS and s.get("p_excess_net_R") is not None:
                    pr[key], ph[key] = s["p_excess_net_R"], s["p_excess_hit"]
    fam = {**{k + "|R": v for k, v in pr.items()}, **{k + "|HIT": v for k, v in ph.items() if v is not None}}
    adj = Q.holm(fam)
    for key, s in cells.items():
        w = key.split("|")[0]
        if w == Q.PRIMARY_WINDOW:
            s["holm_R"], s["holm_hit"] = adj.get(key + "|R"), adj.get(key + "|HIT")
            s["verdict"] = Q.verdict(s, s["holm_R"], s["holm_hit"])
        else:
            s["verdict"] = "DESCRIPTIVE" if s["events"] >= Q.MIN_EVENTS else "INSUFFICIENT_SAMPLE"
    gaps = {tf: {st: sum(1 for t in ts if t["status"] == st) for st in ("TRADE", "ENTRY_GAPPED", "NO_NEXT_BAR")} for tf, ts in trades.items()}
    result = {"study": Q.STUDY_ID, "spec_sha256": pf["spec_sha256"], "release": RELEASE,
              "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "admission": admission,
              "holm_family_size": len(fam), "status_counts": gaps, "cells": cells,
              "trades": {tf: [t for t in ts if t["status"] == "TRADE"] for tf, ts in trades.items()}}
    (OUTDIR / "RESULT.json").write_text(json.dumps(result, default=float))
    prim = {k: v for k, v in cells.items() if k.startswith(Q.PRIMARY_WINDOW + "|")}
    summary = {"admitted_sessions": len(admitted), "holm_family": len(fam),
               "verdicts": {v: sum(1 for c in prim.values() if c["verdict"] == v) for v in
                            ("CANDIDATE", "ACCURACY_ONLY", "NO_INFORMATION", "INSUFFICIENT_SAMPLE")}}
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
