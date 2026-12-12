#!/usr/bin/env python3
"""H1-OVERNIGHT-GAP-v1 VALIDATION of the discovery-promoted variants on NQ 2011-11..2019-10 (used only for wedge
signals; no gap statistic ever computed). Not proof of profitability.

    .venv/bin/python scripts/research/h1_overnight_gap_validation_v1.py --plan
    .venv/bin/python scripts/research/h1_overnight_gap_validation_v1.py --register     # only after owner approval
    .venv/bin/python scripts/research/h1_overnight_gap_validation_v1.py --analyse EXPORT.csv   # once

## Variants (promoted by the frozen discovery rule; discovery.json)
- V3: FOLLOW, |g| ≥ 0.25. V4: FOLLOW, |g| ≥ 0.5 (V4 is a subset of V3; disclosed).
- Rules, execution, twins and costs exactly as in discovery (same Pine logic; run copy differs only in title and dates).

## Tests (Holm across all four)
| Test | Hypothesis | Method |
|---|---|---|
| H1_V3, H1_V4 | mean net R > 0 | session-cluster bootstrap (2,000, seed 20261122), one-sided |
| H2_V3, H2_V4 | mean (R − twin R) > 0 | same |

## Verdict per variant (frozen, as WEDGE-VALIDATION-V1)
| Verdict | Rule |
|---|---|
| SUPPORTED_FOR_FORWARD_PAPER | ≥ 100 trades, H1 and H2 Holm p < 0.05, mean R > 0 in ≥ 5 of 8 years 2012–2019, mean R > 0 at 2× cost |
| INCONCLUSIVE | < 100 trades |
| NOT_VALIDATED | everything else |

## Reported (no test)
Overlap (trades per session, V3/V4 shared trades); by year; ATR14-in-points tercile of the session (regime); gap size band; exit mix; skips; $1,000/$500/$250 sizing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/'scripts/research'))
sys.path.insert(0, str(ROOT/'scripts/tradingview'))
import numpy as np  # noqa: E402
import h1_overnight_gap_v1 as disc  # noqa: E402

OUT = ROOT/'reports/research/h1_overnight_gap_v1'
PINE = ROOT/'tradingview/pine/arca_h1_overnight_gap_v1_nq_val.pine'
WINDOW = ('20111121', '20191031')
VARIANTS = ('V3', 'V4')
COST, BOOT, SEED, ALPHA, MIN_TRADES = .225, 2000, 20261122, .05, 100
YEARS = [str(y) for y in range(2012, 2020)]
SID = 'H1_OVERNIGHT_GAP_V1_VALIDATION'


def spec():
    d = json.loads((OUT/'discovery.json').read_text())
    return {'id': 'H1-OVERNIGHT-GAP-v1-VALIDATION', 'symbol': 'CME_MINI:NQ1! (electronic chart)',
            'pine_sha256': hashlib.sha256(PINE.read_bytes()).hexdigest(), 'discovery_sha256': hashlib.sha256((OUT/'discovery.json').read_bytes()).hexdigest(),
            'promoted_by_discovery': d['promoted'], 'variants': {v: disc.VARIANTS[v] for v in VARIANTS}, 'window': WINDOW, 'cost_points': COST,
            'bootstrap': BOOT, 'seed': SEED, 'alpha': ALPHA, 'min_trades': MIN_TRADES, 'years': YEARS, 'rules': 'module docstring',
            'disclosures': ['V4 is nested in V3', 'discovery CIs all included zero', 'FADE (not promoted) was also positive in discovery',
                            'validation dates were used once before, for wedge signals only']}


def boot(vals, sess, rng):
    by = defaultdict(list)
    for v, s in zip(vals, sess):
        by[s].append(v)
    keys = list(by)
    sums, cnts = np.array([sum(by[k]) for k in keys]), np.array([len(by[k]) for k in keys])
    idx = rng.integers(0, len(keys), size=(BOOT, len(keys)))
    return sums[idx].sum(1) / np.maximum(cnts[idx].sum(1), 1)


def holm(ps):
    items = sorted(ps.items(), key=lambda kv: kv[1])
    out, run = {}, 0.0
    for i, (k, p) in enumerate(items):
        run = max(run, min(1.0, p * (len(items) - i)))
        out[k] = run
    return out


def analyse(path):
    rng = np.random.default_rng(SEED)
    recs, integ = disc.load(Path(path), WINDOW)
    cands = [r for r in recs if r['kind'] == 'C']
    twins = {r['pair']: r for r in recs if r['kind'] == 'T'}
    sess = [r for r in recs if r['kind'] == 'E']
    res = {'integrity': integ, 'sessions': {'n': len(sess), 'by_eligibility': {e: sum(1 for s in sess if s['elig'] == e) for e in sorted({s['elig'] for s in sess})}}, 'variants': {}}
    from src.research import risk_scenarios as rs
    prod = rs.load_policy()['products']['MNQ']
    atrs = sorted(disc.feat(c['F']).get('a') or 0 for c in cands)
    q1, q2 = (np.quantile(atrs, 1 / 3), np.quantile(atrs, 2 / 3)) if atrs else (0, 0)
    ps = {}
    for v in VARIANTS:
        sel = [c for c in cands if disc.select(c, v)]
        tr = [c for c in sel if c['R'] is not None]
        R = [c['R'] for c in tr]
        o = {'signals': len(sel), 'skips': dict(defaultdict(int, {x: sum(1 for c in sel if c['R'] is None and c['reason'] == x) for x in {c['reason'] for c in sel if c['R'] is None}})),
             'exits': {x: sum(1 for c in tr if c['reason'] == x) for x in sorted({c['reason'] for c in tr})}, 'all': disc.stats(R)}
        if len(tr) >= 2:
            b = boot(R, [c['sig'][:8] for c in tr], rng)
            o['all']['ci95'] = [float(np.quantile(b, .025)), float(np.quantile(b, .975))]
            ps[('H1', v)] = float(np.mean(b <= 0))
        pairs = [(c['R'] - twins[c['pair']]['R'], c['sig'][:8]) for c in tr if c['pair'] in twins and twins[c['pair']]['R'] is not None]
        o['twins'] = {'pairs': len(pairs), 'mean_diff': float(np.mean([x for x, _ in pairs])) if pairs else None,
                      'twin_mean_r': float(np.mean([twins[c['pair']]['R'] for c in tr if c['pair'] in twins])) if pairs else None}
        if len(pairs) >= 2:
            bd = boot([x for x, _ in pairs], [s for _, s in pairs], rng)
            o['twins']['ci95'] = [float(np.quantile(bd, .025)), float(np.quantile(bd, .975))]
            ps[('H2', v)] = float(np.mean(bd <= 0))
        o['by_year'] = {y: disc.stats([c['R'] for c in tr if c['sig'][:4] == y]) for y in YEARS}
        o['cost_2x'] = disc.stats([c['R'] - COST / abs(c['entry'] - c['stop']) for c in tr])
        fe = [(c, disc.feat(c['F'])) for c in tr]
        o['by_atr_tercile'] = {k: disc.stats([c['R'] for c, f in fe if (lambda a: 'low' if a <= q1 else 'mid' if a <= q2 else 'high')(f.get('a') or 0) == k]) for k in ('low', 'mid', 'high')}
        o['by_gap_band'] = {k: disc.stats([c['R'] for c, f in fe if lo <= abs(f.get('g') or 0) < hi]) for k, lo, hi in (('0.25-0.5', .25, .5), ('0.5-1', .5, 1), ('>=1', 1, 99))}
        rows = [{'session': c['sig'][:8], 'entry_ms': c['sig'], 'dir': c['d'], 'entry_px': c['entry'], 'stop_px': c['stop'], 'exit_px': c['exit']} for c in tr]
        o['sizing_mnq_equivalent'] = {b_: rs.summarize(rs.resize(rows, prod, b_), b_, 8.0, 'MNQ') for b_ in (1000, 500, 250)} if rows else {}
        res['variants'][v] = o
    # overlap (descriptive, owner request): trades per session within a variant, and V3/V4 shared trades
    per = {v: defaultdict(int) for v in VARIANTS}
    for v in VARIANTS:
        for c in cands:
            if c['R'] is not None and disc.select(c, v):
                per[v][c['sig'][:8]] += 1
    shared = set(per['V3']) & set(per['V4'])
    res['overlap'] = {'max_trades_per_session': {v: max(per[v].values(), default=0) for v in VARIANTS},
                      'v4_trades_also_in_v3': len(shared), 'v4_trades': len(per['V4']),
                      'note': 'one trade per session per variant, all flat by 12:00, so no same-variant overlap; V4 is nested in V3'}
    hp = holm(ps)
    for (h, v), p in hp.items():
        res['variants'][v].setdefault('tests', {})[h] = {'p': ps[(h, v)], 'holm_p': p}
    for v in VARIANTS:
        o = res['variants'][v]
        t = o.get('tests', {})
        o['positive_years'] = sum(1 for y in YEARS if (o['by_year'][y].get('mean_r') or 0) > 0)
        if o['all']['n'] < MIN_TRADES:
            o['verdict'] = 'INCONCLUSIVE'
        elif (t.get('H1', {}).get('holm_p', 1) < ALPHA and t.get('H2', {}).get('holm_p', 1) < ALPHA and o['positive_years'] >= 5
              and (o['cost_2x'].get('mean_r') or 0) > 0 and o['all']['mean_r'] > 0):
            o['verdict'] = 'SUPPORTED_FOR_FORWARD_PAPER'
        else:
            o['verdict'] = 'NOT_VALIDATED'
    return res


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--plan', action='store_true')
    g.add_argument('--register', action='store_true')
    g.add_argument('--analyse')
    a = ap.parse_args()
    from src.research import experiment_registry as registry
    sb = json.dumps(spec(), sort_keys=True, indent=1).encode()
    sha = hashlib.sha256(sb).hexdigest()
    if a.plan:
        print(sha)
        print(sb.decode())
        return 0
    if a.register:
        (OUT/'validation_spec.json').write_bytes(sb)
        if not any(r.get('spec_sha256') == sha for r in registry.read_registry()):
            registry.register_experiment(
                hypothesis='H1-OVERNIGHT-GAP-v1 validation: NQ gap-follow V3 (|g|>=0.25) and V4 (|g|>=0.5) have positive net R and beat random-time twins on NQ 2011-11..2019-10',
                strategy_id=SID, spec_sha256=sha,
                parameters={'kind': 'formal_trading_rule_validation', 'trials': 4, 'spec': str((OUT/'validation_spec.json').relative_to(ROOT)), 'owner_approval': 'required before run'},
                instrument='NQ', timeframe='5m TradingView electronic chart, simulated execution', partition='NQ 2011-11-21..2019-10-31 (used once, wedge signals only)',
                status='REGISTERED_BEFORE_RUN', timestamp=datetime.now(timezone.utc).isoformat(), source='scripts/research/h1_overnight_gap_validation_v1.py')
        print(f'Registered {SID} (spec {sha[:12]}).')
        return 0
    if (OUT/'validation.json').exists():
        raise SystemExit('Already analysed; never repeated.')
    if not (OUT/'validation_spec.json').exists() or hashlib.sha256((OUT/'validation_spec.json').read_bytes()).hexdigest() != sha:
        raise SystemExit('Not registered, or the spec changed since registration')
    res = analyse(a.analyse)
    res.update(spec_sha256=sha, export_sha256=hashlib.sha256(Path(a.analyse).read_bytes()).hexdigest(), completed_at=datetime.now(timezone.utc).isoformat())
    (OUT/'validation.json').write_text(json.dumps(res, indent=1, default=str))
    h = hashlib.sha256((OUT/'validation.json').read_bytes()).hexdigest()
    registry.record_spec_experiment_outcome(strategy_id=SID, spec_sha256=sha, outcome={'results_sha256': h, 'verdicts': {v: res['variants'][v]['verdict'] for v in VARIANTS}},
                                            status='VALIDATION_COMPLETE', source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({v: {k: res['variants'][v][k] for k in ('verdict', 'signals', 'all', 'twins', 'positive_years', 'cost_2x')} for v in VARIANTS}, indent=1, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
