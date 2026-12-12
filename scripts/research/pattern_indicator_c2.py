#!/usr/bin/env python3
"""C2, pattern & indicator CONFIRMATION on never-used history. Owner-approved 2026-11-17.

Two markets, each with its own spec and registration (`--market nq|xauusd`):
- **NQ1! 5m RTH, 2019-11-01..2022-10-30.** Frozen from C1 v2 MNQ. Cost 0.45 points.
- **OANDA:XAUUSD 5m, 2015-07-01..2018-06-29**, never used by ARCA. Frozen from C1 v2 XAUUSD.
  - Cost 0.35 USD/oz. Armed from 2015-08-03, after warm-up. Recent split 2017-07-01.
  - RVOL conditions are not used, as in C1.
The rules below were written for NQ and apply to both markets with these parameters.

    .venv/bin/python scripts/research/pattern_indicator_c2.py --plan                 # frozen spec
    .venv/bin/python scripts/research/pattern_indicator_c2.py --register             # BEFORE the TradingView run
    .venv/bin/python scripts/research/pattern_indicator_c2.py --analyse EXPORT.csv   # after the owner's run (once)

## Setup

- **Data:** census v3 on CME_MINI:NQ1! 5m RTH (`tradingview/pine/arca_pattern_census_v3_nq_c2_run.pine`).
  - Armed 2019-12-02..2022-10-28, after a 20-session warm-up.
  - ARCA has never read these dates. They precede the reserved index windows.
- **What may be tested:** only the patterns eligible in C1 v2 MNQ, and only the conditions frozen there
  (`reports/research/pattern_indicator_c1v2/mnq/frozen.json`). Nothing else.
- **Exact R:** measured from the entry, which is the confirmation close c exported by v3.
  - risk = |c − I|.
  - TARGET first: |T − c| / risk. INVALIDATION first: −1. NONE: d × (x − c) / risk, where x is the close at the horizon or session end.
  - Minus cost / risk, with cost 0.45 NQ points ($4 round trip + 1 tick).

## Tests

- **T1, pattern vs matched random twins**, per pattern:
  - Statistic: the mean paired difference (pattern R − twin R) over pairs where the twin was scored.
  - One-sided p = the share of 2,000 session-cluster bootstrap replicates ≤ 0, seed 20261118.
- **T2, frozen condition vs the rest of the same pattern:** the difference in target-first rate. Same bootstrap and p.
- **Holm** across all T1 and T2 tests together.
- **Labels:**

  | Label | Rule |
  |---|---|
  | CONFIRMED_OUT_OF_SAMPLE | effect > 0, Holm p < 0.05, ≥ 30 on each side |
  | ASSOCIATION_ONLY | raw p < 0.05, Holm p ≥ 0.05 |
  | INCONCLUSIVE | < 30 on a side |
  | NOT_CONFIRMED | everything else |

## Reported (no test)

- Per pattern: exact net R, target-first rate, h12, long/short.
- Consistency: the last year of B (2021-11..2022-10) vs the two years before it (the owner's 1-year vs 3-year comparison
  inside the untouched period).

No profitability or trading claim follows from C2. An executable strategy needs its own registered test.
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
import numpy as np  # noqa: E402

import pattern_indicator_c1_v2 as c1  # noqa: E402

BOOT, SEED, ALPHA, MIN_SIDE = 2000, 20261118, .05, 30
MARKETS = {
    'nq': {'campaign': 'ARCA-PATTERN-INDICATOR-C2-NQ-20261117', 'c1': 'mnq', 'symbol': 'CME_MINI:NQ1!', 'instrument': 'NQ',
           'window': ('201912020000', '202210290000'), 'recent': '202111010000', 'cost': 0.45,
           'pine': 'tradingview/pine/arca_pattern_census_v3_nq_c2_run.pine', 'partition': 'NQ 2019-11-01..2022-10-30 (never used by ARCA)'},
    'xauusd': {'campaign': 'ARCA-PATTERN-INDICATOR-C2-XAUUSD-20261117', 'c1': 'xauusd', 'symbol': 'OANDA:XAUUSD', 'instrument': 'XAUUSD',
               'window': ('201508030000', '201806290000'), 'recent': '201707010000', 'cost': 0.35,
               'pine': 'tradingview/pine/arca_pattern_census_v3_xauusd_c2_run.pine', 'partition': 'XAUUSD 2015-07-01..2018-06-29 (never used by ARCA)'},
}
M = None
CAMPAIGN = OUT = FROZEN = C1_RESULTS = WINDOW = RECENT = COST = PINE = None


def configure(market):
    global M, CAMPAIGN, OUT, FROZEN, C1_RESULTS, WINDOW, RECENT, COST, PINE
    M = MARKETS[market]
    CAMPAIGN, WINDOW, RECENT, COST, PINE = M['campaign'], M['window'], M['recent'], M['cost'], ROOT/M['pine']
    OUT = ROOT/'reports/research/pattern_indicator_c2'/market
    FROZEN = ROOT/f"reports/research/pattern_indicator_c1v2/{M['c1']}/frozen.json"
    C1_RESULTS = ROOT/f"reports/research/pattern_indicator_c1v2/{M['c1']}/results.json"


def spec():
    frozen = json.loads(FROZEN.read_text())
    eligible = json.loads(C1_RESULTS.read_text())['eligible_patterns']
    return {'campaign': CAMPAIGN, 'symbol': M['symbol'], 'pine_sha256': hashlib.sha256(PINE.read_bytes()).hexdigest(),
            'frozen_source_sha256': hashlib.sha256(FROZEN.read_bytes()).hexdigest(), 'patterns': eligible, 'frozen': frozen['frozen'],
            'window_armed': WINDOW, 'recent_split': RECENT, 'cost_points': COST, 'bootstrap': BOOT, 'seed': SEED, 'alpha': ALPHA,
            'min_side': MIN_SIDE, 'rules': 'module docstring of scripts/research/pattern_indicator_c2.py', 'kind': 'confirmation'}


def exact(r):
    """Exact R, or None when undefined. A record confirmed on a session's last bar (O.n == 0) has no bar to trade, and
    TradingView prints its exit close as NaN. Such records are untradeable and excluded (defect fix, 2026-11-17: NaN had
    propagated into every mean)."""
    import math
    from src.research.pattern_census_reference import exact_r
    o = r['O']
    c, x = o.get('c'), o.get('x')
    bad = lambda v: v is None or (isinstance(v, float) and math.isnan(v))
    if o.get('n', 0) == 0 or bad(c) or (o['first'] == 'NONE' and bad(x)):
        return None
    v = exact_r(r['direction'], c, r['invalidation'], r['target'], o['first'], x, COST)
    return None if v is None or math.isnan(v) else v


def boot_mean(vals, sess, rng):
    by = defaultdict(list)
    for v, s in zip(vals, sess):
        by[s].append(v)
    keys = list(by)
    sums = np.array([sum(by[k]) for k in keys])
    cnts = np.array([len(by[k]) for k in keys])
    idx = rng.integers(0, len(keys), size=(BOOT, len(keys)))
    return sums[idx].sum(1) / np.maximum(cnts[idx].sum(1), 1)


def holm(ps):
    items = sorted(ps.items(), key=lambda kv: kv[1])
    out, run = {}, 0.0
    for i, (k, p) in enumerate(items):
        run = max(run, min(1.0, p * (len(items) - i)))
        out[k] = run
    return out


def analyse(export: Path):
    import importlib.util
    s = importlib.util.spec_from_file_location('pcp', ROOT/'scripts/tradingview/pattern_census_parity.py')
    pcp = importlib.util.module_from_spec(s)
    s.loader.exec_module(pcp)
    seqs = sorted(pcp.all_seqs(export))
    integrity = {'n': len(seqs), 'missing': len(set(range(seqs[0], seqs[-1] + 1)) - set(seqs)) if seqs else None, 'dups': len(seqs) - len(set(seqs))}
    recs = pcp.parse(export)
    integrity['unterminated'] = sum(not r['terminated'] for r in recs)
    if integrity['missing'] or integrity['dups'] or integrity['unterminated']:
        raise SystemExit(f'Integrity failed {integrity}; nothing analysed')
    sp = spec()
    inside = lambda r: WINDOW[0] <= r['armed'] and r['resolved'] < WINDOW[1]
    conf = [r for r in recs if r['state'] == 'CONFIRMED' and inside(r) and r.get('O') and r['O'].get('c') is not None]
    orig = {}
    twins = defaultdict(list)
    for r in conf:
        if r['pattern'].startswith('RAND_'):
            pat, t0 = r['pattern'][5:].split('@')
            twins[(pat, t0)].append(r)
        else:
            orig.setdefault(r['pattern'], []).append(r)
    rng = np.random.default_rng(SEED)
    out, ps = {'integrity': integrity, 'patterns': {}}, {}
    for p in sp['patterns']:
        rs = [r for r in orig.get(p, []) if exact(r) is not None]
        if not rs:
            out['patterns'][p] = {'n': 0, 'status': 'NO_EVENTS'}
            continue
        R = np.array([exact(r) for r in rs])
        sess = [r['resolved'][:8] for r in rs]
        bR = boot_mean(list(R), sess, rng)
        base = {'n': len(rs), 'exact_net_r': float(R.mean()), 'net_r_90ci': [float(np.quantile(bR, .05)), float(np.quantile(bR, .95))],
                'target_first': float(np.mean([r['O']['first'] == 'TARGET' for r in rs])),
                'h12': c1._m([r['O']['h12'] for r in rs]), 'long': sum(r['direction'] == 1 for r in rs), 'short': sum(r['direction'] == -1 for r in rs),
                'recent_year_r': c1._m([exact(r) for r in rs if r['armed'] >= RECENT]),
                'earlier_two_years_r': c1._m([exact(r) for r in rs if r['armed'] < RECENT]),
                'recent_n': sum(r['armed'] >= RECENT for r in rs)}
        pairs = []
        for r in rs:
            tw = twins.get((p, r['resolved']), [])
            tw = [t for t in tw if exact(t) is not None]
            if tw:
                pairs.append((exact(r) - exact(tw[0]), r['resolved'][:8]))
        t1 = {'pairs': len(pairs)}
        if len(pairs) >= MIN_SIDE:
            d = [x for x, _ in pairs]
            bd = boot_mean(d, [s_ for _, s_ in pairs], rng)
            t1.update(mean_diff=float(np.mean(d)), p=float(np.mean(bd <= 0)))
            ps[('T1', p)] = t1['p']
        else:
            t1['status'] = 'INCONCLUSIVE'
        t2 = {}
        for cname in sp['frozen'].get(p, []):
            flags = []
            for r in rs:
                cc = c1.conditions({'G': r['G'], 'd': r['direction']}, M['c1']).get(cname) if r.get('G') else None
                flags.append(cc)
            tv = [(r, f) for r, f in zip(rs, flags) if f is not None]
            yes = [r for r, f in tv if f]
            no = [r for r, f in tv if not f]
            row = {'n_true': len(yes), 'n_false': len(no)}
            if len(yes) >= MIN_SIDE and len(no) >= MIN_SIDE:
                tf = lambda xs: float(np.mean([x['O']['first'] == 'TARGET' for x in xs]))
                units = [{'session': r['resolved'][:8], 'net': float(r['O']['first'] == 'TARGET')} for r, _ in tv]
                bd = c1.diff_boot(units, [f for _, f in tv], rng)
                row.update(tf_true=tf(yes), tf_false=tf(no), diff=tf(yes) - tf(no), p=float(np.mean(bd <= 0)),
                           r_true=c1._m([exact(r) for r in yes]), r_false=c1._m([exact(r) for r in no]))
                ps[('T2', p, cname)] = row['p']
            else:
                row['status'] = 'INCONCLUSIVE'
            t2[cname] = row
        out['patterns'][p] = {'baseline': base, 'vs_random': t1, 'conditions': t2}
    hp = holm(ps)
    for k, v in hp.items():
        node = out['patterns'][k[1]]['vs_random'] if k[0] == 'T1' else out['patterns'][k[1]]['conditions'][k[2]]
        eff = node.get('mean_diff') if k[0] == 'T1' else node.get('diff')
        node['holm_p'] = v
        node['label'] = ('CONFIRMED_OUT_OF_SAMPLE' if eff > 0 and v < ALPHA else 'ASSOCIATION_ONLY' if node['p'] < ALPHA else 'NOT_CONFIRMED')
    out['tests'] = len(ps)
    return out


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--plan', action='store_true')
    g.add_argument('--register', action='store_true')
    g.add_argument('--analyse')
    ap.add_argument('--market', choices=list(MARKETS), default='nq')
    a = ap.parse_args()
    configure(a.market)
    sid = f"PATTERN_INDICATOR_C2_{M['instrument']}"
    from src.research import experiment_registry as registry
    sb = json.dumps(spec(), sort_keys=True, indent=1).encode()
    sha = hashlib.sha256(sb).hexdigest()
    if a.plan:
        print(sha)
        print(sb.decode()[:1500])
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    if a.register:
        (OUT/'spec.json').write_bytes(sb)
        if any(r.get('spec_sha256') == sha for r in registry.read_registry()):
            print('Already registered.')
            return 0
        registry.register_experiment(hypothesis=f"{CAMPAIGN}: frozen C1v2 conditions and patterns vs matched random twins on {M['partition']}",
                                     strategy_id=sid, spec_sha256=sha,
                                     parameters={'kind': 'confirmation_pattern_indicator', 'campaign': CAMPAIGN, 'spec': str((OUT/'spec.json').relative_to(ROOT)),
                                                 'owner_approval': 'owner 2026-11-17: "approve all three, go"'},
                                     instrument=M['instrument'], timeframe='5m TradingView census v3', partition=M['partition'],
                                     status='REGISTERED_BEFORE_RUN', timestamp=datetime.now(timezone.utc).isoformat(), source='scripts/research/pattern_indicator_c2.py')
        print(f'Registered {sid} (spec {sha[:12]}) before the TradingView run.')
        return 0
    if (OUT/'results.json').exists():
        raise SystemExit('C2 already analysed; never repeated.')
    if hashlib.sha256((OUT/'spec.json').read_bytes()).hexdigest() != sha:
        raise SystemExit('Spec changed since registration')
    export = Path(a.analyse)
    res = analyse(export)
    res.update(spec_sha256=sha, export_sha256=hashlib.sha256(export.read_bytes()).hexdigest(), completed_at=datetime.now(timezone.utc).isoformat())
    (OUT/'results.json').write_text(json.dumps(res, indent=1, default=str))
    h = hashlib.sha256((OUT/'results.json').read_bytes()).hexdigest()
    labels = {f'{p}': {'vs_random': v.get('vs_random', {}).get('label'), **{c: x.get('label') for c, x in v.get('conditions', {}).items()}}
              for p, v in res['patterns'].items()}
    registry.record_spec_experiment_outcome(strategy_id=sid, spec_sha256=sha,
                                            outcome={'results_sha256': h, 'labels': labels, 'tests': res['tests']}, status='CONFIRMATION_COMPLETE',
                                            source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps(labels, indent=1))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
