#!/usr/bin/env python3
"""Longer-horizon DISCOVERY (H4-TREND-v1, H5-PULLBACK-v1, H6-TOM-v1) on NQ and GC daily data. Owner-approved spec 2026-11-17.
Not validation, not proof.

    .venv/bin/python scripts/research/d1_longer_horizon_v1.py --plan
    .venv/bin/python scripts/research/d1_longer_horizon_v1.py --register             # after both execution checks pass
    .venv/bin/python scripts/research/d1_longer_horizon_v1.py --discover NQ.csv GC.csv   # once

Spec: docs/research/LONGER_HORIZON_HYPOTHESES_2026-11-17.md section 6. Pine: arca_d1_longer_v1_{nq,gc}_disc.pine,
mirrored by src/research/d1_longer_exec.py.

## Trials (7, counted)
H4-NQ-20, H4-NQ-55, H4-GC-20, H4-GC-55, H5-NQ, H5-GC, H6-NQ. Discovery: NQ 1999-07-01..2012-12-28, GC 1990-01-01..2007-12-28 (last trading days inside the tester ranges).

## Gates per trial (frozen)
- Kill: mean gross R <= 0 (gross = before fees and roll charges; fills keep their tick slippage).
- Promotion: n >= 60; mean net R > 0; mean (R - twin R) > 0; positive mean R in >= 60% of discovery years with >= 3 trades;
  long side: mean long R above the buy-and-hold R of the same holds (hold days x that year's mean daily adjusted-price
  change, divided by the trade's initial risk).
Bootstrap 95% intervals cluster by entry month (2,000, seed 20261129). Volatility terciles are descriptive.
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
import numpy as np  # noqa: E402

OUT = ROOT/'reports/research/d1_longer_horizon_v1'
PINES = {k: ROOT/f'tradingview/pine/arca_d1_longer_v1_{k}.pine' for k in ('nq_disc', 'gc_disc')}
WINDOWS = {'NQ': ('19990701', '20121228'), 'GC': ('19900101', '20071228')}
COST = {'NQ': (.225, .725), 'GC': (.045, .245)}
PRODUCT = {'NQ': 'MNQ', 'GC': 'MGC'}
YEARS = {'NQ': 13.5, 'GC': 18.0}
TRIALS = [('H4-NQ-20', 'NQ', 'H4N20'), ('H4-NQ-55', 'NQ', 'H4N55'), ('H4-GC-20', 'GC', 'H4N20'), ('H4-GC-55', 'GC', 'H4N55'),
          ('H5-NQ', 'NQ', 'H5'), ('H5-GC', 'GC', 'H5'), ('H6-NQ', 'NQ', 'H6')]
BOOT, SEED, MIN_N = 2000, 20261129, 60
SID = 'D1_LONGER_HORIZON_V1_DISCOVERY'


def spec():
    return {'id': 'D1-LONGER-HORIZON-v1-DISCOVERY', 'pine_sha256': {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in PINES.items()},
            'mirror_sha256': hashlib.sha256((ROOT/'src/research/d1_longer_exec.py').read_bytes()).hexdigest(),
            'builder_sha256': hashlib.sha256((ROOT/'scripts/tradingview/build_d1_longer_horizon.py').read_bytes()).hexdigest(),
            'windows': WINDOWS, 'trials': [t[0] for t in TRIALS], 'costs_points': {k: {'round_turn': v[0], 'per_roll': v[1]} for k, v in COST.items()},
            'h6_settlement_slippage_points': 4.0, 'sizing': PRODUCT, 'risk_budgets_usd': [1000, 2500, 5000],
            'gates': 'module docstring', 'bootstrap': BOOT, 'seed': SEED, 'min_n': MIN_N,
            'validation_windows': {'NQ': '2013-01..2022-10', 'GC': '2008-01..2024-10'}, 'check_window': '2024-11..2025-12',
            'sealed': {'NQ': ['2022-11..2024-10', '2026-01-05+'], 'GC': ['2026-07+']},
            'doc': 'docs/research/LONGER_HORIZON_HYPOTHESES_2026-11-17.md#6'}


def stats(rs):
    if not rs:
        return {'n': 0}
    a = np.array(rs)
    eq = np.r_[0, np.cumsum(a)]
    streak = worst = 0
    for x in a:
        streak = streak + 1 if x < 0 else 0
        worst = max(worst, streak)
    w, lo = a[a > 0].sum(), -a[a < 0].sum()
    return {'n': len(a), 'mean_r': float(a.mean()), 'win_rate': float((a > 0).mean()), 'profit_factor_r': float(w / lo) if lo > 0 else None,
            'max_drawdown_r': float(np.max(np.maximum.accumulate(eq) - eq)), 'longest_losing_streak': worst, 'total_r': float(a.sum())}


def boot(vals, clus, rng):
    by = defaultdict(list)
    for v, s in zip(vals, clus):
        by[s].append(v)
    keys = list(by)
    sums, cnts = np.array([sum(by[k]) for k in keys]), np.array([len(by[k]) for k in keys])
    idx = rng.integers(0, len(keys), size=(BOOT, len(keys)))
    b = sums[idx].sum(1) / np.maximum(cnts[idx].sum(1), 1)
    return [float(np.quantile(b, .025)), float(np.quantile(b, .975))]


def load(path, window):
    from d1_longer_parity import parse
    recs, seqs, unterminated = parse(path)
    s = sorted(seqs)
    integ = {'records': len(s), 'missing': len(set(range(s[0], s[-1] + 1)) - set(s)) if s else None, 'dups': len(s) - len(set(s)), 'unterminated': unterminated}
    if not s or integ['missing'] or integ['dups'] or integ['unterminated']:
        raise SystemExit(f'Integrity failed {integ}; nothing analysed')
    keep = lambda r: r.get('en') and window[0] <= r['en'] <= window[1]
    return [r for r in recs if (r['kind'] in ('C', 'T') and keep(r)) or r['kind'] == 'Y'], integ


def discover(paths):
    from src.research import risk_scenarios as rs
    pol = rs.load_policy()
    rng = np.random.default_rng(SEED)
    data, res = {}, {'integrity': {}, 'trials': {}}
    for mk, p in zip(('NQ', 'GC'), paths):
        data[mk], res['integrity'][mk] = load(Path(p), WINDOWS[mk])
    for name, mk, pat in TRIALS:
        recs = data[mk]
        fee, roll = COST[mk]
        drift = {r['y']: (r['c'] - r['o']) / max(r['b'], 1) for r in recs if r['kind'] == 'Y'}
        tr = [r for r in recs if r['kind'] == 'C' and r['pat'] == pat and r['R'] is not None]
        tkey = (lambda r: r['en'][:6]) if pat == 'H6' else (lambda r: r['pair'])   # H6 benchmark: same-month window
        twins = {tkey(r): r for r in recs if r['kind'] == 'T' and r['pat'] == pat and r['R'] is not None}
        risk = lambda c: abs(c['entry'] - c['stop'])
        R = [c['R'] for c in tr]
        gross = [c['R'] + (fee + c['rolls'] * roll) / risk(c) for c in tr]
        month = [c['en'][:6] for c in tr]
        x = {'n': len(tr), 'all': stats(R), 'gross_mean_r': float(np.mean(gross)) if gross else None,
             'exits': {k: sum(1 for c in tr if c['reason'] == k) for k in sorted({c['reason'] for c in tr})},
             'by_side': {str(d): stats([c['R'] for c in tr if c['d'] == d]) for d in (-1, 1)},
             'by_year': {y: stats([c['R'] for c in tr if c['en'][:4] == y]) for y in sorted({c['en'][:4] for c in tr})},
             'by_vol_tercile': {v: stats([c['R'] for c in tr if c['F'].startswith('v' + v)]) for v in ('0', '1', '2', '-1')},
             'cost_2x': stats([c['R'] - (fee + c['rolls'] * roll) / risk(c) for c in tr]),
             'mean_hold_days': float(np.mean([c['n'] for c in tr])) if tr else None, 'rolls_held': int(sum(c['rolls'] for c in tr))}
        if len(tr) >= 2:
            x['all']['ci95'] = boot(R, month, rng)
        pairs = [(c['R'] - twins[tkey(c)]['R'], c['en'][:6]) for c in tr if tkey(c) in twins]
        x['twins'] = {'pairs': len(pairs), 'mean_diff': float(np.mean([v for v, _ in pairs])) if pairs else None,
                      'twin_mean_r': float(np.mean([twins[tkey(c)]['R'] for c in tr if tkey(c) in twins])) if pairs else None}
        if len(pairs) >= 2:
            x['twins']['ci95'] = boot([v for v, _ in pairs], [s for _, s in pairs], rng)
        longs = [c for c in tr if c['d'] == 1]
        bh = [c['n'] * drift.get(c['en'][:4], 0.0) / risk(c) for c in longs]
        x['long_vs_buy_hold'] = {'n': len(longs), 'long_mean_r': float(np.mean([c['R'] for c in longs])) if longs else None,
                                 'buy_hold_mean_r': float(np.mean(bh)) if bh else None}
        yrs = [v for v in x['by_year'].values() if v['n'] >= 3]
        x['years_positive'] = {'positive': sum(v['mean_r'] > 0 for v in yrs), 'eligible': len(yrs)}
        rows = [{'session': c['en'], 'entry_ms': c['en'], 'dir': c['d'], 'entry_px': c['entry'], 'stop_px': c['stop'], 'exit_px': c['exit']} for c in tr]
        x['sizing'] = {b: rs.summarize(rs.resize(rows, pol['products'][PRODUCT[mk]], b), b, YEARS[mk], PRODUCT[mk]) for b in (1000, 2500, 5000)} if rows else {}
        kill = x['gross_mean_r'] is None or x['gross_mean_r'] <= 0
        lv = x['long_vs_buy_hold']
        ok = (not kill and x['n'] >= MIN_N and (x['all'].get('mean_r') or 0) > 0 and (x['twins']['mean_diff'] or 0) > 0
              and x['years_positive']['eligible'] > 0 and x['years_positive']['positive'] >= .6 * x['years_positive']['eligible']
              and (lv['n'] == 0 or (lv['long_mean_r'] is not None and lv['long_mean_r'] > lv['buy_hold_mean_r'])))
        x['killed'], x['promoted'] = bool(kill), bool(ok)
        res['trials'][name] = x
    res['promoted'] = [k for k, v in res['trials'].items() if v['promoted']]
    res['decision'] = 'PROMOTE_TO_VALIDATION' if res['promoted'] else 'NO_TRIAL_PROMOTED'
    return res


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--plan', action='store_true')
    g.add_argument('--register', action='store_true')
    g.add_argument('--discover', nargs=2)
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
                hypothesis='Longer-horizon discovery: multi-day trend breakouts (H4), pullbacks within a daily trend (H5) and the NQ turn-of-month (H6) earn positive net R on back-adjusted daily NQ/GC futures, beat random-time twins and (long side) buy-and-hold',
                strategy_id=SID, spec_sha256=sha,
                parameters={'kind': 'discovery_trial_family', 'trials': len(TRIALS), 'spec': str((OUT/'spec.json').relative_to(ROOT)), 'owner_approval': 'owner approved the H4-H6 specs 2026-11-17'},
                instrument='NQ, GC', timeframe='1D TradingView, simulated execution, back-adjusted',
                partition='NQ 1999-07..2012-12; GC 1990-01..2007-12 (discovery)',
                status='REGISTERED_BEFORE_RUN', timestamp=datetime.now(timezone.utc).isoformat(), source='scripts/research/d1_longer_horizon_v1.py')
        print(f'Registered {SID} (spec {sha[:12]}, {len(TRIALS)} trials).')
        return 0
    if (OUT/'discovery.json').exists():
        raise SystemExit('Already analysed; never repeated.')
    if not (OUT/'spec.json').exists() or hashlib.sha256((OUT/'spec.json').read_bytes()).hexdigest() != sha:
        raise SystemExit('Not registered, or the spec changed since registration')
    res = discover(a.discover)
    res.update(spec_sha256=sha, export_sha256=[hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in a.discover], completed_at=datetime.now(timezone.utc).isoformat())
    (OUT/'discovery.json').write_text(json.dumps(res, indent=1, default=str))
    h = hashlib.sha256((OUT/'discovery.json').read_bytes()).hexdigest()
    registry.record_spec_experiment_outcome(strategy_id=SID, spec_sha256=sha, outcome={'results_sha256': h, 'promoted': res['promoted'], 'decision': res['decision']},
                                            status='DISCOVERY_COMPLETE', source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({'decision': res['decision'], 'promoted': res['promoted'], 'integrity': res['integrity'],
                      'trials': {k: {'n': v['n'], 'mean_r': v['all'].get('mean_r'), 'gross': v['gross_mean_r'], 'twin_diff': v['twins']['mean_diff'],
                                     'years': v['years_positive'], 'killed': v['killed'], 'promoted': v['promoted']} for k, v in res['trials'].items()}}, indent=1, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
