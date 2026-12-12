#!/usr/bin/env python3
"""Offline engineering verification of the G1 Pine translation (not a trial). Writes sealed evidence.

    .venv/bin/python scripts/research/verify_g1_parity_offline.py

1. Static look-ahead check of the registered Pine.
2. Independent causal verification: the Python mirror of the Pine logic on ARCA's hash-checked MGC snapshot must
   reproduce ARCA's 99 reference signals exactly, give the same decision for all 238 eligible sessions, and show
   every input complete before its signal.
3. Negative control: four injected faults must all be detected by the comparison.
"""
import copy
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import g1_parity as gp, pine_lookahead as la, tradingview_presets as tp  # noqa: E402

OUT = ROOT/'reports/research/tradingview_g1_parity'


def main() -> int:
    preset = tp.get('TV-MGC-G1-PARITY-v1')
    static = la.static_check(preset.source.read_text())
    ref = gp.reference()
    m = gp.mirror()
    r = gp.compare(m['signals'], ref)
    res = json.loads((ROOT/ref['source_result']).read_text())
    sig = {'FILLED', 'RISK_OR_LIQUIDITY_CAP', 'LIQUIDITY_CAP_REJECTED'}
    arca = {d['session']: ('SIGNAL' if d['reason'] in sig else d['reason']) for d in res['decisions'] if d['reason'] != 'GAP_RULE'}
    decision_diffs = [s for s in arca if arca[s] != m['decisions'].get(s)]
    bad = copy.deepcopy(m['signals'])
    bad[0]['signal_end_ms'] += 300000; bad[1]['plan_stop'] += 0.1; bad[2]['direction'] *= -1; del bad[3]
    neg = gp.compare(bad, ref)
    detected = sum(1 for x in neg['rows'] if not x['match']) + len(neg['missing'])
    ok = static['clean'] and r['verdict'] == 'PARITY_PASS' and not r['causal_problems'] and not decision_diffs and detected == 4
    out = {'id': preset.id, 'kind': 'engineering_verification', 'not_a_trial': True, 'g1_verdict_unchanged': 'CLOSED_NO_TIMING_EDGE',
           'at': time.time(), 'pine_sha256': preset.source_sha256, 'reference_sha256': hashlib.sha256(gp.REFERENCE.read_bytes()).hexdigest(),
           'snapshot_sha256': m['snapshot_sha256'], 'static_lookahead': static,
           'mirror': {'verdict': r['verdict'], 'reference_signals': r['reference_signals'], 'exact': r['exact'], 'missing': r['missing'],
                      'extra': r['extra'], 'causal_problems': r['causal_problems'], 'sessions_compared': len(arca),
                      'decision_differences': decision_diffs},
           'negative_control': {'injected': 4, 'detected': detected, 'verdict': neg['verdict']},
           'result': 'VERIFIED' if ok else 'FAILED',
           'scope': 'Translation verified on ARCA data. TradingView data (MGC1! roll, history) is checked only by the native run.'}
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT/'offline_verification.json'
    path.write_text(json.dumps(out, indent=1))
    (OUT/'offline_verification.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest())
    print(json.dumps({k: out[k] for k in ('result', 'mirror', 'negative_control')}, indent=1)[:900])
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
