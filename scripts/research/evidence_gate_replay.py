#!/usr/bin/env python3
"""M5 acceptance: replay every closed study's recorded verdict through src/research/evidence_gate.py. Read-only.

    .venv/bin/python scripts/research/evidence_gate_replay.py

Each study's own criteria are expressed as the gate's common checks plus named study-specific checks, fed with the
values the study recorded (and the M1-M2 attribution for twin coverage). The report lists, per trial: recorded
verdict, gate verdict on the recorded basis, gate verdict on the bias-aware basis, and family multiplicity.
Writes only reports/research/evidence_gate_v1/.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as registry  # noqa: E402
from src.research.evidence_gate import discovery_gate, multiplicity, validation_gate  # noqa: E402
from src.research.registry_multiplicity import account as programme_account  # noqa: E402  reporting only (step 3)
from src.research.research_index import build  # noqa: E402

R = ROOT/'reports/research'
OUT = R/'evidence_gate_v1'


def load(p):
    return json.loads((R/p).read_text())


def main():
    att = load('attribution_v1/attribution.json')['rows']
    idx = build(registry.read_registry())
    rows = []

    def add(study, trial, family, recorded, gate_rec, gate_bias):
        rows.append({'study': study, 'trial': trial, 'recorded': recorded, 'gate_recorded_basis': gate_rec['verdict'],
                     'gate_bias_aware': gate_bias['verdict'], 'matches_recorded': gate_rec['verdict'] == recorded,
                     'changed_by_bias_rule': gate_rec['verdict'] != gate_bias['verdict'], 'increment_basis': gate_bias.get('basis'),
                     'multiplicity': multiplicity(idx, family)})

    def asis(tw):     # the recorded basis: whatever the study used (paired), ignoring the coverage flag
        return {**tw, 'status': 'COMPLETE'} if tw and tw.get('status') == 'BIAS_SUSPECT' else tw

    # D1 discovery: kill on gross <= 0; n >= 60; mean > 0; twins; years >= 60%; long beats buy-and-hold
    d = load('d1_longer_horizon_v1/discovery.json')
    for name, v in d['trials'].items():
        mk, pat = name.split('-')[1], {'H4-NQ-20': 'H4N20', 'H4-NQ-55': 'H4N55', 'H4-GC-20': 'H4N20', 'H4-GC-55': 'H4N55'}.get(name, name.split('-')[0])
        tw = att[f'D1 disc {mk} {pat}']['twins']
        yp, lv = v['years_positive'], v['long_vs_buy_hold']
        extra = {'years_ge_60pct': yp['eligible'] > 0 and yp['positive'] >= .6 * yp['eligible'],
                 'long_beats_buy_hold': lv['n'] == 0 or (lv['long_mean_r'] is not None and lv['long_mean_r'] > lv['buy_hold_mean_r'])}
        rec = 'KILL' if v['killed'] else 'PROMOTE' if v['promoted'] else 'NOT_PROMOTED'
        kw = dict(n=v['n'], mean_r=v['all'].get('mean_r'), min_n=60, gross_mean_r=v['gross_mean_r'], kill_on_gross=True, checks=extra)
        add('D1 discovery', name, 'd1_trend_pullback_calendar', rec, discovery_gate(twins=asis(tw), **kw), discovery_gate(twins=tw, **kw))
    # H5-NQ validation
    v = load('d1_h5_validation_v1/validation.json')
    g = validation_gate(n=v['all']['n'], ps={k: t['p'] for k, t in v['tests'].items()}, positive_years=v['positive_years'], years_needed=5,
                        cost_2x_mean_r=v['cost_2x'].get('mean_r'))
    add('D1 validation', 'H5-NQ', 'd1_trend_pullback_calendar', v['verdict'], g, g)
    # H1 discovery eligibility (n >= 50, mean > 0, twins) and validation
    d = load('h1_overnight_gap_v1/discovery.json')
    for name, v in d['variants'].items():
        tw = att[f'H1 disc NQ {name}']['twins']
        cond = {'beats_unconditional_v1': v['all']['mean_r'] > d['variants']['V1']['all']['mean_r']} if name in ('V5', 'V6') else {}
        kw = dict(n=v['all']['n'], mean_r=v['all'].get('mean_r'), min_n=50, checks=cond)
        rec = 'PROMOTE' if v['eligible_for_promotion'] else 'NOT_PROMOTED'
        add('H1 discovery (eligibility)', name, 'overnight_gap', rec, discovery_gate(twins=asis(tw), **kw), discovery_gate(twins=tw, **kw))
    for name, v in load('h1_overnight_gap_v1/validation.json')['variants'].items():
        g = validation_gate(n=v['all']['n'], ps={k: t['p'] for k, t in v['tests'].items()}, positive_years=v['positive_years'], years_needed=5,
                            cost_2x_mean_r=v['cost_2x'].get('mean_r'))
        add('H1 validation', name, 'overnight_gap', v['verdict'], g, g)
    # H2 discovery: n >= 50, mean > 0, twins, NC above CF
    d = load('h2_nonconfirmation_v1/discovery.json')
    for mk, o in d['markets'].items():
        tw = att[f'H2 disc {mk} NC']['twins']
        kw = dict(n=o['NC']['all']['n'], mean_r=o['NC']['all'].get('mean_r'), min_n=50, checks={'nc_above_cf': o['NC']['all']['mean_r'] > o['CF']['all']['mean_r']})
        add('H2 discovery', mk, 'cross_market_nonconfirmation', 'PROMOTE' if o['promoted'] else 'NOT_PROMOTED', discovery_gate(twins=asis(tw), **kw), discovery_gate(twins=tw, **kw))
    # H3 discovery: kill rule on catch-up, n >= 100, mean > 0, twins, LAG above NOLAG
    d = load('h3_gold_dxy_lag_v1/discovery.json')
    lag, nolag = d['patterns']['LAG'], d['patterns']['NOLAG']
    tw = att['H3 disc XAU LAG']['twins']
    kw = dict(n=lag['all']['n'], mean_r=lag['all'].get('mean_r'), min_n=100, checks={'lag_above_nolag': lag['all']['mean_r'] > nolag['all']['mean_r']})
    rec = 'KILL' if not d['kill_rule']['passed'] else 'PROMOTE' if d['promoted'] else 'NOT_PROMOTED'
    gk = {'verdict': 'KILL'} if not d['kill_rule']['passed'] else None   # study-specific kill rule (median catch-up < cost)
    add('H3 discovery', 'LAG', 'cross_asset_lead_lag', rec, gk or discovery_gate(twins=asis(tw), **kw), gk or discovery_gate(twins=tw, **kw))
    OUT.mkdir(parents=True, exist_ok=True)
    rep = {'kind': 'READ_ONLY_GATE_REPLAY', 'rows': rows, 'all_match_recorded': all(r['matches_recorded'] for r in rows),
           'changed_by_bias_rule': [f"{r['study']} {r['trial']}" for r in rows if r['changed_by_bias_rule']], 'generated_at': datetime.now(timezone.utc).isoformat()}
    pa = programme_account(registry.read_registry())     # reporting only (validation step 3): beside the verdicts, never an input
    rep['programme_multiplicity_reporting_only'] = {k: pa[k] for k in ('policy', 'registered_trials', 'families', 'trials_with_raw_p',
                                                                      'trials_surviving_holm_in_family_05', 'trials_surviving_programme_bonferroni_05')}
    (OUT/'gate_replay.json').write_text(json.dumps(rep, indent=1, default=str))
    lines = ['# Evidence gate replay over closed studies (read-only, M5)', '', '| Study | Trial | Recorded | Gate (recorded basis) | Gate (bias-aware) | Basis | Family trials | Bonferroni alpha |', '|---|---|---|---|---|---|---|---|']
    for r in rows:
        m = r['multiplicity']
        lines.append(f"| {r['study']} | {r['trial']} | {r['recorded']} | {r['gate_recorded_basis']} | {r['gate_bias_aware']} | {r['increment_basis'] or ''} | {m['family_trials']} | {m['bonferroni_alpha']:.3g} |")
    pm = rep['programme_multiplicity_reporting_only']
    lines += ['', f"Programme context (reporting only, no verdict uses it): {pm['registered_trials']} registered trials in {pm['families']} spec families; "
              f"{pm['trials_with_raw_p']} carry a raw p; {pm['trials_surviving_holm_in_family_05']} survive Holm within family; "
              f"{pm['trials_surviving_programme_bonferroni_05']} survive programme Bonferroni."]
    lines += ['', f"All recorded verdicts reproduced: {rep['all_match_recorded']}. Changed by the bias rule: {rep['changed_by_bias_rule'] or 'none'}."]
    (OUT/'GATE_REPLAY.md').write_text('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
