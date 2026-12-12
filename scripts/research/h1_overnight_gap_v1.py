#!/usr/bin/env python3
"""H1-OVERNIGHT-GAP-v1 DISCOVERY on consumed NQ data (owner-approved spec, 2026-11-17). Not validation, not proof.

    .venv/bin/python scripts/research/h1_overnight_gap_v1.py --plan
    .venv/bin/python scripts/research/h1_overnight_gap_v1.py --register          # after the execution check passes
    .venv/bin/python scripts/research/h1_overnight_gap_v1.py --discover A.csv B.csv   # once

Spec: docs/research/H1_OVERNIGHT_GAP_DATA_CHECKS_AND_DRAFT_SPEC.md (section 2). Pine: arca_h1_overnight_gap_v1.pine,
mirrored by src/research/h1_gap_exec.py.

## Data (consumed)
- A: CME_MINI:NQ1! 5m electronic chart, 2019-11-01..2022-10-31. B: the same, 2025-01-02..2025-12-31.

## Variants (6 trials, all counted)
| ID | Direction | |g| ≥ | Condition |
|---|---|---|---|
| V1 | FADE | 0.25 | none |
| V2 | FADE | 0.5 | none |
| V3 | FOLLOW | 0.25 | none |
| V4 | FOLLOW | 0.5 | none |
| V5 | FADE | 0.25 | gap against the prior session's direction (pd ≠ 0 and sign(g) ≠ pd) |
| V6 | FADE | 0.25 | OR15 volume below its 20-session median (median available) |

## Promotion to validation (frozen)
- A variant is eligible when, on discovery trades: n ≥ 50, mean net R > 0, and mean (R − twin R) > 0 over its pairs.
- V5 and V6 must also have mean R above V1's mean R on the same discovery data.
- At most 2 variants promote: those with the largest mean (R − twin R). None eligible: H1 stops.
- Session-cluster bootstrap 95% intervals (2,000, seed 20261121) are reported; no p-value gate here (discovery).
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

OUT = ROOT/'reports/research/h1_overnight_gap_v1'
PINES = {k: ROOT/f'tradingview/pine/arca_h1_overnight_gap_v1_{k}.pine' for k in ('nq_disc_a', 'nq_disc_b')}
WINDOWS = {'A': ('20191101', '20221031'), 'B': ('20250102', '20251231')}
COST, BOOT, SEED, MIN_N, MAX_PROMOTE = .225, 2000, 20261121, 50, 2
VARIANTS = {
    'V1': ('FADE', .25, None), 'V2': ('FADE', .5, None), 'V3': ('FOLLOW', .25, None), 'V4': ('FOLLOW', .5, None),
    'V5': ('FADE', .25, 'against_prior'), 'V6': ('FADE', .25, 'low_or_volume'),
}
SID = 'H1_OVERNIGHT_GAP_V1_DISCOVERY'


def spec():
    return {'id': 'H1-OVERNIGHT-GAP-v1-DISCOVERY', 'symbol': 'CME_MINI:NQ1! (electronic chart)',
            'pine_sha256': {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in PINES.items()},
            'mirror_sha256': hashlib.sha256((ROOT/'src/research/h1_gap_exec.py').read_bytes()).hexdigest(),
            'windows': WINDOWS, 'variants': VARIANTS, 'cost_points': COST, 'bootstrap': BOOT, 'seed': SEED, 'min_n': MIN_N,
            'max_promote': MAX_PROMOTE, 'promotion': 'module docstring', 'validation_window': 'NQ 2011-12-12..2019-10-31 (separate run, after promotion)',
            'disclosure': 'An engineering MCP compile run on MNQ 2025-03-17..04-24 displayed about 15 candidate outcomes before registration; '
                          'the rules were already owner-approved and nothing was changed.',
            'doc': 'docs/research/H1_OVERNIGHT_GAP_DATA_CHECKS_AND_DRAFT_SPEC.md'}


def feat(f):
    from h1_gap_parity import feat as fp
    return fp(f)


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
    from h1_gap_parity import parse
    recs, seqs, unterminated = parse(path)
    s = sorted(seqs)
    integ = {'records': len(s), 'missing': len(set(range(s[0], s[-1] + 1)) - set(s)) if s else None, 'dups': len(s) - len(set(s)), 'unterminated': unterminated}
    if not s or integ['missing'] or integ['dups'] or integ['unterminated']:
        raise SystemExit(f'Integrity failed {integ}; nothing analysed')
    ins = lambda d8: window[0] <= d8 <= window[1]
    return [r for r in recs if ins((r.get('d8') or r.get('sig') or '')[:8])], integ


def select(c, v):
    pat, gmin, cond = VARIANTS[v]
    f = feat(c['F'])
    g = f.get('g')
    if c['pat'] != pat or g is None or abs(g) < gmin:
        return False
    if cond == 'against_prior':
        return f.get('pd') not in (None, 0) and np.sign(g) != f['pd']
    if cond == 'low_or_volume':
        return f.get('om') is not None and f.get('ov') is not None and f['ov'] < f['om']
    return True


def discover(paths):
    rng = np.random.default_rng(SEED)
    recs, integ = [], {}
    for (k, w), p in zip(WINDOWS.items(), paths):
        r, integ[k] = load(Path(p), w)
        recs += r
    sess = [r for r in recs if r['kind'] == 'E']
    cands = [r for r in recs if r['kind'] == 'C']
    twins = {(r['pair']): r for r in recs if r['kind'] == 'T'}
    res = {'integrity': integ, 'sessions': {'n': len(sess), 'by_eligibility': dict(sorted(defaultdict(int, {e: sum(1 for s in sess if s['elig'] == e) for e in {s['elig'] for s in sess}}).items()))},
           'variants': {}}
    from src.research import risk_scenarios as rs
    prod = rs.load_policy()['products']['MNQ']
    for v in VARIANTS:
        sel = [c for c in cands if select(c, v)]
        tr = [c for c in sel if c['R'] is not None]
        skips = defaultdict(int)
        for c in sel:
            if c['R'] is None:
                skips[c['reason']] += 1
        R = [c['R'] for c in tr]
        o = {'signals': len(sel), 'skips': dict(skips), 'all': stats(R), 'exits': dict(defaultdict(int, {x: sum(1 for c in tr if c['reason'] == x) for x in {c['reason'] for c in tr}}))}
        if len(tr) >= 2:
            o['all']['ci95'] = boot(R, [c['sig'][:8] for c in tr], rng)
        pairs = [(c['R'] - twins[c['pair']]['R'], c['sig'][:8]) for c in tr if c['pair'] in twins and twins[c['pair']]['R'] is not None]
        o['twins'] = {'pairs': len(pairs), 'mean_diff': float(np.mean([x for x, _ in pairs])) if pairs else None,
                      'twin_mean_r': float(np.mean([twins[c['pair']]['R'] for c in tr if c['pair'] in twins])) if pairs else None}
        if len(pairs) >= 2:
            o['twins']['ci95'] = boot([x for x, _ in pairs], [s for _, s in pairs], rng)
        o['by_period'] = {k: stats([c['R'] for c in tr if w[0] <= c['sig'][:8] <= w[1]]) for k, w in WINDOWS.items()}
        o['by_year'] = {y: stats([c['R'] for c in tr if c['sig'][:4] == y]) for y in sorted({c['sig'][:4] for c in tr})}
        o['cost_2x'] = stats([c['R'] - COST / abs(c['entry'] - c['stop']) for c in tr])
        rows = [{'session': c['sig'][:8], 'entry_ms': c['sig'], 'dir': c['d'], 'entry_px': c['entry'], 'stop_px': c['stop'], 'exit_px': c['exit']} for c in tr]
        o['sizing_mnq_equivalent'] = {b: rs.summarize(rs.resize(rows, prod, b), b, 4.0, 'MNQ') for b in (1000, 500, 250)} if rows else {}
        res['variants'][v] = o
    v1 = res['variants']['V1']['all'].get('mean_r')
    elig = []
    for v, o in res['variants'].items():
        ok = o['all']['n'] >= MIN_N and (o['all'].get('mean_r') or 0) > 0 and (o['twins'].get('mean_diff') or 0) > 0
        if VARIANTS[v][2] is not None:
            ok = ok and v1 is not None and o['all']['mean_r'] > v1
        o['eligible_for_promotion'] = bool(ok)
        if ok:
            elig.append((o['twins']['mean_diff'], v))
    res['promoted'] = [v for _, v in sorted(elig, reverse=True)[:MAX_PROMOTE]]
    res['decision'] = 'PROMOTE_TO_VALIDATION' if res['promoted'] else 'H1_STOPS_NO_VARIANT_ELIGIBLE'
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
                hypothesis='H1-OVERNIGHT-GAP-v1 discovery: NQ cash-open gap fade/follow (6 counted variants) earns positive net R and beats random-time twins on consumed NQ 2019-11..2022-10 and 2025',
                strategy_id=SID, spec_sha256=sha,
                parameters={'kind': 'discovery_trial_family', 'trials': len(VARIANTS), 'spec': str((OUT/'spec.json').relative_to(ROOT)), 'owner_approval': 'owner approved the H1 spec 2026-11-17'},
                instrument='NQ', timeframe='5m TradingView electronic chart, simulated execution', partition='NQ 2019-11-01..2022-10-31 and 2025-01-02..2025-12-31 (consumed)',
                status='REGISTERED_BEFORE_RUN', timestamp=datetime.now(timezone.utc).isoformat(), source='scripts/research/h1_overnight_gap_v1.py')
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
                      'variants': {v: {'all': o['all'], 'twins': o['twins'], 'eligible': o['eligible_for_promotion']} for v, o in res['variants'].items()}}, indent=1, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
