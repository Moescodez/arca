#!/usr/bin/env python3
"""G5 result supersession (owner request 2026-11-17). DRY RUN by default, on a temporary copy of the registry.

    .venv/bin/python scripts/research/propose_g5_supersession.py                       # dry run: prints the event and its effects
    .venv/bin/python scripts/research/propose_g5_supersession.py --write --approved-by "<owner words>"   # only after approval

The causal-coverage audit (GOLD-SESSIONS-V1-CAUSAL-COVERAGE-DIAG-1, findings GOLD-SESSIONS-V1-CAUSAL-COVERAGE-FINDINGS-1)
superseded G5's saved result (+$57.32 on 21 trades) with -$145.60 on 22 trades; its classification INSUFFICIENT_SAMPLE is
unchanged. So the result is superseded (experiment_outcome_correction), not the disposition. Append-only; edits nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as reg  # noqa: E402

G5 = {'strategy_id': 'TF-GOLD-SESSION-G5-v1',
      'experiment_id': 'b7c8cfcddb94cc381109d0f635d823aeae417f32e252a9198b542f622a06d915',
      'registration_event_id': 'fdfe61dfcc4a0b2621498cdc435808bca2755232fda555000c9aae8b526ca54b',
      'outcome_event_id': '852c8e2ab6527895fce3c82165daa294168fbc304287ca1d4e7d71757104fa97',
      'superseded_result_sha256': '7929a0692d3f7e9261daaabd79698fe4127d5d14c6b94dd8b26776c1b56e9dda',
      'spec_sha256': '20e63fb53d30c911bf001a8fd3a90e0a02b22a92bf8de4b09612d797acd50749'}
DIAG = {'outcome_event_id': 'b3c6ceab5e5b19be49abfcf10643302780dff6902ba16fe2f962a901fd4a14f7',
        'strategy_id': 'TF-GOLD-SESSIONS-V1-CAUSAL-COVERAGE-DIAG-1',
        'result_sha256': 'cc2716af4cdd485bfd4a27e33fe4c329276632c34d1a12aa0d272bbd1a3e762f',
        'results_file': 'reports/futures/claude_research/gold_causal_coverage_v1/results.json',
        'results_file_sha256': '03a44589c30105b4779e74f232f88cc72d529ae85833e2c06a6c142426ed431f',
        'findings_event_id': '6d4d1d391fda6085ac1bf65bcff0016f6c09669b071e2673a0db413ec2d5b0c7'}


def check_sources(rows):
    by_id = {r.get('event_id'): r for r in rows}
    problems = []
    o = by_id.get(G5['outcome_event_id'])
    if not o or o.get('result_sha256') != G5['superseded_result_sha256'] or o.get('experiment_id') != G5['experiment_id']:
        problems.append('G5 outcome event or its result hash does not match')
    d = by_id.get(DIAG['outcome_event_id'])
    if not d or d.get('result_sha256') != DIAG['result_sha256'] or 'G5' not in (d.get('outcome') or {}).get('invalidated', []):
        problems.append('diagnostic outcome does not list G5 as invalidated')
    f = by_id.get(DIAG['findings_event_id'])
    if not f or (f.get('payload') or {}).get('per_hypothesis', {}).get('G5', {}).get('verdict') != 'INVALIDATED':
        problems.append('findings decision does not mark G5 INVALIDATED')
    if hashlib.sha256((ROOT/DIAG['results_file']).read_bytes()).hexdigest() != DIAG['results_file_sha256']:
        problems.append('diagnostic results file hash changed')
    if any(r.get('event_type') == 'experiment_outcome_correction' and r.get('superseded_result_sha256') == G5['superseded_result_sha256'] for r in rows):
        problems.append('a correction for this result already exists (would duplicate)')
    return problems


def event(approved_by):
    body = ['g5-causal-coverage-supersession', G5['experiment_id'], G5['superseded_result_sha256'], DIAG['results_file_sha256']]
    return {'event_id': hashlib.sha256(json.dumps(body).encode()).hexdigest(),
            'event_type': 'experiment_outcome_correction',
            'experiment_id': G5['experiment_id'], 'strategy_id': G5['strategy_id'], 'spec_sha256': G5['spec_sha256'],
            'status': 'SUPERSEDED_CAUSAL_COVERAGE',
            'superseded_outcome_event_id': G5['outcome_event_id'], 'superseded_result_sha256': G5['superseded_result_sha256'],
            'replacement_result_sha256': DIAG['results_file_sha256'], 'replacement_outcome_event_id': DIAG['outcome_event_id'],
            'replacement_strategy_id': DIAG['strategy_id'], 'findings_event_id': DIAG['findings_event_id'],
            'reason': ('Causal-coverage audit: the saved G5 net of +$57.32 (21 trades) is superseded by -$145.60 (22 trades) under the '
                       'causal rule (sign change, the pre-registered materiality test). Classification INSUFFICIENT_SAMPLE unchanged; '
                       'the disposition stands. Saved results are preserved.'),
            'source': DIAG['results_file'], 'source_sha256': DIAG['results_file_sha256'],
            'approved_by': approved_by, 'recorded_at': datetime.now(timezone.utc).isoformat(), 'broker_execution_enabled': False}


def snapshot():
    from src.paper_execution import forward_versions as fv
    from src.research.research_index import build
    rows = reg.read_registry()
    idx = build(rows)
    return {'validity': {r['experiment_id']: (r['validity'], r['latest_status']) for r in idx},
            'multiple_testing': reg.registry_multiple_testing(), 'forward_v2': sorted(fv.registrations(rows, fv.V2))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--approved-by')
    a = ap.parse_args()
    rows = reg.read_registry()
    problems = check_sources(rows)
    if problems:
        print('REFUSED:', problems)
        return 1
    if a.write:
        if not a.approved_by:
            print('REFUSED: --write needs --approved-by with the owner\'s approval words')
            return 1
        ev = event(a.approved_by)
        added = reg.append_event(ev)
        print(json.dumps({'written': bool(added), 'event_id': ev['event_id']}, indent=1))
        return 0
    real = Path(reg.PATH)
    real_sha = hashlib.sha256(real.read_bytes()).hexdigest()
    tmp = Path(tempfile.mkdtemp())/'experiment_registry.jsonl'
    shutil.copy2(real, tmp)
    reg.PATH = tmp
    try:
        before = snapshot()
        ev = event('DRY RUN (not approved)')
        reg.append_event(ev)
        after = snapshot()
        chain_ok, prev = True, '0' * 64
        for line in tmp.read_text().splitlines():
            row = json.loads(line)
            chain_ok &= row['previous_checksum'] == prev and reg._hash({k: v for k, v in row.items() if k != 'event_checksum'}) == row['event_checksum']
            prev = row['event_checksum']
    finally:
        reg.PATH = real
    changed = {k: (before['validity'].get(k), after['validity'].get(k)) for k in after['validity'] if before['validity'].get(k) != after['validity'].get(k)}
    print(json.dumps({'event': {k: v for k, v in ev.items() if k != 'recorded_at'},
                      'dry_run_on_temporary_copy': str(tmp), 'chain_valid_after_append': chain_ok,
                      'validity_changes': changed, 'multiple_testing_unchanged': before['multiple_testing'] == after['multiple_testing'],
                      'mnq_c1_forward_v2_unchanged': before['forward_v2'] == after['forward_v2'],
                      'real_registry_untouched': hashlib.sha256(real.read_bytes()).hexdigest() == real_sha}, indent=1, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
