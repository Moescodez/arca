#!/usr/bin/env python3
"""H3-GOLD-DXY-LAG-v1 DISCOVERY on consumed data (owner-approved spec, 2026-11-17). Not validation, not proof.

    .venv/bin/python scripts/research/h3_gold_dxy_lag_v1.py --plan
    .venv/bin/python scripts/research/h3_gold_dxy_lag_v1.py --register            # after the execution check passes
    .venv/bin/python scripts/research/h3_gold_dxy_lag_v1.py --discover XAU.csv     # once

Spec: docs/research/H3_GOLD_DOLLAR_LAG_DATA_CHECKS_AND_DRAFT_SPEC.md (section 2). Pine: arca_h3_dxy_lag_v1.pine, mirrored
by src/research/h3_dxy_lag_exec.py.

## Trial (1, counted)
H3-XAU-DXY: OANDA:XAUUSD 5m, partner TVC:DXY; Z = 4, lag threshold 0.5, stop 2 x ATR14, 3-bar time exit, cost 0.30;
discovery 2018-07-01..2024-06-30 (consumed; H2 used the same window, disclosed).

## Kill rule and promotion (frozen)
- Kill: median catch-up of LAG events, d x (close of bar t+3 - open of bar t+1), below the 0.30 round-trip cost -> stop.
- Promotion: kill rule passes, n >= 100 LAG trades, mean net R > 0, mean (R - twin R) > 0, LAG mean R above NOLAG mean R.
Session-cluster bootstrap 95% intervals (2,000, seed 20261126) are reported; no p-value gate in discovery. MID events are
descriptive only.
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

OUT = ROOT/'reports/research/h3_gold_dxy_lag_v1'
PINE = ROOT/'tradingview/pine/arca_h3_dxy_lag_v1_xau_disc.pine'
WINDOW = ('20180701', '20240630')
COST, BOOT, SEED, MIN_N = .30, 2000, 20261126, 100
SID = 'H3_GOLD_DXY_LAG_V1_DISCOVERY'


def spec():
    return {'id': 'H3-GOLD-DXY-LAG-v1-DISCOVERY', 'pine_sha256': hashlib.sha256(PINE.read_bytes()).hexdigest(),
            'mirror_sha256': hashlib.sha256((ROOT/'src/research/h3_dxy_lag_exec.py').read_bytes()).hexdigest(),
            'window': WINDOW, 'chart': 'OANDA:XAUUSD 5m', 'partner': 'TVC:DXY', 'cost_points': COST, 'sizing_product': 'MGC',
            'parameters': {'z': 4.0, 'sigma_bars': 1000, 'beta_bars': 1000, 'cluster_bars': 12, 'lag_max': .5, 'nolag_min': 1.0,
                           'stop_atr': 2.0, 'atr': 'ta.atr(14) gold 5m', 'hold_bars': 3, 'window_et': '08:00-15:55 bar starts, Mon-Fri',
                           'twin_offset_bars': '1-24, seed 20261125'},
            'kill_rule': 'median LAG catch-up < cost -> stop', 'promotion': 'module docstring', 'bootstrap': BOOT, 'seed': SEED, 'min_n': MIN_N,
            'validation_window': 'XAUUSD 2010-01..2015-06 (never used)',
            'doc': 'docs/research/H3_GOLD_DOLLAR_LAG_DATA_CHECKS_AND_DRAFT_SPEC.md'}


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


def boot(vals, sess, rng):
    by = defaultdict(list)
    for v, s in zip(vals, sess):
        by[s].append(v)
    keys = list(by)
    sums, cnts = np.array([sum(by[k]) for k in keys]), np.array([len(by[k]) for k in keys])
    idx = rng.integers(0, len(keys), size=(BOOT, len(keys)))
    b = sums[idx].sum(1) / np.maximum(cnts[idx].sum(1), 1)
    return [float(np.quantile(b, .025)), float(np.quantile(b, .975))]


def load(path):
    from h3_dxy_lag_parity import parse
    recs, seqs, unterminated = parse(path)
    s = sorted(seqs)
    integ = {'records': len(s), 'missing': len(set(range(s[0], s[-1] + 1)) - set(s)) if s else None, 'dups': len(s) - len(set(s)), 'unterminated': unterminated}
    if not s or integ['missing'] or integ['dups'] or integ['unterminated']:
        raise SystemExit(f'Integrity failed {integ}; nothing analysed')
    keep = lambda r: r.get('sig') and r['sig'] != 'na' and WINDOW[0] <= r['sig'][:8] <= WINDOW[1]
    return [r for r in recs if r['kind'] in ('C', 'T', 'U') and keep(r)], integ


def discover(path):
    from src.research import risk_scenarios as rs
    from src.research.h3_dxy_lag_exec import session_key
    pol = rs.load_policy()
    rng = np.random.default_rng(SEED)
    recs, integ = load(Path(path))
    cands = [r for r in recs if r['kind'] == 'C']
    twins = {r['pair']: r for r in recs if r['kind'] == 'T' and r['R'] is not None}
    cus = {(r['pat'], r['d'], r['sig']): r['cu'] for r in recs if r['kind'] == 'U'}
    o = {}
    for pat in ('LAG', 'NOLAG', 'MID'):
        sel = [c for c in cands if c['pat'] == pat]
        tr = [c for c in sel if c['R'] is not None]
        R = [c['R'] for c in tr]
        cu = [cus[(c['pat'], c['d'], c['sig'])] for c in sel if cus.get((c['pat'], c['d'], c['sig'])) is not None]
        x = {'signals': len(sel), 'skips': {k: sum(1 for c in sel if c['R'] is None and c['reason'] == k) for k in sorted({c['reason'] for c in sel if c['R'] is None})},
             'exits': {k: sum(1 for c in tr if c['reason'] == k) for k in sorted({c['reason'] for c in tr})}, 'all': stats(R),
             'by_side': {str(d): stats([c['R'] for c in tr if c['d'] == d]) for d in (-1, 1)},
             'by_year': {y: stats([c['R'] for c in tr if c['sig'][:4] == y]) for y in sorted({c['sig'][:4] for c in tr})},
             'cost_2x': stats([c['R'] - COST / abs(c['entry'] - c['stop']) for c in tr]),
             'catch_up': {'n': len(cu), 'median': float(np.median(cu)) if cu else None, 'mean': float(np.mean(cu)) if cu else None}}
        if len(tr) >= 2:
            x['all']['ci95'] = boot(R, [session_key(c['sig']) for c in tr], rng)
        if pat == 'LAG':
            pairs = [(c['R'] - twins[c['pair']]['R'], session_key(c['sig'])) for c in tr if c['pair'] in twins]
            x['twins'] = {'pairs': len(pairs), 'mean_diff': float(np.mean([v for v, _ in pairs])) if pairs else None,
                          'twin_mean_r': float(np.mean([twins[c['pair']]['R'] for c in tr if c['pair'] in twins])) if pairs else None}
            if len(pairs) >= 2:
                x['twins']['ci95'] = boot([v for v, _ in pairs], [s for _, s in pairs], rng)
            rows = [{'session': session_key(c['sig']), 'entry_ms': c['sig'], 'dir': c['d'], 'entry_px': c['entry'], 'stop_px': c['stop'], 'exit_px': c['exit']} for c in tr]
            x['sizing'] = {b: rs.summarize(rs.resize(rows, pol['products']['MGC'], b), b, 6.0, 'MGC') for b in (1000, 500, 250)} if rows else {}
        o[pat] = x
    lag, nolag = o['LAG'], o['NOLAG']
    kill_pass = lag['catch_up']['median'] is not None and lag['catch_up']['median'] >= COST
    ok = (kill_pass and lag['all']['n'] >= MIN_N and (lag['all'].get('mean_r') or 0) > 0 and (lag['twins'].get('mean_diff') or 0) > 0
          and nolag['all'].get('mean_r') is not None and lag['all']['mean_r'] > nolag['all']['mean_r'])
    return {'integrity': integ, 'patterns': o, 'kill_rule': {'median_catch_up': lag['catch_up']['median'], 'cost': COST, 'passed': kill_pass},
            'promoted': bool(ok), 'decision': 'PROMOTE_TO_VALIDATION' if ok else ('H3_STOPS_KILL_RULE' if not kill_pass else 'H3_STOPS_NOT_PROMOTED')}


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--plan', action='store_true')
    g.add_argument('--register', action='store_true')
    g.add_argument('--discover', nargs=1)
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
                hypothesis='H3-GOLD-DXY-LAG-v1 discovery: after a >= 4 sigma 5-minute dollar-index shock, spot gold that has not yet moved its share catches up over 3 bars by more than costs, beats random-time twins and beats no-lag shocks',
                strategy_id=SID, spec_sha256=sha,
                parameters={'kind': 'discovery_trial', 'trials': 1, 'spec': str((OUT/'spec.json').relative_to(ROOT)), 'owner_approval': 'owner approved the H3 spec 2026-11-17'},
                instrument='XAUUSD', timeframe='5m TradingView, simulated execution', partition='XAUUSD 2018-07..2024-06 (consumed)',
                status='REGISTERED_BEFORE_RUN', timestamp=datetime.now(timezone.utc).isoformat(), source='scripts/research/h3_gold_dxy_lag_v1.py')
        print(f'Registered {SID} (spec {sha[:12]}).')
        return 0
    if (OUT/'discovery.json').exists():
        raise SystemExit('Already analysed; never repeated.')
    if not (OUT/'spec.json').exists() or hashlib.sha256((OUT/'spec.json').read_bytes()).hexdigest() != sha:
        raise SystemExit('Not registered, or the spec changed since registration')
    res = discover(a.discover[0])
    res.update(spec_sha256=sha, export_sha256=hashlib.sha256(Path(a.discover[0]).read_bytes()).hexdigest(), completed_at=datetime.now(timezone.utc).isoformat())
    (OUT/'discovery.json').write_text(json.dumps(res, indent=1, default=str))
    h = hashlib.sha256((OUT/'discovery.json').read_bytes()).hexdigest()
    registry.record_spec_experiment_outcome(strategy_id=SID, spec_sha256=sha, outcome={'results_sha256': h, 'decision': res['decision'], 'kill_rule': res['kill_rule']},
                                            status='DISCOVERY_COMPLETE', source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({'decision': res['decision'], 'kill_rule': res['kill_rule'], 'integrity': res['integrity'],
                      'patterns': {p: {'all': x['all'], 'catch_up': x['catch_up'], **({'twins': x['twins']} if p == 'LAG' else {})} for p, x in res['patterns'].items()}}, indent=1, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
