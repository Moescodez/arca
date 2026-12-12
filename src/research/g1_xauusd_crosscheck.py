"""TV-XAUUSD-G1-CROSSCHECK-v1: judge a native TradingView export against ARCA's registered XAUUSD reference.

Decision rule (registered before any XAUUSD signal; spec src/research/pine/tv_xauusd_g1_crosscheck_v1.spec.json):
agreement A = sessions where both sides signal with the same direction and signal-bar end / max(TradingView signals,
ARCA signals). CROSSCHECK_CONSISTENT if A >= 0.90 and no causal problems; CROSSCHECK_PARTIAL if 0.70 <= A < 0.90;
CROSSCHECK_INCONSISTENT otherwise. Price differences (Asia high/low, stop) are reported in ticks, descriptively.
Signals only: no economics. Spot XAUUSD is not a substitute for MGC.
"""
from __future__ import annotations

import json
import statistics
from pathlib import Path

from src.research import g1_parity as gp

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = ROOT/'src/research/pine/arca_g1_xauusd_crosscheck_v1.reference.json'
signals_from_export = gp.signals_from_export


def reference() -> dict:
    return json.loads(REFERENCE.read_text())


def compare(signals: list[dict], ref: dict | None = None) -> dict:
    import pandas as pd
    ref = ref or reference()
    want = {s['session']: s for s in ref['signals']}
    got = {s['session']: s for s in signals}
    agree, rows = 0, []
    ticks = {'asia_high': [], 'asia_low': [], 'plan_stop': []}
    for sess in sorted(set(want) & set(got)):
        a, b = want[sess], got[sess]
        same_dir = a['direction'] == b['direction']
        same_end = int(pd.Timestamp(a['signal_end']).value // 10**6) == b['signal_end_ms']
        agree += same_dir and same_end
        for f in ticks:
            ticks[f].append(round(abs(float(a[f]) - float(b[f])) / gp.TICK, 2))
        rows.append({'session': sess, 'direction_match': same_dir, 'signal_end_match': same_end})
    denom = max(len(want), len(got)) or 1
    A = agree / denom
    causal = gp.causal_check(signals)
    verdict = ('CROSSCHECK_CONSISTENT' if A >= 0.90 and not causal else
               'CROSSCHECK_PARTIAL' if A >= 0.70 else 'CROSSCHECK_INCONSISTENT')
    return {'verdict': verdict, 'agreement': round(A, 4), 'agreeing_signals': agree, 'reference_signals': len(want),
            'tradingview_signals': len(got), 'matched_sessions': len(rows), 'exact': agree,
            'missing': sorted(set(want) - set(got)), 'extra': sorted(set(got) - set(want)),
            'price_diff_ticks_median': {k: (statistics.median(v) if v else None) for k, v in ticks.items()},
            'rows': rows, 'causal_problems': causal}
