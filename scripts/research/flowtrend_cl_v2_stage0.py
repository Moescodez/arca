#!/usr/bin/env python3
"""FLOWTREND-CL-v2 stage 0 (Sleeve B): the counts-only gate. Outcome-blind, recorded once.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_cl_v2_stage0.py                      # main session only
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_cl_v2_stage0.py --synthetic --out DIR  # tests only

This is v1's stage-0 script (scripts/research/flowtrend_cl_stage0.py, pinned and unchanged) run under the v2 names:
its engine reference is src/research/flowtrend_cl_v2, so the session calendar drops the vendor-flagged dates, the
registration, pins and receipts checked are v2's, and the result is recorded as FLOWTREND-CL-v2-STAGE0 and saved to
reports/research/flowtrend_cl/STAGE0_v2.json. The gate, the counts and the simulator lock are v1's code.

The real path refuses unless the frozen v2 spec and every pinned file match, FLOWTREND-CL-v2 is registered with that
spec's hash, all twelve frozen chunks have a v2 receipt and a matching file, and no v2 stage-0 result is recorded yet.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import flowtrend_cl_v2 as ft  # noqa: E402

base = ft.v1_script(ROOT, "flowtrend_cl_stage0", "_flowtrend_cl_v2_stage0_base")
base.OUT = ROOT / "reports/research/flowtrend_cl/STAGE0_v2.json"
base.SOURCE = "scripts/research/flowtrend_cl_v2_stage0.py"
synthetic, real, main = base.synthetic, base.real, base.main

if __name__ == "__main__":
    raise SystemExit(main())
