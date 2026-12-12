"""Record QQQ-PATTERNS-MTF-v1 outcomes (one per timeframe) and the disposition. Append-only. Owner 2026-11-28:
"write the registry entries and commit it, then phase 2"."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold import registry_events as EV  # noqa: E402
from src.research import experiment_registry as REG  # noqa: E402

RES = ROOT / "reports/research/qqq_patterns_mtf_v1/RESULT.json"
SPEC = ROOT / "docs/research/qqq_patterns_mtf/SPEC_v1.json"
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()


def main(argv=None) -> int:
    if not sha(RES).startswith("d8353cb25c339518"):
        raise SystemExit("RESULT.json changed since verification")
    r, spec_sha = json.loads(RES.read_text()), sha(SPEC)
    if r["spec_sha256"] != spec_sha:
        raise SystemExit("spec mismatch")
    cells = r["cells"]
    status = {"5m": "ONE_CANDIDATE_FAILS_QUALIFICATION", "15m": "NO_INFORMATION", "1h": "UNTESTED_DESIGN_ERROR",
              "4h": "NO_INFORMATION_MOSTLY_INSUFFICIENT", "1D": "INSUFFICIENT_SAMPLE", "1W": "INSUFFICIENT_SAMPLE"}
    for tf in ("5m", "15m", "1h", "4h", "1D", "1W"):
        prim = {k.split("|")[2]: v for k, v in cells.items() if k.startswith(f"2y|{tf}|")}
        outcome = {"study": "QQQ-PATTERNS-MTF-v1", "timeframe": tf, "window": "2y primary 2024-11-27..2026-11-26",
                   "trades": r["status_counts"][tf], "cells": {p: {k: v.get(k) for k in ("events", "target_first_rate", "twin_target_first_rate",
                   "mean_net_R", "mean_stress_R", "twin_mean_net_R", "excess_net_R", "holm_R", "holm_hit", "verdict")} for p, v in prim.items()},
                   "result_sha256": sha(RES)}
        if tf == "1h":
            outcome["note"] = "0 formations: the frozen spec reset formations each session, and a QQQ session has 7 one-hour bars"
        REG.record_spec_experiment_outcome(strategy_id=f"QQQ-PATTERNS-MTF-v1-{tf}", spec_sha256=spec_sha, outcome=outcome,
                                           status=status[tf], source="reports/research/qqq_patterns_mtf_v1/RESULT.json", recorded_at="2026-11-28")
    EV.record("research_decision", "QQQ-PATTERNS-MTF-v1-DISPOSITION-1", {
        "instrument": "QQQ", "spec_sha256": spec_sha, "result_sha256": sha(RES), "freeze_commit": "d878945d",
        "conclusion": "No chart pattern is profitable on QQQ after costs. 5m rising-wedge short beats matched random (+0.20R excess, Holm <0.001) but nets +0.048R (stress about 0; 2026 -0.009R): fails gates v2 qualification. 1h untested (design error). 1D/1W insufficient.",
        "consumed": "QQQ 2024-11-04..2026-11-26 for CAUSAL_PATTERNS_V2 patterns on all six timeframes (1h formations never formed, so 1h patterns remain unseen)",
        "not_permitted": "rerun, retune, or change exits/R/horizons on these windows",
        "next": "phase 2 (owner's chart indicators) as a new versioned spec; optional v2 for 1h cross-session",
        "write_up": "docs/research/qqq_patterns_mtf/RESULT_v1.md", "owner_approval": "2026-11-28: 'write the registry entries and commit it, then phase 2'"},
        source="docs/research/qqq_patterns_mtf/RESULT_v1.md")
    print("written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
