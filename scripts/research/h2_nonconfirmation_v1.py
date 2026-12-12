#!/usr/bin/env python3
"""H2-NONCONFIRMATION-v1 DISCOVERY on consumed data (owner-approved spec, 2026-11-17). Not validation, not proof.

    .venv/bin/python scripts/research/h2_nonconfirmation_v1.py --plan
    .venv/bin/python scripts/research/h2_nonconfirmation_v1.py --register            # after both execution checks pass
    .venv/bin/python scripts/research/h2_nonconfirmation_v1.py --discover NQ_A.csv NQ_B.csv XAU.csv   # once

Spec: docs/research/H2_NONCONFIRMATION_DATA_CHECKS_AND_DRAFT_SPEC.md (section 2). Pine: arca_h2_nonconfirmation_v1.pine,
mirrored by src/research/h2_nonconf_exec.py.

## Trials (2, counted)
- H2-NQ: NQ (primary) vs ES; discovery NQ 2019-11-01..2022-10-31 and 2025-01-02..2025-12-31.
- H2-XAU: OANDA:XAUUSD vs OANDA:XAGUSD; discovery 2018-07-01..2024-06-30.

## Promotion per market (frozen)
n ≥ 50 NC trades, mean net R > 0, mean (R − twin R) > 0, and NC mean R above the confirmed-extreme (CF) mean R.
Session-cluster bootstrap 95% intervals (2,000, seed 20261124) are reported; no p-value gate in discovery.

## Implementation note (disclosed)
The approved draft said "session at least 200 bars so far" for gold; read literally that allows no event before 10:40 ET
and contradicts the 03:00 window. Implemented as: at least 100 session bars before the event (excludes Sunday-evening
fragments) and full sessions for ATR = at least 200 bars. Owner informed before registration.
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

OUT = ROOT/'reports/research/h2_nonconfirmation_v1'
PINES = {k: ROOT/f'tradingview/pine/arca_h2_nonconfirmation_v1_{k}.pine' for k in ('nq_disc_a', 'nq_disc_b', 'xau_disc')}
WINDOWS = {'NQ_A': ('20191101', '20221031'), 'NQ_B': ('20250102', '20251231'), 'XAU': ('20180701', '20240630')}
MARKETS = {'H2-NQ': (('NQ_A', 'NQ_B'), .225, 'MNQ'), 'H2-XAU': (('XAU',), .30, 'MGC')}
BOOT, SEED, MIN_N = 2000, 20261124, 50
SID = 'H2_NONCONFIRMATION_V1_DISCOVERY'


def spec():
    return {'id': 'H2-NONCONFIRMATION-v1-DISCOVERY', 'pine_sha256': {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in PINES.items()},
            'mirror_sha256': hashlib.sha256((ROOT/'src/research/h2_nonconf_exec.py').read_bytes()).hexdigest(),
            'windows': WINDOWS, 'markets': {k: {'parts': v[0], 'cost_points': v[1], 'sizing_product': v[2]} for k, v in MARKETS.items()},
            'parameters': {'y_min': .10, 'stop_buffer_atr': .10, 'target_r': 1.5, 'hold_bars': 12, 'min_risk_atr': .05,
                           'index_window_et': '10:00-14:55 bar starts', 'gold_window_et': '03:00-11:55 bar starts',
                           'gold_partner_run': 13, 'gold_min_session_bars_before_event': 100, 'gold_full_session_bars': 200},
            'bootstrap': BOOT, 'seed': SEED, 'min_n': MIN_N, 'promotion': 'module docstring',
            'validation_windows': {'H2-NQ': 'NQ 2011-12..2019-10 (used for wedge and H1; disclosed)', 'H2-XAU': 'XAUUSD 2010-01..2015-06 (never used)'},
            'doc': 'docs/research/H2_NONCONFIRMATION_DATA_CHECKS_AND_DRAFT_SPEC.md'}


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


def load(path, window):
    from h2_nonconf_parity import parse
    recs, seqs, unterminated = parse(path)
    s = sorted(seqs)
    integ = {'records': len(s), 'missing': len(set(range(s[0], s[-1] + 1)) - set(s)) if s else None, 'dups': len(s) - len(set(s)), 'unterminated': unterminated}
    if not s or integ['missing'] or integ['dups'] or integ['unterminated']:
        raise SystemExit(f'Integrity failed {integ}; nothing analysed')
    return [r for r in recs if r['kind'] in ('C', 'T') and r['sig'] and r['sig'] != 'na' and window[0] <= r['sig'][:8] <= window[1]], integ


def discover(paths):
    from src.research import risk_scenarios as rs
    pol = rs.load_policy()
    rng = np.random.default_rng(SEED)
    files = dict(zip(WINDOWS, paths))
    res = {'integrity': {}, 'markets': {}}
    for mk, (parts, cost, prod) in MARKETS.items():
        recs = []
        for p in parts:
            r, res['integrity'][p] = load(Path(files[p]), WINDOWS[p])
            recs += r
        cands = [r for r in recs if r['kind'] == 'C']
        twins = {r['pair']: r for r in recs if r['kind'] == 'T' and r['R'] is not None}
        o = {}
        for pat in ('NC', 'CF'):
            sel = [c for c in cands if c['pat'] == pat]
            tr = [c for c in sel if c['R'] is not None]
            R = [c['R'] for c in tr]
            x = {'signals': len(sel), 'skips': {k: sum(1 for c in sel if c['R'] is None and c['reason'] == k) for k in sorted({c['reason'] for c in sel if c['R'] is None})},
                 'exits': {k: sum(1 for c in tr if c['reason'] == k) for k in sorted({c['reason'] for c in tr})}, 'all': stats(R),
                 'by_side': {str(d): stats([c['R'] for c in tr if c['d'] == d]) for d in (-1, 1)},
                 'by_year': {y: stats([c['R'] for c in tr if c['sig'][:4] == y]) for y in sorted({c['sig'][:4] for c in tr})},
                 'cost_2x': stats([c['R'] - cost / abs(c['entry'] - c['stop']) for c in tr])}
            if len(tr) >= 2:
                x['all']['ci95'] = boot(R, [c['sig'][:8] for c in tr], rng)
            if pat == 'NC':
                pairs = [(c['R'] - twins[c['pair']]['R'], c['sig'][:8]) for c in tr if c['pair'] in twins]
                x['twins'] = {'pairs': len(pairs), 'mean_diff': float(np.mean([v for v, _ in pairs])) if pairs else None,
                              'twin_mean_r': float(np.mean([twins[c['pair']]['R'] for c in tr if c['pair'] in twins])) if pairs else None}
                if len(pairs) >= 2:
                    x['twins']['ci95'] = boot([v for v, _ in pairs], [s for _, s in pairs], rng)
                rows = [{'session': c['sig'][:8], 'entry_ms': c['sig'], 'dir': c['d'], 'entry_px': c['entry'], 'stop_px': c['stop'], 'exit_px': c['exit']} for c in tr]
                yrs = 4.0 if mk == 'H2-NQ' else 6.0
                x['sizing'] = {b: rs.summarize(rs.resize(rows, pol['products'][prod], b), b, yrs, prod) for b in (1000, 500, 250)} if rows else {}
            o[pat] = x
        nc, cf = o['NC'], o['CF']
        ok = (nc['all']['n'] >= MIN_N and (nc['all'].get('mean_r') or 0) > 0 and (nc['twins'].get('mean_diff') or 0) > 0
              and cf['all'].get('mean_r') is not None and nc['all']['mean_r'] > cf['all']['mean_r'])
        o['promoted'] = bool(ok)
        res['markets'][mk] = o
    res['promoted'] = [m for m, o in res['markets'].items() if o['promoted']]
    res['decision'] = 'PROMOTE_TO_VALIDATION' if res['promoted'] else 'H2_STOPS_NO_MARKET_ELIGIBLE'
    return res


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--plan', action='store_true')
    g.add_argument('--register', action='store_true')
    g.add_argument('--discover', nargs=3)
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
                hypothesis='H2-NONCONFIRMATION-v1 discovery: fading a primary-market new session extreme unconfirmed by its partner (NQ/ES, XAU/XAG) earns positive net R, beats random-time twins and beats confirmed extremes',
                strategy_id=SID, spec_sha256=sha,
                parameters={'kind': 'discovery_trial_family', 'trials': 2, 'spec': str((OUT/'spec.json').relative_to(ROOT)), 'owner_approval': 'owner approved the H2 spec 2026-11-17'},
                instrument='NQ, XAUUSD', timeframe='5m TradingView, simulated execution',
                partition='NQ 2019-11..2022-10 and 2025; XAUUSD 2018-07..2024-06 (consumed)',
                status='REGISTERED_BEFORE_RUN', timestamp=datetime.now(timezone.utc).isoformat(), source='scripts/research/h2_nonconfirmation_v1.py')
        print(f'Registered {SID} (spec {sha[:12]}).')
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
                      'markets': {m: {p: {'all': o[p]['all'], **({'twins': o[p]['twins']} if p == 'NC' else {})} for p in ('NC', 'CF')} for m, o in res['markets'].items()}}, indent=1, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
