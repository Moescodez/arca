#!/usr/bin/env python3
"""H5-PULLBACK-v1 VALIDATION on NQ 2013-01-02..2022-10-28 (owner approved 2026-11-17). The one trial promoted by
D1_LONGER_HORIZON_V1_DISCOVERY. Not proof of profitability; a pass means forward-paper eligibility only.

    .venv/bin/python scripts/research/d1_h5_validation_v1.py --plan
    .venv/bin/python scripts/research/d1_h5_validation_v1.py --register          # after owner approval (given)
    .venv/bin/python scripts/research/d1_h5_validation_v1.py --analyse EXPORT.csv   # once

## Rule
Frozen H5-PULLBACK-v1 exactly as in discovery (Pine arca_d1_longer_v1_nq_h5val.pine, rendered from the registered
template with H4/H6 switched off). Costs 0.225 points per round turn, 0.725 per roll held; fills as discovery.

## Tests (Holm across both)
| Test | Hypothesis | Method |
|---|---|---|
| H1 | mean net R > 0 | entry-month cluster bootstrap (2,000, seed 20261130), one-sided p = share of means <= 0 |
| H2 | mean (R - twin R) > 0 | same, paired with its twin |

## Verdict (frozen; spec section 6)
| Verdict | Rule |
|---|---|
| SUPPORTED_FOR_FORWARD_PAPER | >= 100 trades, H1 and H2 Holm p < 0.05, positive mean R in >= 5 of the 10 years 2013-2022, mean R > 0 at 2x cost |
| INCONCLUSIVE | < 100 trades (every other condition reported) |
| NOT_VALIDATED | everything else |

## Reported (no test)
By year, by side, volatility tercile, exits, rolls, long R vs buy-and-hold for the same days, MNQ sizing at $1,000,
$2,500 and $5,000 (back-adjusted price distances; not-executable counts).

## Disclosures
Discovery CIs (mean and vs twins) both included zero; NQ 2013-2022 was used before by intraday studies (wedge, H1, H2
discovery 2019-22), never by a daily rule; 2022 is partial (to Oct 28).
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
sys.path.insert(0, str(ROOT/'scripts/tradingview'))
sys.path.insert(0, str(ROOT/'scripts/research'))
import numpy as np  # noqa: E402

OUT = ROOT/'reports/research/d1_h5_validation_v1'
PINE = ROOT/'tradingview/pine/arca_d1_longer_v1_nq_h5val.pine'
WINDOW = ('20130102', '20221028')
YEARS = [str(y) for y in range(2013, 2023)]
FEE, ROLL = .225, .725
BOOT, SEED, ALPHA, MIN_TRADES = 2000, 20261130, .05, 100
SID = 'D1_H5_NQ_VALIDATION_V1'


def spec():
    return {'id': 'D1-H5-NQ-VALIDATION-v1', 'pine_sha256': hashlib.sha256(PINE.read_bytes()).hexdigest(),
            'builder_sha256': hashlib.sha256((ROOT/'scripts/tradingview/build_d1_h5_validation.py').read_bytes()).hexdigest(),
            'template_builder_sha256': hashlib.sha256((ROOT/'scripts/tradingview/build_d1_longer_horizon.py').read_bytes()).hexdigest(),
            'discovery_spec': 'reports/research/d1_longer_horizon_v1/spec.json', 'window': WINDOW, 'costs_points': {'round_turn': FEE, 'per_roll': ROLL},
            'bootstrap': BOOT, 'seed': SEED, 'alpha': ALPHA, 'min_trades': MIN_TRADES, 'years': YEARS, 'rules': 'module docstring',
            'sealed': ['NQ 2022-11..2024-10', 'NQ 2026-01-05+']}


def stats(rs):
    if not rs:
        return {'n': 0}
    a = np.array(rs)
    eq = np.r_[0, np.cumsum(a)]
    w, lo = a[a > 0].sum(), -a[a < 0].sum()
    return {'n': len(a), 'mean_r': float(a.mean()), 'win_rate': float((a > 0).mean()), 'profit_factor_r': float(w / lo) if lo > 0 else None,
            'max_drawdown_r': float(np.max(np.maximum.accumulate(eq) - eq)), 'total_r': float(a.sum())}


def boot(vals, clus, rng):
    by = defaultdict(list)
    for v, s in zip(vals, clus):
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
    from d1_longer_parity import parse
    from src.research import risk_scenarios as rs
    recs, seqs, unterminated = parse(path)
    s = sorted(seqs)
    integ = {'records': len(s), 'missing': len(set(range(s[0], s[-1] + 1)) - set(s)) if s else None, 'dups': len(s) - len(set(s)), 'unterminated': unterminated}
    if not s or integ['missing'] or integ['dups'] or integ['unterminated']:
        raise SystemExit(f'Integrity failed {integ}; nothing analysed')
    inw = lambda r: r.get('en') and WINDOW[0] <= r['en'] <= WINDOW[1]
    other = sorted({r['pat'] for r in recs if r['kind'] in ('C', 'T') and r['pat'] != 'H5'})
    if other:
        raise SystemExit(f'Unexpected trials in the validation export: {other}')
    tr = [r for r in recs if r['kind'] == 'C' and r['pat'] == 'H5' and r['R'] is not None and inw(r)]
    twins = {r['pair']: r for r in recs if r['kind'] == 'T' and r['pat'] == 'H5' and r['R'] is not None}
    drift = {r['y']: (r['c'] - r['o']) / max(r['b'], 1) for r in recs if r['kind'] == 'Y'}
    risk = lambda c: abs(c['entry'] - c['stop'])
    rng = np.random.default_rng(SEED)
    R, month = [c['R'] for c in tr], [c['en'][:6] for c in tr]
    res = {'integrity': integ, 'all': stats(R), 'gross_mean_r': float(np.mean([c['R'] + (FEE + c['rolls'] * ROLL) / risk(c) for c in tr])) if tr else None,
           'exits': {k: sum(1 for c in tr if c['reason'] == k) for k in sorted({c['reason'] for c in tr})},
           'by_side': {str(d): stats([c['R'] for c in tr if c['d'] == d]) for d in (-1, 1)},
           'by_year': {y: stats([c['R'] for c in tr if c['en'][:4] == y]) for y in YEARS},
           'by_vol_tercile': {v: stats([c['R'] for c in tr if c['F'].startswith('v' + v)]) for v in ('0', '1', '2', '-1')},
           'cost_2x': stats([c['R'] - (FEE + c['rolls'] * ROLL) / risk(c) for c in tr]),
           'mean_hold_days': float(np.mean([c['n'] for c in tr])) if tr else None, 'rolls_held': int(sum(c['rolls'] for c in tr))}
    ps = {}
    if len(tr) >= 2:
        b = boot(R, month, rng)
        res['all']['ci95'] = [float(np.quantile(b, .025)), float(np.quantile(b, .975))]
        ps['H1'] = float(np.mean(b <= 0))
    pairs = [(c['R'] - twins[c['pair']]['R'], c['en'][:6]) for c in tr if c['pair'] in twins]
    res['twins'] = {'pairs': len(pairs), 'mean_diff': float(np.mean([v for v, _ in pairs])) if pairs else None,
                    'twin_mean_r': float(np.mean([twins[c['pair']]['R'] for c in tr if c['pair'] in twins])) if pairs else None,
                    'dropped': sum(1 for r in recs if r['kind'] == 'T' and r['reason'] == 'DROPPED')}
    if len(pairs) >= 2:
        bd = boot([v for v, _ in pairs], [m for _, m in pairs], rng)
        res['twins']['ci95'] = [float(np.quantile(bd, .025)), float(np.quantile(bd, .975))]
        ps['H2'] = float(np.mean(bd <= 0))
    hp = holm(ps)
    res['tests'] = {k: {'p': ps[k], 'holm_p': hp[k]} for k in ps}
    longs = [c for c in tr if c['d'] == 1]
    res['long_vs_buy_hold'] = {'n': len(longs), 'long_mean_r': float(np.mean([c['R'] for c in longs])) if longs else None,
                               'buy_hold_mean_r': float(np.mean([c['n'] * drift.get(c['en'][:4], 0.0) / risk(c) for c in longs])) if longs else None}
    res['positive_years'] = sum(1 for y in YEARS if (res['by_year'][y].get('mean_r') or 0) > 0)
    rows = [{'session': c['en'], 'entry_ms': c['en'], 'dir': c['d'], 'entry_px': c['entry'], 'stop_px': c['stop'], 'exit_px': c['exit']} for c in tr]
    pol = rs.load_policy()
    res['sizing'] = {b: rs.summarize(rs.resize(rows, pol['products']['MNQ'], b), b, 9.8, 'MNQ') for b in (1000, 2500, 5000)} if rows else {}
    t = res['tests']
    if len(tr) < MIN_TRADES:
        res['verdict'] = 'INCONCLUSIVE'
    elif (t.get('H1', {}).get('holm_p', 1) < ALPHA and t.get('H2', {}).get('holm_p', 1) < ALPHA and res['positive_years'] >= 5
          and (res['cost_2x'].get('mean_r') or 0) > 0):
        res['verdict'] = 'SUPPORTED_FOR_FORWARD_PAPER'
    else:
        res['verdict'] = 'NOT_VALIDATED'
    return res


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--plan', action='store_true')
    g.add_argument('--register', action='store_true')
    g.add_argument('--analyse', nargs=1)
    a = ap.parse_args()
    from src.research import experiment_registry as registry
    sb = json.dumps(spec(), sort_keys=True, indent=1).encode()
    sha = hashlib.sha256(sb).hexdigest()
    if a.plan:
        print(sha)
        print(sb.decode())
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    if a.register:
        (OUT/'spec.json').write_bytes(sb)
        if not any(r.get('spec_sha256') == sha for r in registry.read_registry()):
            registry.register_experiment(
                hypothesis='H5-PULLBACK-v1 validation: buying 5-day pullbacks (selling rallies) within an established daily NQ trend earns positive net R and beats random-time twins on NQ 2013-01..2022-10',
                strategy_id=SID, spec_sha256=sha,
                parameters={'kind': 'validation_trial', 'trials': 1, 'tests': 2, 'spec': str((OUT/'spec.json').relative_to(ROOT)), 'owner_approval': 'owner approved H5-NQ validation 2026-11-17'},
                instrument='NQ', timeframe='1D TradingView, simulated execution, back-adjusted', partition='NQ 2013-01-02..2022-10-28 (validation)',
                status='REGISTERED_BEFORE_RUN', timestamp=datetime.now(timezone.utc).isoformat(), source='scripts/research/d1_h5_validation_v1.py')
        print(f'Registered {SID} (spec {sha[:12]}).')
        return 0
    if (OUT/'validation.json').exists():
        raise SystemExit('Already analysed; never repeated.')
    if not (OUT/'spec.json').exists() or hashlib.sha256((OUT/'spec.json').read_bytes()).hexdigest() != sha:
        raise SystemExit('Not registered, or the spec changed since registration')
    res = analyse(a.analyse[0])
    res.update(spec_sha256=sha, export_sha256=hashlib.sha256(Path(a.analyse[0]).read_bytes()).hexdigest(), completed_at=datetime.now(timezone.utc).isoformat())
    (OUT/'validation.json').write_text(json.dumps(res, indent=1, default=str))
    h = hashlib.sha256((OUT/'validation.json').read_bytes()).hexdigest()
    registry.record_spec_experiment_outcome(strategy_id=SID, spec_sha256=sha, outcome={'results_sha256': h, 'verdict': res['verdict'], 'tests': res['tests']},
                                            status='VALIDATION_COMPLETE', source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({k: res[k] for k in ('verdict', 'integrity', 'all', 'twins', 'tests', 'positive_years', 'cost_2x')}, indent=1, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
