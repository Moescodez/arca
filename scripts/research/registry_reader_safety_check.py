#!/usr/bin/env python3
"""Check that research_finding events cannot disrupt existing registry readers (memory v2, plan section 5). Read-only on
the real registry: everything runs against a temporary copy (experiment_registry.PATH is monkeypatched), never the file.

    .venv/bin/python scripts/research/registry_reader_safety_check.py [--findings DRAFT.yaml]

For each reader: output on the unmodified copy == output after finding events are appended with the real append_event.
Also verifies the hash chain (both ARCA's _hash and the independent es_market_discovery_verify-style canonical form) and
that the hash-pinned modules are byte-identical to their pins.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/'scripts/research'))
PINNED = {'src/research/experiment_registry.py': 'c8d266ececdb3f68b1de8d6054e54877125de1dd23750fbe3ca99f71daf66cc2'}


def readers():
    from src.research import experiment_registry as reg
    from src.paper_execution import forward_versions as fv
    from src.research.arca_operator_bridge import CanonicalRegistry
    from src.arca_intelligence import research as intel
    from src.research.research_index import build
    from check_proposal import check
    rows = reg.read_registry()
    retro = yaml.safe_load((ROOT/'docs/research/proposals/retro/H1_overnight_gap.yaml').read_text())
    out = {
        'registrations': sorted(r['event_id'] for r in rows if r['event_type'] == 'experiment_registration'),
        'registry_multiple_testing': reg.registry_multiple_testing(),
        'forward_v2_registrations': sorted(fv.registrations(rows, fv.V2)),
        'operator_records': [json.dumps(x, sort_keys=True, default=str) for x in CanonicalRegistry().records()],
        'intel_registry_outcomes': intel.registry_events(event_type='experiment_outcome', limit=200)['total'],
        'intel_registry_registrations': intel.registry_events(event_type='experiment_registration', limit=200)['total'],
        'index_registrations': [json.dumps({k: v for k, v in r.items() if k != 'registered_at'}, sort_keys=True, default=str) for r in build(rows)],
        'checker_retro_H1': {k: v for k, v in check(retro, build(rows)).items() if k in ('verdict', 'flags')},
    }
    try:
        from src.arca_intelligence import overview
        g = overview.gather()
        out['brief_experiments'] = json.dumps(g.get('experiments'), sort_keys=True, default=str)
        out['brief_registry'] = json.dumps(g.get('registry'), sort_keys=True, default=str)
        out['brief_decision_sources'] = json.dumps(g.get('decision_sources'), sort_keys=True, default=str)
    except Exception as e:                       # report, do not hide
        out['brief_experiments'] = f'ERROR {type(e).__name__}: {e}'
    return out


def chain_ok(path):
    from src.research import experiment_registry as reg
    prev, ok_arca, ok_canon = '0' * 64, True, True
    for line in path.read_text().splitlines():
        if not line:
            continue
        row = json.loads(line)
        body = {k: v for k, v in row.items() if k != 'event_checksum'}
        ok_arca &= row['previous_checksum'] == prev and reg._hash(body) == row['event_checksum']
        canon = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        ok_canon &= canon == row['event_checksum']
        prev = row['event_checksum']
    return ok_arca, ok_canon


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--findings', default='docs/research/findings/DRAFT_FINDINGS_v1.yaml')
    a = ap.parse_args()
    from src.research import experiment_registry as reg
    from src.research import research_findings as rf
    real = Path(reg.PATH)
    real_sha = hashlib.sha256(real.read_bytes()).hexdigest()
    tmp = Path(tempfile.mkdtemp())/'experiment_registry.jsonl'
    shutil.copy2(real, tmp)
    reg.PATH = tmp
    try:
        before = readers()
        findings = yaml.safe_load((ROOT/a.findings).read_text())['findings']
        appended = sum(reg.append_event(rf.to_event(f, approved_by='SAFETY CHECK ON A TEMPORARY COPY')) for f in findings)
        after = readers()
        chain = chain_ok(tmp)
        from src.research.research_index import build_with_findings
        found = sum(1 for r in build_with_findings(reg.read_registry()) if r.get('kind') == 'finding')
    finally:
        reg.PATH = real
    res = {'temporary_copy': str(tmp), 'findings_appended': appended, 'findings_visible_to_index': found,
           'chain_valid_arca_hash': chain[0], 'chain_valid_independent_canonical': chain[1],
           'readers_identical': {k: before[k] == after[k] for k in before},
           'differences': {k: {'before': str(before[k])[:300], 'after': str(after[k])[:300]} for k in before if before[k] != after[k]},
           'brief_status': str(before.get('brief_experiments'))[:120] if str(before.get('brief_experiments')).startswith('ERROR') else 'ran',
           'pinned_modules_unchanged': {p: hashlib.sha256((ROOT/p).read_bytes()).hexdigest() == h for p, h in PINNED.items()},
           'real_registry_untouched': hashlib.sha256(real.read_bytes()).hexdigest() == real_sha}
    res['pass'] = (res['findings_appended'] == len(findings) and all(res['readers_identical'].values()) and chain[0] and chain[1]
                   and all(res['pinned_modules_unchanged'].values()) and res['real_registry_untouched'])
    print(json.dumps(res, indent=1))
    return 0 if res['pass'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
