#!/usr/bin/env python3
"""FLOWTREND-CL-v1 stage 0 (Sleeve B): the counts-only gate. Outcome-blind, recorded once.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_cl_stage0.py                      # main session only
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_cl_stage0.py --synthetic --out DIR  # tests only

It counts eligible sessions, clean signals, twin candidates, the risk unit in ticks, bars removed by the EIA rule and
rolls, then reads the frozen line delta50 = 4.2 x sqrt(1/(0.8 n) + 1/N_tw), with N_tw = n^2 / sum of w_s^2 on twin
candidates (w_s = sum of 1/K_i over the signals with a twin candidate in session s): <= 0.20R RUN; > 0.25R WITHDRAW
(WITHDRAWN, NOT TESTED, zero outcome trials, bars kept); between, OWNER_DECIDES with no rule change.

It reads no fill, exit or price after a decision bar. The simulator is locked for the life of the process before any
data is read, and the bars are prepared without minute paths, so there is nothing to simulate with.

The real path refuses unless the frozen spec and every pinned file match, FLOWTREND-CL-v1 is registered with that
spec's hash, every raw chunk matches its acquisition receipt, and no stage-0 result is recorded yet.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import flowtrend_cl as ft  # noqa: E402

OUT = ROOT / "reports/research/flowtrend_cl/STAGE0_v1.json"
SOURCE = "scripts/research/flowtrend_cl_stage0.py"


def outside_repo(path: Path) -> Path:
    path = path.resolve()
    if path == ROOT or ROOT in path.parents:
        raise SystemExit("refused: --synthetic writes outside the repository only")
    return path


def synthetic(out: Path, seed: int, sessions: int) -> dict:
    out = outside_repo(out)
    prep = ft.prepare(ft.synthetic_minutes(seed=seed, sessions=sessions), with_minutes=False)
    rows = ft.eia_fallback_calendar(date.fromisoformat(str(prep.dates[0])), date.fromisoformat(str(prep.dates[-1])))
    result = {"synthetic": True, "seed": seed, **ft.stage0(ft.build_table(prep, rows), roll_bounds=None)}
    out.mkdir(parents=True, exist_ok=True)
    (out / "STAGE0_SYNTHETIC.json").write_text(json.dumps(ft.jsonable(result), indent=1) + "\n")
    return result


def real() -> dict:
    from src.backtest.gold import registry_events as events
    from src.research.experiment_registry import read_registry
    spec, digest = ft.verify_pins(ROOT)
    rows = read_registry()
    ft.require_registration(rows, digest)
    if ft.named_rows(rows, "research_decision", ft.STAGE0_EVENT) or OUT.exists():
        raise SystemExit("refused: stage 0 is already recorded; it is run once")
    raw = ft.verify_raw(ROOT, rows)
    prep = ft.prepare(ft.load_raw(ROOT / ft.RAW_REL), with_minutes=False)
    calendar = json.loads((ROOT / ft.CALENDAR_REL).read_text())
    result = {"spec_sha256": digest, "calendar_sha256": spec["calendar"]["sha256"], "raw_sha256": raw,
              **ft.stage0(ft.build_table(prep, calendar["rows"]))}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(ft.jsonable(result), indent=1) + "\n")
    gate = result["gate"]
    events.record("research_decision", ft.STAGE0_EVENT,
                  {"instrument": "CL", "sleeve": ft.SLEEVE, "for": ft.ID, "spec_sha256": digest, "verdict": gate["verdict"],
                   "n": gate.get("n"), "N_tw": gate.get("N_tw"), "delta50_R": gate.get("delta50_R"),
                   "roll_count": result["rolls"]["count"], "result_file": str(OUT.relative_to(ROOT)), "result_sha256": ft.sha(OUT),
                   "note": "Outcome-blind counts only: no fill, exit or later price was read. Not an outcome trial. "
                           "WITHDRAW means WITHDRAWN, NOT TESTED, zero outcome trials, bars kept."}, source=SOURCE)
    return result


def main(argv: list[str] | None = None) -> int:
    ft.lock_simulator()
    ap = argparse.ArgumentParser()
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--sessions", type=int, default=320)
    args = ap.parse_args(argv)
    if args.synthetic:
        if not args.out:
            raise SystemExit("--synthetic needs --out DIR")
        result = synthetic(Path(args.out), args.seed, args.sessions)
    else:
        result = real()
    print(json.dumps(ft.jsonable(result), indent=1))
    print("stage 0:", result["gate"]["verdict"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
