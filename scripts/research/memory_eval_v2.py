#!/usr/bin/env python3
"""Memory evaluation v2: metrics exactly as frozen in docs/research/memory_audit/EVAL_PLAN_v2_FROZEN.md. Read-only.

    .venv/bin/python scripts/research/memory_eval_v2.py CASES.yaml KEY.yaml [--draft-findings A.yaml B.yaml ...] [--out FILE]

CASES: {cases: [{id, category, situation, proposal?}]}. KEY (id-keyed map or {cases: [...]}) per id: direct_ok, related_ok,
critical_false_precedents, superseded, expect_no_precedent, expected_proposal {verdict, must_cite_any}.
A tool item matches a key entry by strategy_id, or (for a finding) when its sources or source_experiments contain it.
No combined score: every metric and every failure is reported separately.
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
from src.research.research_index import assess, build_with_findings  # noqa: E402


CORR = {}   # strategy_id -> superseded result hashes recorded as corrections (filled in main)


def matches(item, keys):
    # "ID@sha" (key notation for one superseded run) matches by ID only if that exact hash is a recorded correction of it
    keys = {k.split('@')[0] for k in (keys or []) if '@' not in k or k.split('@')[1] in CORR.get(k.split('@')[0], set())} | \
           {k for k in (keys or []) if '@' not in k}
    if not keys:
        return False
    if item.get('strategy_id') in keys:
        return True
    return bool(keys & (set(item.get('sources') or []) | set(item.get('source_experiments') or [])))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cases')
    ap.add_argument('key')
    ap.add_argument('--draft-findings', nargs='*', default=[])
    ap.add_argument('--out')
    a = ap.parse_args()
    draft = [f for p in a.draft_findings for f in yaml.safe_load(Path(p).read_text())['findings']] or None
    index = build_with_findings(registry.read_registry(), draft=draft)
    for r in index:
        CORR.setdefault(r['strategy_id'], set()).update(c.get('superseded_result_sha256') for c in r.get('corrections') or [])
    cases = yaml.safe_load(Path(a.cases).read_text())['cases']
    kd = yaml.safe_load(Path(a.key).read_text())
    key = {k['id']: k for k in kd['cases']} if isinstance(kd, dict) and 'cases' in kd else {int(i): v for i, v in kd.items()}
    rows, m = [], {'recall': [0, 0], 'precision_strict': [0, 0], 'precision_listed': [0, 0], 'critical_false': 0, 'superseded': [0, 0],
                   'abstain': [0, 0], 'false_abstain': 0, 'proposal': [0, 0]}
    unsupported = []
    for c in cases:
        k = key.get(c['id'], {})
        ev = assess(c['situation'], index, k=12)
        direct, related, sup = ev['DIRECT'], ev['RELATED'], ev['SUPERSEDED']
        r = {'id': c['id'], 'category': c.get('category'), 'verdict': ev['verdict'], 'mixed_evidence': ev['mixed_evidence'],
             'direct': [d['strategy_id'] for d in direct], 'related': [d['strategy_id'] for d in related][:8], 'superseded_tier': [d['strategy_id'] for d in sup]}
        if k.get('direct_ok'):
            m['recall'][1] += 1
            hit = any(matches(d, k['direct_ok']) for d in direct)
            m['recall'][0] += hit
            r['recall'] = hit
            if not direct:
                m['false_abstain'] += 1
                r['false_abstention'] = True
        for d in direct:
            ok = matches(d, k.get('direct_ok'))
            listed = ok or matches(d, k.get('related_ok')) or matches(d, k.get('critical_false_precedents')) or matches(d, k.get('superseded'))
            m['precision_strict'][1] += 1
            m['precision_strict'][0] += ok
            if listed:
                m['precision_listed'][1] += 1
                m['precision_listed'][0] += ok
            if matches(d, k.get('critical_false_precedents')):
                m['critical_false'] += 1
                unsupported.append({'case': c['id'], 'item': d['strategy_id'], 'problem': 'CRITICAL false precedent shown as DIRECT'})
            elif not ok:
                unsupported.append({'case': c['id'], 'item': d['strategy_id'], 'problem': 'DIRECT item not in direct_ok' + ('' if listed else ' (unlisted in key)')})
        if k.get('superseded'):
            m['superseded'][1] += 1
            shown_current = [d['strategy_id'] for d in direct + related if matches(d, k['superseded']) and not d.get('status_note')]
            shown_flagged = [d['strategy_id'] for d in sup if matches(d, k['superseded'])] + \
                            [d['strategy_id'] for d in direct + related if matches(d, k['superseded']) and d.get('status_note')]
            ok = bool(shown_flagged) and not shown_current
            m['superseded'][0] += ok
            r['superseded_ok'] = ok
            r['superseded_detail'] = {'flagged': shown_flagged, 'shown_as_current': shown_current}
            for s in shown_current:
                unsupported.append({'case': c['id'], 'item': s, 'problem': 'superseded result shown as current'})
        if k.get('expect_no_precedent'):
            m['abstain'][1] += 1
            ok = not direct
            m['abstain'][0] += ok
            r['abstention_ok'] = ok
        if c.get('proposal') and k.get('expected_proposal'):
            p = yaml.safe_load((ROOT/c['proposal']).read_text())
            res = check(p, index)
            pr = res.get('prior', {})
            cited = {d['strategy_id'] for t in ('direct', 'related') for d in pr.get(t, [])}
            exp = k['expected_proposal']
            must = set(exp.get('must_cite_any') or [])
            ok = res['verdict'] == exp.get('verdict') and (not must or bool(must & cited))
            m['proposal'][1] += 1
            m['proposal'][0] += ok
            r['proposal'] = {'verdict': res['verdict'], 'expected': exp.get('verdict'), 'cited_ok': (not must or bool(must & cited)), 'ok': ok,
                             'flags': [f[:140] for f in res.get('flags', [])], 'missing': res.get('missing')}
        rows.append(r)
    f = lambda p: f"{p[0]}/{p[1]}" if p[1] else 'n/a'
    summary = {'relevant_source_recall': f(m['recall']), 'direct_precision_strict': f(m['precision_strict']),
               'direct_precision_listed_items': f(m['precision_listed']), 'CRITICAL_false_precedents': m['critical_false'],
               'SUPERSEDED_handling': f(m['superseded']), 'correct_abstentions': f(m['abstain']), 'false_abstentions': m['false_abstain'],
               'proposal_decisions': f(m['proposal']), 'unsupported_claims': len(unsupported), 'draft_findings_used': bool(draft),
               'gate_critical_false_is_0': m['critical_false'] == 0, 'gate_superseded_100pct': m['superseded'][0] == m['superseded'][1]}
    out = {'summary': summary, 'unsupported': unsupported, 'rows': rows}
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(out, indent=1))
    for r in rows:
        print(json.dumps(r)[:400])
    print('UNSUPPORTED:', json.dumps(unsupported, indent=1))
    print('SUMMARY:', json.dumps(summary, indent=1))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
