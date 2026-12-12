#!/usr/bin/env python3
"""Build the G1 TradingView parity Pine and its reference from ARCA's saved G1 evidence (deterministic).

    .venv/bin/python scripts/research/build_g1_parity_pine.py

Engineering verification only (owner, 2026-11-16): G1 stays CLOSED_NO_TIMING_EDGE; this is not a new trial.
Inputs: reports/futures/claude_research/gold_sessions_v1/runs/TF-GOLD-SESSION-G1-v1/result.json (read-only) and
src/research/pine/arca_g1_tv_parity_v1.template.pine. Outputs: src/research/pine/arca_g1_tv_parity_v1.pine and
src/research/pine/arca_g1_tv_parity_v1.reference.json (eligible sessions and the 99 reference signals).
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESULT = ROOT/'reports/futures/claude_research/gold_sessions_v1/runs/TF-GOLD-SESSION-G1-v1/result.json'
TEMPLATE = ROOT/'src/research/pine/arca_g1_tv_parity_v1.template.pine'
PINE = ROOT/'src/research/pine/arca_g1_tv_parity_v1.pine'
REF = ROOT/'src/research/pine/arca_g1_tv_parity_v1.reference.json'
SIGNAL_REASONS = ('FILLED', 'RISK_OR_LIQUIDITY_CAP', 'LIQUIDITY_CAP_REJECTED')   # a signal existed; only sizing differed


def main() -> int:
    raw = RESULT.read_bytes()
    result = json.loads(raw)
    decisions = result['decisions']
    eligible = sorted(d['session'] for d in decisions if d['reason'] != 'GAP_RULE')
    trades = {t['session']: t for t in result['trades']}
    signals = []
    for d in decisions:
        if d['reason'] in SIGNAL_REASONS:
            t = trades.get(d['session'], {})
            signals.append({'session': d['session'], 'reason': d['reason'], 'direction': d['direction'], 'signal_end': d['signal_end'],
                            'asia_high': d['asia_high'], 'asia_low': d['asia_low'], 'plan_entry': d['plan_entry'], 'plan_stop': d['plan_stop'],
                            'contract': t.get('contract'), 'entry': t.get('entry'), 'stop': t.get('initial_stop'), 'target': t.get('target'),
                            'exit': t.get('exit'), 'exit_reason': t.get('exit_reason'), 'exit_time': t.get('exit_time')})
    reasons = {}
    for d in decisions:
        reasons[d['reason']] = reasons.get(d['reason'], 0) + 1
    ref = {'id': 'TV-MGC-G1-PARITY-v1', 'kind': 'engineering_verification', 'not_a_trial': True,
           'source_result': str(RESULT.relative_to(ROOT)), 'source_result_sha256': hashlib.sha256(raw).hexdigest(),
           'source_spec': 'GOLD-SESSION-HYPOTHESES-v1 (src/backtest/gold/session_specs.py, session_hypotheses.G1)',
           'g1_verdict_unchanged': 'CLOSED_NO_TIMING_EDGE', 'arca_decisions': reasons, 'eligible_sessions': eligible,
           'signals': signals}
    dates = ', '.join(s.replace('-', '') for s in eligible)
    pine = TEMPLATE.read_text().replace('/*ELIGIBLE*/', dates).replace('/*COUNT*/', str(len(eligible)))
    if '/*' in pine.split('//@version=6', 1)[1].split('\n', 1)[0]:
        raise SystemExit('template placeholders left')
    PINE.write_text(pine)
    ref['pine_sha256'] = hashlib.sha256(PINE.read_bytes()).hexdigest()
    REF.write_text(json.dumps(ref, indent=1))
    print(f"eligible {len(eligible)}, reference signals {len(signals)}, pine sha {ref['pine_sha256'][:12]}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
