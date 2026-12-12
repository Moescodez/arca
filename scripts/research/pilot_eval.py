#!/usr/bin/env python3
"""Structured retrieval pilot evaluation (plan: docs/research/study_cards/PILOT_PLAN_FROZEN.md section 4). Read-only.

    .venv/bin/python scripts/research/pilot_eval.py CASES.yaml KEY.yaml PARSES.yaml --out DIR [--adjudication R1.yaml R2.yaml]

Scores the pilot (parsed situation -> study cards) and the v3 baseline (assess() on the raw situation) with the same key.
KEY per case id: direct_ok, related_ok, critical_false_equivalences, invalidated (strategy ids; '*' globs allowed),
expect_no_precedent, unstated_conditions [market|holding_period|entry_timeframe], expected_fields {markets, holding_period, entry_timeframe}.
PARSES per case id: {mechanism, mechanism_detail, markets, holding_period, entry_timeframe}. No combined score.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as registry  # noqa: E402
from src.research import study_cards as sc  # noqa: E402
from src.research.research_index import assess, build  # noqa: E402


def hits(sids, keys):
    sids = [str(s) for s in (sids if isinstance(sids, (list, tuple, set)) else [sids]) if s]
    return [k for k in (keys or []) for s in sids if fnmatch.fnmatchcase(s, str(k).split('@')[0]) or fnmatch.fnmatchcase(str(k).split('@')[0], s)]


CURRENT_RESULT = {}   # strategy_id -> current result hash (v3 lookup); filled in main


def invalid_current(sids, keys):
    """A key-invalidated item shown in a current tier. 'ID@sha' names one superseded run: a violation only if that hash is the
    study's current result (same rule as memory_eval_v3 G1); a bare ID is always a violation."""
    sids = [str(s) for s in (sids if isinstance(sids, (list, tuple, set)) else [sids]) if s]
    for k in keys or []:
        sid, _, sha = str(k).partition('@')
        for s in sids:
            if fnmatch.fnmatchcase(s, sid) and (not sha or CURRENT_RESULT.get(s) == sha):
                return True
    return False


