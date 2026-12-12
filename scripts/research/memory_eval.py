#!/usr/bin/env python3
"""Evaluate ARCA's own retrieval tools on frozen memory-audit cases (read-only).

    .venv/bin/python scripts/research/memory_eval.py CASES.yaml [--draft-findings DRAFT.yaml] [--out DIR]

For each case: `research_index.retrieve(situation)` top 10 over registrations + findings, PASS when any required ID
appears; for proposal cases, `check_proposal.check` on the given YAML, PASS when the verdict is not READY_FOR_SPEC and,
with the placeholder who_pays filled, the precedents include a required ID. No model, no grep, no manual search.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/'scripts/research'))
from check_proposal import check  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402
from src.research.research_index import build_with_findings, retrieve  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cases')
    ap.add_argument('--draft-findings')
    ap.add_argument('--out')
    ap.add_argument('--key', help='separate answer key: {cases: [{id, required_any: [strategy_ids or doc paths]}]} (blind runs)')
    a = ap.parse_args()
    draft = yaml.safe_load(Path(a.draft_findings).read_text())['findings'] if a.draft_findings else None
    index = build_with_findings(registry.read_registry(), draft=draft)
    cases = yaml.safe_load(Path(a.cases).read_text())['cases']
    if a.key:
        kd = yaml.safe_load(Path(a.key).read_text())
        key = {k['id']: k for k in kd['cases']} if isinstance(kd, dict) and 'cases' in kd else {int(i): v for i, v in kd.items()}   # list or id-keyed map
        cases = [{**c, **{x: key[c['id']][x] for x in ('required_any', 'none_expected') if x in key.get(c['id'], {})}} for c in cases]
    rows = []
    for c in cases:
        top = retrieve(c['situation'], index, k=10)
        ids = [r['strategy_id'] for r in top]
        req = set(c.get('required_any') or [])
        # a registration counts by its id; a finding counts by its id or when its sources/source experiments include a required item
        hit = [r['strategy_id'] for r in top if r['strategy_id'] in req or
               (r.get('kind') == 'finding' and req & (set(r.get('sources') or []) | set(r.get('source_experiments') or [])))]
        row = {'id': c['id'], 'retrieval_pass': bool(hit) if req else None, 'none_expected': c.get('none_expected', False), 'hits': hit, 'top10': ids}
        if c.get('proposal'):
            p = yaml.safe_load((ROOT/c['proposal']).read_text())
            v1 = check(p, index)
            pf = {**p, 'who_pays': p['who_pays'] if p.get('who_pays') not in ('unstated', None, '') else 'filled for test'}
            v2 = check(pf, index)
            prec = [e['strategy_id'] for k in ('examples', 'other_horizon_examples', 'other_market_examples') for e in v2.get('prior', {}).get(k, [])]
            row['checker'] = {'verdict_as_written': v1['verdict'], 'missing': v1.get('missing'), 'verdict_fields_filled': v2['verdict'],
                              'precedents': prec[:10], 'precedent_has_required': any(i in prec for i in (c.get('required_any') or [])),
                              'related_findings': [f['strategy_id'] for f in v2.get('related_findings', [])]}
            row['checker_pass'] = v1['verdict'] != 'READY_FOR_SPEC' and v2['verdict'] != 'READY_FOR_SPEC' and row['checker']['precedent_has_required']
        rows.append(row)
    summ = {'retrieval_pass': sum(bool(r['retrieval_pass']) for r in rows), 'cases_with_required': sum(r['retrieval_pass'] is not None for r in rows), 'cases': len(rows),
            'checker_pass': sum(r.get('checker_pass', False) for r in rows), 'checker_cases': sum('checker' in r for r in rows),
            'draft_findings_used': bool(draft)}
    out = {'summary': summ, 'rows': rows}
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(out, indent=1))
    for r in rows:
        print(f"case {r['id']:>2}: retrieval {'n/a (none expected)' if r['retrieval_pass'] is None else 'PASS' if r['retrieval_pass'] else 'FAIL'} {r['hits'][:3]} top3 {r['top10'][:3]}"
              + (f" | checker {'PASS' if r['checker_pass'] else 'FAIL'} {r['checker']['verdict_as_written']}/{r['checker']['verdict_fields_filled']} precedents {r['checker']['precedents'][:3]}" if 'checker' in r else ''))
    print(json.dumps(summ))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
