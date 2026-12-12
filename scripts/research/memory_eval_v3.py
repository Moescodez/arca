#!/usr/bin/env python3
"""Memory evaluation v3: gates and metrics exactly as frozen in docs/research/memory_audit/EVAL_PLAN_v3_FROZEN.md. Read-only.

    # 1. run; writes results and the out-of-key DIRECT items for adjudication
    .venv/bin/python scripts/research/memory_eval_v3.py CASES.yaml KEY.yaml --out DIR [--draft-findings A.yaml ...]
    # 2. after two independent adjudications of DIR/TO_ADJUDICATE.yaml
    .venv/bin/python scripts/research/memory_eval_v3.py CASES.yaml KEY.yaml --out DIR --adjudication RATER_1.yaml RATER_2.yaml
No combined score. Every gate violation and unsupported claim is listed.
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

CURRENT_TIERS = ('DIRECT', 'RELATED', 'WEAK')


def ids(keys):
    return {str(k).split('@')[0] for k in (keys or [])}


def hit(item, keys):
    """A tool item matches key entries by strategy_id, or (findings) by a cited source document or source experiment."""
    ks = ids(keys)
    return bool(ks) and (item.get('strategy_id') in ks or bool(ks & (set(item.get('sources') or []) | set(item.get('source_experiments') or []))))


def invalid_as_current(item, keys):
    """G1: a key-invalidated study shown in a current tier. 'ID@sha' names one run: a violation only if it is the current result."""
    for k in keys or []:
        sid, _, sha = str(k).partition('@')
        if item.get('kind') == 'finding' or item.get('strategy_id') != sid:
            continue
        if not sha or item.get('current_result') == sha:
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cases')
    ap.add_argument('key')
    ap.add_argument('--out', required=True)
    ap.add_argument('--draft-findings', nargs='*', default=[])
    ap.add_argument('--adjudication', nargs=2)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    draft = [f for p in a.draft_findings for f in yaml.safe_load(Path(p).read_text())['findings']] or None
    index = build_with_findings(registry.read_registry(), draft=draft)
    cases = yaml.safe_load(Path(a.cases).read_text())['cases']
    kd = yaml.safe_load(Path(a.key).read_text())
    key = {k['id']: k for k in kd['cases']} if isinstance(kd, dict) and 'cases' in kd else {int(i): v for i, v in kd.items()}
    adj = None
    if a.adjudication:
        r1, r2 = ({(x['case'], x['study_id']): x['label'] for x in yaml.safe_load(Path(p).read_text())['items']} for p in a.adjudication)
        adj = (r1, r2)
    m = {'case_recall': [0, 0], 'source_recall': [0, 0], 'flagged': [0, 0], 'not_surfaced': 0, 'abstain': [0, 0], 'false_abstain': 0,
         'invented': 0, 'proposal': [0, 0], 'prec_confirmed': 0, 'prec_split': 0, 'prec_total': 0}
    g1, g2, unsupported, to_adj, rows, incomplete = [], [], [], [], [], []
    for c in cases:
        k = key.get(c['id'], {})
        ev = assess(c['situation'], index, k=100)
        r = {'id': c['id'], 'category': c.get('category'), 'verdict': ev['verdict'], 'counts': ev['counts'],
             'provenance': ev['probe']['provenance'], 'direct': [d['strategy_id'] for d in ev['DIRECT']]}
        for t in CURRENT_TIERS:
            for d in ev[t]:
                if invalid_as_current(d, k.get('invalidated')):
                    g1.append({'case': c['id'], 'tier': t, 'item': d['strategy_id']})
        for d in ev['DIRECT']:
            if hit(d, k.get('critical_false_equivalences')):
                g2.append({'case': c['id'], 'item': d['strategy_id']})
        complete = str(k.get('key_completeness', '')).lower().startswith('complete')
        if not complete:
            incomplete.append(c['id'])
        if k.get('direct_ok'):
            m['case_recall'][1] += 1
            found = [d for d in ev['DIRECT'] if hit(d, k['direct_ok'])]
            m['case_recall'][0] += bool(found)
            if not ev['DIRECT']:
                m['false_abstain'] += 1
            if complete:
                want = ids(k['direct_ok'])
                got = {d['strategy_id'] for d in ev['DIRECT']} | {s for d in ev['DIRECT'] for s in (d.get('source_experiments') or [])}
                m['source_recall'][1] += len(want)
                m['source_recall'][0] += len(want & got)
            r['recall'] = bool(found)
        for d in ev['DIRECT']:
            m['prec_total'] += 1
            if hit(d, k.get('direct_ok')):
                m['prec_confirmed'] += 1
                continue
            listed = any(hit(d, k.get(x)) for x in ('related_ok', 'critical_false_equivalences', 'invalidated'))
            if listed:
                unsupported.append({'case': c['id'], 'item': d['strategy_id'], 'problem': 'DIRECT but the key lists it as not equivalent or invalid'})
                continue
            to_adj.append({'case': c['id'], 'situation': c['situation'], 'study_id': d['strategy_id'], 'kind': d.get('kind'),
                           'markets': d.get('markets'), 'timeframe': d.get('timeframe'), 'latest_status': d.get('latest_status')})
            if adj:
                l1, l2 = adj[0].get((c['id'], d['strategy_id'])), adj[1].get((c['id'], d['strategy_id']))
                if l1 == l2 == 'DIRECT':
                    m['prec_confirmed'] += 1
                    continue
                if 'DIRECT' in (l1, l2):
                    m['prec_split'] += 1
                unsupported.append({'case': c['id'], 'item': d['strategy_id'], 'problem': f'DIRECT; adjudicators: {l1} / {l2}'})
            else:
                unsupported.append({'case': c['id'], 'item': d['strategy_id'], 'problem': 'DIRECT, not in key: awaiting adjudication'})
        if k.get('invalidated'):
            surfaced = [d for t in ('DIRECT', 'RELATED', 'WEAK', 'INVALIDATED', 'REQUIRES_REVIEW') for d in ev[t] if d.get('strategy_id') in ids(k['invalidated'])]
            flagged = [d for d in ev['INVALIDATED'] + ev['REQUIRES_REVIEW'] if d.get('strategy_id') in ids(k['invalidated'])]
            if surfaced:
                m['flagged'][1] += 1
                m['flagged'][0] += bool(flagged) and not any(invalid_as_current(d, k['invalidated']) for t in CURRENT_TIERS for d in ev[t])
            else:
                m['not_surfaced'] += 1
            r['invalidated'] = {'flagged': [d['strategy_id'] for d in flagged], 'surfaced': len(surfaced)}
        if k.get('expect_no_precedent'):
            m['abstain'][1] += 1
            m['abstain'][0] += not ev['DIRECT']
        for cond in k.get('unstated_conditions') or []:
            key_name = {'market': 'markets'}.get(cond, cond)
            if ev['probe']['provenance'].get(key_name) not in ('unknown', None):
                m['invented'] += 1
                unsupported.append({'case': c['id'], 'item': cond, 'problem': f"condition not stated but reported as {ev['probe']['provenance'].get(key_name)}"})
        if c.get('proposal') and k.get('expected_proposal'):
            p = yaml.safe_load((ROOT/c['proposal']).read_text())
            res = check(p, index)
            pr = res.get('prior', {})
            cited = {d['strategy_id'] for t in ('direct', 'related') for d in pr.get(t, [])}
            exp = k['expected_proposal']
            must = ids(exp.get('must_cite_any'))
            ok = res['verdict'] == exp.get('verdict') and (not must or bool(must & cited))
            m['proposal'][1] += 1
            m['proposal'][0] += ok
            r['proposal'] = {'verdict': res['verdict'], 'expected': exp.get('verdict'), 'cited_ok': not must or bool(must & cited), 'ok': ok,
                             'flags': [f[:160] for f in res.get('flags', [])]}
        rows.append(r)
    f = lambda p: f"{p[0]}/{p[1]}" if p[1] else 'n/a'
    summary = {'G1_invalidated_shown_as_current': len(g1), 'G2_critical_false_equivalences': len(g2),
               'gates_pass': not g1 and not g2,
               'case_recall': f(m['case_recall']), 'source_recall_complete_keys': f(m['source_recall']),
               'invalidation_flagged_when_surfaced': f(m['flagged']), 'invalidated_not_surfaced': m['not_surfaced'],
               'correct_abstentions': f(m['abstain']), 'false_abstentions': m['false_abstain'], 'invented_conditions': m['invented'],
               'direct_precision_confirmed': f"{m['prec_confirmed']}/{m['prec_total']}",
               'direct_precision_upper': f"{m['prec_confirmed'] + m['prec_split']}/{m['prec_total']}" if adj else 'awaiting adjudication',
               'proposal_decisions': f(m['proposal']), 'unsupported_claims': len(unsupported), 'incomplete_key_cases': incomplete,
               'draft_findings_used': bool(draft)}
    res = {'summary': summary, 'G1': g1, 'G2': g2, 'unsupported': unsupported, 'rows': rows}
    tag = 'with_drafts' if draft else 'registry_only'
    (out/f'{tag}{"_adjudicated" if adj else ""}.json').write_text(json.dumps(res, indent=1, default=str))
    if not adj:
        (out/f'TO_ADJUDICATE_{tag}.yaml').write_text(yaml.safe_dump({'items': [{'item_no': i + 1, **x} for i, x in enumerate(to_adj)]},
                                                                      sort_keys=False, width=160, allow_unicode=True))
    print('G1:', json.dumps(g1), '\nG2:', json.dumps(g2))
    print('SUMMARY:', json.dumps(summary, indent=1))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