def score(name, cases, key, per_case):
    """per_case(case) -> {'DIRECT': [sid lists per item], 'CURRENT_TIERS': [...], 'all_tiers': [...], 'conditional': n}"""
    m = {'case_recall': [0, 0], 'id_recall': [0, 0], 'direct_items': 0, 'direct_in_key': 0, 'false_eq': [], 'critical': [], 'inv_current': [],
         'abstain': [0, 0], 'missing_info_direct': 0, 'missing_info_conditional': [0, 0], 'out_of_key': []}
    rows = []
    for c in cases:
        k = key.get(c['id'], {})
        r = per_case(c)
        direct = r['DIRECT']
        found = set()
        for sids in direct:
            m['direct_items'] += 1
            h = hits(sids, k.get('direct_ok'))
            if h:
                m['direct_in_key'] += 1
                found |= set(h)
                continue
            if hits(sids, k.get('critical_false_equivalences')):
                m['critical'].append({'case': c['id'], 'item': sids})
            if hits(sids, (k.get('related_ok') or []) + (k.get('critical_false_equivalences') or []) + (k.get('invalidated') or [])):
                m['false_eq'].append({'case': c['id'], 'item': sids})
            else:
                m['out_of_key'].append({'case': c['id'], 'situation': c['situation'], 'item': sids})
        if k.get('direct_ok'):
            m['case_recall'][1] += 1
            m['case_recall'][0] += bool(found)
            m['id_recall'][1] += len(k['direct_ok'])
            m['id_recall'][0] += len(found)
        for t, sids in r['current']:
            if invalid_current(sids, k.get('invalidated')):
                m['inv_current'].append({'case': c['id'], 'tier': t, 'item': sids})
        if k.get('expect_no_precedent'):
            m['abstain'][1] += 1
            m['abstain'][0] += not direct and not r.get('conditional')
        if k.get('unstated_conditions'):
            m['missing_info_direct'] += len(direct)
            m['missing_info_conditional'][1] += 1
            m['missing_info_conditional'][0] += bool(r.get('conditional')) or not direct
        rows.append({'id': c['id'], 'verdict': r['verdict'], 'direct': direct, 'recall_hits': sorted(found), 'extra': r.get('extra')})
    f = lambda p: f"{p[0]}/{p[1]}" if p[1] else 'n/a'
    return {'name': name, 'case_recall': f(m['case_recall']), 'id_recall': f(m['id_recall']),
            'direct_items': m['direct_items'], 'direct_items_in_key': m['direct_in_key'],
            'false_equivalences_listed_in_key': len(m['false_eq']), 'critical_false_equivalences': len(m['critical']),
            'invalidated_shown_as_current': len(m['inv_current']), 'correct_abstentions': f(m['abstain']),
            'missing_info_cases_without_direct_or_with_conditional': f(m['missing_info_conditional']),
            'direct_items_on_missing_info_cases': m['missing_info_direct'], 'out_of_key_direct': len(m['out_of_key']),
            'detail': {'false_eq': m['false_eq'], 'critical': m['critical'], 'inv_current': m['inv_current'], 'out_of_key': m['out_of_key']}, 'rows': rows}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cases')
    ap.add_argument('key')
    ap.add_argument('parses')
    ap.add_argument('--out', required=True)
    ap.add_argument('--cards', default='docs/research/study_cards/PILOT_CARDS.yaml')
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cases = yaml.safe_load(Path(a.cases).read_text())['cases']
    kd = yaml.safe_load(Path(a.key).read_text())
    key = {int(i): v for i, v in kd.items()} if not (isinstance(kd, dict) and 'cases' in kd) else {k['id']: k for k in kd['cases']}
    parses = {int(i): v for i, v in yaml.safe_load(Path(a.parses).read_text()).items()}
    cards = sc.load(a.cards)
    index = build(registry.read_registry())
    CURRENT_RESULT.update({r['strategy_id']: r['current_result'] for r in index if r.get('current_result')})

    def pilot(c):
        r = sc.compare(parses.get(c['id'], {}), cards)
        cur = [(t, x['strategy_ids']) for t in ('DIRECT', 'CONDITIONAL', 'RELATED') for x in r[t]]
        return {'verdict': r['verdict'], 'DIRECT': [x['strategy_ids'] for x in r['DIRECT']], 'current': cur, 'conditional': len(r['CONDITIONAL']),
                'extra': {t: [(x['card_id'], x['arm_id']) for x in r[t]] for t in ('DIRECT', 'CONDITIONAL', 'RELATED', 'INVALIDATED', 'REQUIRES_REVIEW', 'NO_RESULT')}}

    def baseline(c):
        ev = assess(c['situation'], index, k=100)
        cur = [(t, [x['strategy_id']]) for t in ('DIRECT', 'RELATED', 'WEAK') for x in ev[t]]
        return {'verdict': ev['verdict'], 'DIRECT': [[x['strategy_id']] for x in ev['DIRECT']], 'current': cur, 'conditional': 0}

    # parser field accuracy against the key's expected fields
    acc = {'markets': [0, 0], 'holding_period': [0, 0], 'entry_timeframe': [0, 0]}
    for c in cases:
        exp = (key.get(c['id']) or {}).get('expected_fields') or {}
        p = parses.get(c['id'], {})
        for fld, norm in (('markets', sc.markets), ('holding_period', sc.holding), ('entry_timeframe', sc.timeframes)):
            if fld in exp:
                acc[fld][1] += 1
                acc[fld][0] += norm(p.get(fld)) == norm(exp[fld])
    res = {'pilot': score('pilot', cases, key, pilot), 'v3_baseline': score('v3_baseline', cases, key, baseline),
           'parser_field_accuracy': {k: f"{x[0]}/{x[1]}" for k, x in acc.items()}}
    (out/'results.json').write_text(json.dumps(res, indent=1, default=str))
    for side in ('pilot', 'v3_baseline'):
        (out/f'OUT_OF_KEY_{side}.yaml').write_text(yaml.safe_dump({'items': [{'item_no': i + 1, **x} for i, x in enumerate(res[side]['detail']['out_of_key'])]},
                                                                    sort_keys=False, width=160, allow_unicode=True))
        print(side, json.dumps({k: v for k, v in res[side].items() if k not in ('detail', 'rows')}, indent=1))
    print('parser', res['parser_field_accuracy'])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
