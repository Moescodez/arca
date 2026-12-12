#!/usr/bin/env python3
"""Build tradingview/pine/arca_d1_longer_v1_nq_h5val.pine: the frozen H5-PULLBACK-v1 rule on NQ 2013-01..2022-10.

    .venv/bin/python scripts/tradingview/build_d1_h5_validation.py

Rendered from the registered discovery template (scripts/tradingview/build_d1_longer_horizon.py, unchanged) with only
the title, window and audit flag of a new run copy; H4 and H6 signal creation is switched off ('false and ...') so the
validation run computes nothing for trials that were not promoted. H5 rules, fills, costs, rolls and twins are identical.
Window: signals from 2013-01-02; 'to' = 2022-10-28, the last trading day inside a tester range ending 2022-10-31 (the
reserved window starts 2022-11-01 and is never loaded). Warm-up from 2012-06 (consumed discovery data, no signals).
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts/tradingview'))
from build_d1_longer_horizon import render  # noqa: E402

OUT = ROOT/'tradingview/pine/arca_d1_longer_v1_nq_h5val.pine'
EDITS = [("    if not array.get(busy, 0)\n", "    if false and not array.get(busy, 0)\n"),
         ("    if not array.get(busy, 1)\n", "    if false and not array.get(busy, 1)\n"),
         ("if isNQ and inWin and not na(atr[1])\n", "if false and isNQ and inWin and not na(atr[1])\n")]

if __name__ == '__main__':
    txt = render('ARCA D1 validation NQ H5', 'NQ', '20130102', '20221028', 'false')
    for a, b in EDITS:
        assert txt.count(a) == 1, a
        txt = txt.replace(a, b)
    OUT.write_text(txt)
    print(OUT.relative_to(ROOT), hashlib.sha256(txt.encode()).hexdigest())
