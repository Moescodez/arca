#!/usr/bin/env python3
"""Research proposal checker (M4, owner approved 2026-11-17). Read-only; registers nothing and loads no prices.

    .venv/bin/python scripts/research/check_proposal.py PROPOSAL.yaml [--out DIR]

A proposal must state its mechanism, who pays for the edge and why it persists, what would falsify it, markets,
horizon, entry type, data and when each input is known, an expected sample, and its benchmark plan. The checker:
1. refuses a proposal with any required field missing or empty;
2. classifies it with the research index rules and lists the nearest prior registrations (same family, overlapping
   markets and horizon, registered before `as_of`), with their latest status, plus keyword hits;
3. checks the expected sample against the discovery (60) and validation (100) minimums used by recent specs;
4. checks the benchmark plan names random-entry twins with the same exits and, for directional rules, a
   direction-only baseline, and restates the twin-coverage rule (no twin may be dropped on information after entry);
5. flags data that ARCA cannot supply (aggressor-side order flow, per src/research/order_flow_capability.py), restates
   the sealed windows and reports free disk space.
Verdict: REFUSED (missing fields), NEEDS_WORK (any blocking flag), READY_FOR_SPEC (owner may then approve a spec).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as registry  # noqa: E402
from src.research.research_index import assess, build_with_findings, classify, retrieve, search  # noqa: E402

REQUIRED = ['title', 'as_of', 'mechanism', 'who_pays', 'falsifier', 'markets', 'horizon', 'entry_type', 'data', 'sample', 'benchmarks']
from src.data_acquisition import protected as _protected  # noqa: E402  single source of truth for protected windows
SEALED = {**{m: f'{m} {_protected.describe("index")}' for m in ('NQ', 'ES', 'RTY', 'QQQ', 'SPY', 'IWM')}, 'GOLD': f'gold {_protected.describe("gold")}'}


def sealed_notes(markets) -> list[str]:
    """Sealed-window notes for every proposed market the guard maps to a protected family (index futures, index ETFs,
    their trackers, gold), then each recorded exposure of those families (protected.EXPOSURES). Exposures unlock nothing."""
    notes, fams = [], set()
    for m in sorted({str(x).strip().upper() for x in markets}):
        fam = _protected.family(m)
        if m in SEALED or fam != 'context':
            notes.append(f'Sealed: {SEALED.get(m) or f"{m} {_protected.describe(fam)}"}; never used for discovery or validation.')
            fams.add(fam)
    for fam in sorted(fams - {'context'}):
        for e in _protected.exposures(fam):
            notes.append(f"Exposed, not released: {e['id']} ({e['from']}..{e['to']}). {e['consequence']}")
    return notes
MIN_DISC, MIN_VAL = 60, 100
PLACEHOLDER = {'', 'unstated', 'unknown', 'tbd', 'n/a', 'na', 'none', '?', '-', 'todo'}


def _empty(v):
    """Missing, empty, or a placeholder such as 'unstated' (the audit found 'who_pays: unstated' passing)."""
    if v is None or v == [] or v == {}:
        return True
    return isinstance(v, str) and v.strip().lower() in PLACEHOLDER


def check(p, index):
    missing = [k for k in REQUIRED if _empty(p.get(k))]
    if missing:
        return {'verdict': 'REFUSED', 'missing': missing}
    flags, notes = [], []
    cls = classify({'strategy_id': p['title'], 'hypothesis': f"{p['mechanism']} {p['entry_type']} {' '.join(p.get('keywords') or [])}",
                    'instrument': ' '.join(p['markets']), 'timeframe': '1d' if p['horizon'] == 'daily' else '5m'})
    fam = cls['family']
    # mechanism from what the rule does; data sources describe inputs, not the mechanism, so they are not classified
    text = f"{p['title']}. {p['mechanism']}. {p['entry_type']}."
    ev = assess(text, [r for r in index if r.get('kind') != 'finding'], markets={m.upper() for m in p['markets']}, horizon=p['horizon'],
                keywords=tuple(p.get('keywords') or ()), timeframe=p.get('timeframe'), before=p['as_of'], k=12)
    kw = []
    for k in p.get('keywords', []):
        kw += [r for r in search(index, [k], before=p['as_of']) if r not in kw and r.get('kind') != 'finding']
    mk = {m.upper() for m in p['markets']}
    rel_other_mkt = [r for r in ev['RELATED'] if r.get('markets') and not (mk & set(r['markets'])) and 'shares mechanism' in r['why']]
    rel_other = [r for r in ev['RELATED'] if r not in rel_other_mkt]
    ex = lambda rows, n: [{x: r.get(x) for x in ('strategy_id', 'families', 'markets', 'horizon', 'timeframe', 'latest_status', 'closed', 'why')} for r in rows[:n]]
    prior = {'family': fam, 'families': cls['families'], 'mechanism': cls['mechanism'], 'evidence_verdict': ev['verdict'], 'mixed_evidence': ev['mixed_evidence'],
             'probe': ev['probe'], 'direct': ex(ev['DIRECT'], 12), 'related': ex(ev['RELATED'], 12), 'weak': ex(ev['WEAK'], 6), 'superseded': ex(ev['INVALIDATED'], 6),
             'invalidated': ex(ev['INVALIDATED'], 6), 'requires_review': ex(ev['REQUIRES_REVIEW'], 6), 'counts': ev['counts'],
             # legacy keys used by earlier evaluations
             'examples': ex(ev['DIRECT'], 12), 'other_market_examples': ex([r for r in rel_other_mkt if r.get('closed')], 8), 'other_horizon_examples': ex(rel_other, 8),
             'same_family_market_horizon': len(ev['DIRECT']), 'closed_of_those': sum(bool(r.get('closed')) for r in ev['DIRECT']),
             'same_family_other_markets': len(rel_other_mkt), 'closed_other_markets': sum(bool(r.get('closed')) for r in rel_other_mkt),
             'keyword_hits': len(kw), 'keyword_examples': ex(kw, 8)}
    differs = None if _empty(p.get('what_differs')) else p['what_differs']
    if not ev['probe']['specific']:
        notes.append('No specific mechanism family matched: describe the mechanism in standard terms, or the owner confirms it is new.')
    msgs = []
    closed_direct = [r for r in ev['DIRECT'] if r.get('closed')]
    if closed_direct:
        msgs.append(f"{len(closed_direct)} closed direct precedent(s) (same mechanism, market, horizon, timeframe): {', '.join(r['strategy_id'] for r in closed_direct[:4])}.")
    closed_elsewhere = [r for r in rel_other_mkt if r.get('closed')]
    if closed_elsewhere:
        msgs.append(f"The same mechanism was unsuccessful in other market(s) {sorted({m for r in closed_elsewhere for m in r['markets']})}: "
                    f"{', '.join(r['strategy_id'] for r in closed_elsewhere[:4])} (related, not equivalent).")
    for m in msgs:
        if differs:
            notes.append(m + f' Proposer states what materially differs: {differs}')
        else:
            flags.append(m + ' State what materially differs (field `what_differs`); this is not a rejection.')
    closed_rel = [r for r in rel_other if r.get('closed')]
    if closed_rel:
        notes.append(f"Related but not equivalent closed studies (differ in mechanism detail, horizon or timeframe): {', '.join(r['strategy_id'] for r in closed_rel[:4])}; they are context, not tests of this proposal.")
    if ev['INVALIDATED']:
        notes.append(f"Invalidated or superseded records exist and are not current evidence: {', '.join(r['strategy_id'] for r in ev['INVALIDATED'][:4])}.")
    if ev['REQUIRES_REVIEW']:
        notes.append(f"Records whose validity is not established (review before citing): {', '.join(r['strategy_id'] for r in ev['REQUIRES_REVIEW'][:4])}.")
    unk = [k for k, v in ev['probe']['provenance'].items() if v == 'unknown']
    if unk:
        notes.append(f"Not established from the proposal: {', '.join(unk)}; equivalence on those conditions is not claimed.")
    if ev['mixed_evidence']:
        notes.append('Mixed evidence: the matching records include both supportive and negative outcomes; read both before citing either.')
    s = p['sample']
    disc_n = float(s.get('trades_per_year', 0)) * float(s.get('discovery_years', 0))
    val_n = float(s.get('trades_per_year', 0)) * float(s.get('validation_years', 0))
    if disc_n < MIN_DISC:
        flags.append(f'Expected discovery sample {disc_n:.0f} < {MIN_DISC}.')
    if val_n < MIN_VAL:
        flags.append(f'Expected validation sample {val_n:.0f} < {MIN_VAL}.')
    b = ' '.join(str(x).lower() for x in p['benchmarks'])
    if 'random' not in b:
        flags.append('Benchmark plan lacks random-entry twins with the same exits.')
    if p.get('directional', True) and 'direction' not in b:
        flags.append('Directional rule without a direction-only baseline (same direction, same holding days).')
    notes.append('Twin coverage rule: no twin may be dropped on information after the real entry; report coverage and the unpaired trades\' mean.')
    d = p['data']
    if d.get('needs_order_flow'):
        flags.append('Needs aggressor-side order flow: ARCA holds none (src/research/order_flow_capability.py). Blocked until licensed data exists.')
    if not d.get('available_at'):
        flags.append('Data: state when each input is known relative to the decision (point-in-time).')
    notes += sealed_notes(mk)
    free = shutil.disk_usage(str(ROOT)).free / 1e9
    notes.append(f'Free disk {free:.1f} GB (the C1 forward run blocks below 2 GB).')
    fe = assess(text, [r for r in index if r.get('kind') == 'finding'], markets=mk, horizon=p['horizon'], keywords=tuple(p.get('keywords') or ()),
                timeframe=p.get('timeframe'), k=5)
    related = [{'tier': t, **{x: r.get(x) for x in ('strategy_id', 'title', 'evidence_class', 'latest_status', 'provisional_draft', 'why')}}
               for t in ('DIRECT', 'RELATED', 'INVALIDATED') for r in fe[t]]
    return {'verdict': 'NEEDS_WORK' if flags else 'READY_FOR_SPEC', 'classification': cls, 'prior': prior, 'related_findings': related,
            'sample': {'expected_discovery': disc_n, 'expected_validation': val_n}, 'flags': flags, 'notes': notes}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('proposal', nargs='+')
    ap.add_argument('--out')
    ap.add_argument('--draft-findings', help='include unapproved draft findings (testing only; marked provisional)')
    a = ap.parse_args()
    draft = yaml.safe_load(Path(a.draft_findings).read_text())['findings'] if a.draft_findings else None
    index = build_with_findings(registry.read_registry(), draft=draft)
    rc = 0
    for path in a.proposal:
        p = yaml.safe_load(Path(path).read_text())
        res = {'proposal': path, **check(p, index)}
        print(json.dumps(res, indent=1, default=str))
        if a.out:
            Path(a.out).mkdir(parents=True, exist_ok=True)
            (Path(a.out)/(Path(path).stem + '.check.json')).write_text(json.dumps(res, indent=1, default=str))
        rc |= res['verdict'] == 'REFUSED'
    return rc


if __name__ == '__main__':
    raise SystemExit(main())
