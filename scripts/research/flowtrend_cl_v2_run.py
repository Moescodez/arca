#!/usr/bin/env python3
"""FLOWTREND-CL-v2 (Sleeve B): the one discovery run. One counted trial.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_cl_v2_run.py                      # main session only
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_cl_v2_run.py --synthetic --out DIR  # tests only

This is v1's run script (scripts/research/flowtrend_cl_run.py, pinned and unchanged) run under the v2 names: its
engine reference is src/research/flowtrend_cl_v2, so the session calendar drops the vendor-flagged dates, the
registration, pins, receipts and stage-0 result checked are v2's, the outcome is recorded for FLOWTREND-CL-v2 and the
files go to reports/research/flowtrend_cl/run_v2/. The simulator, statistic, verdict and report are v1's code.

The real path refuses unless the frozen v2 spec and every pinned file match, FLOWTREND-CL-v2 is registered with that
spec's hash, all twelve frozen chunks have a v2 receipt and a matching file, the recorded v2 stage-0 result permits
the run (RUN, or OWNER_DECIDES with the owner's recorded go FLOWTREND-CL-v2-STAGE0-OWNER-GO), stage 0's counts
reproduce, and no v2 run has started before. SUPPORTED_IN_DISCOVERY is not validation.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import flowtrend_cl_v2 as ft  # noqa: E402

base = ft.v1_script(ROOT, "flowtrend_cl_run", "_flowtrend_cl_v2_run_base")
base.OUT = ROOT / "reports/research/flowtrend_cl/run_v2"
base.SOURCE = "scripts/research/flowtrend_cl_v2_run.py"
synthetic, real, main = base.synthetic, base.real, base.main

if __name__ == "__main__":
    raise SystemExit(main())
