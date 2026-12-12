#!/usr/bin/env python3
"""C1 v2, pattern & indicator DISCOVERY on TradingView census period A, scored on hit rates.

v1 (`pattern_indicator_c1.py`) measured R from the breakout level, not the entry, so its net-R and frozen lists are
invalid (registry experiment_defect_notice NET_R_PROXY_INVALID, 2026-11-17).
- **Primary metric:** target-first rate (TARGET hit before INVALIDATION within 12 bars). This is measured from the
  confirmation bar and is valid.
- **Secondary:** direction hit at 12 bars (h12).
- **Exact net R, reported only for level events** (breakout-retest, sweep). Their entry close is recoverable as
  c = (T + 2I) / 3, so R = (TARGET: 2, INVALIDATION: −1, NONE: 0) − cost / |c − I|. Pivot-pattern R waits for census v3.
- Everything else is as in v1: data, period A, eligibility, conditions, bootstrap and freeze size. The freeze uses the
  target-first-rate difference.
- This is a second discovery pass on the same records, disclosed. C2 is the only confirmatory test.

Original v1 text follows.
C1, pattern & indicator DISCOVERY on TradingView census period A. Owner-approved 2026-11-17 ("approve all three, go").

    .venv/bin/python scripts/research/pattern_indicator_c1.py --plan            # frozen spec; reads no outcome
    .venv/bin/python scripts/research/pattern_indicator_c1.py --market mnq      # registers, then analyses (never repeats)
    .venv/bin/python scripts/research/pattern_indicator_c1.py --market xauusd

Everything below is fixed before any census outcome (O fields) is read.
- **Data:** the verified TradingView census exports (sha-pinned).
  - MNQ: `CME_MINI:MNQ1!` 5m RTH.
  - XAUUSD: `OANDA:XAUUSD` 5m.
- **Period A:**
  - MNQ: armed 2025-04-14..2025-12-29.
  - XAUUSD: armed 2025-02-03..2025-12-29.
  - Both are previously consumed development dates, so this is discovery evidence only.
- **Unit:** each CONFIRMED record (pattern p, direction d).
  - Breakout level B, invalidation I, target T.
  - Indicator snapshot G, taken at the confirmation bar.
  - Outcome O over the next 12 bars, within the session.
- **Structural R proxy.** The census does not export the confirmation close, so R is measured from the breakout level.
  - risk = |B − I|, reward = |T − B|.
  - Outcome scores: TARGET first = +reward/risk; INVALIDATION first = −1; NONE = 0.
  - Cost per trade in R = cost_points / risk. Cost points: MNQ 0.86 ($1.22 fee + 1 tick); XAUUSD 0.35 USD/oz (spread + slippage proxy).
  - Records with risk < 4 ticks are excluded as degenerate: MNQ 1.00 pt, XAUUSD 0.40.
  - Secondary outcomes: direction hit at 12 bars (h12), and target-first rate.
- **Eligible patterns:** at least 100 confirmed records in period A. This count does not use outcomes.
- **Conditions** (all from G, fixed cut-offs; "aligned" means agrees with d):

  | Condition | Definition |
  |---|---|
  | C_RSI_SLOPE | rs × d > 0 |
  | C_RSI_LOW / C_RSI_MID / C_RSI_HIGH | RSI < 30 / 30–70 / > 70 |
  | C_VWAP_SIDE | vw × d > 0 |
  | C_VWAP_SLOPE | vs × d > 0 |
  | C_EMA_ALIGN | ea = d |
  | C_ATR_LOW / C_ATR_MID / C_ATR_HIGH | ATR percentile < 33.3 / 33.3–66.7 / > 66.7 |
  | C_TOD_1/2/3 | MNQ: 09:30–10:30 / 10:30–14:00 / 14:00–16:15. XAUUSD: 18:00–02:00 / 02:00–08:00 / 08:00–17:00 ET (bar start) |
  | C_RVOL_LOW / C_RVOL_MID / C_RVOL_HIGH | MNQ only: rv < 0.75 / 0.75–1.5 / ≥ 1.5. XAUUSD tick volume is not comparable, so excluded |

- **Test, per pattern × condition:** difference in mean net R proxy, condition-true minus complement.
  - One-sided p (benefit) = the share of 2,000 session-cluster bootstrap replicates with a difference ≤ 0, seed 20261117.
  - Both sides need at least 30 records, otherwise INCONCLUSIVE.
- **Freeze rule:**
  - Per pattern, keep at most 3 conditions with discovery p < 0.10 and difference > 0, ranked by difference.
  - They are written to `frozen.json`. These are the ONLY conditions C2 may test. Nothing is claimed from discovery.
- **Descriptive only:** an L2-logistic model (C=1.0) of target-first on all conditions per pattern, with permutation importance.
- **Pattern-alone baseline:** confirmed count, target-first rate, h12 rate, mean net R proxy with a 90% session-cluster interval, and the unresolved share.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import numpy as np  # noqa: E402

CAMPAIGN = 'ARCA-PATTERN-INDICATOR-C1V2-20261117'
MARKETS = {
    'mnq': {'export': ROOT/'reports/futures/native_workflow/e725775fec2d4190a42fa6e5a141ddcc/native-trades.csv',
            'sha256': '845901ebaeb4856f0002cd3d135ba7fa88331201a2811bb31e63844f20283125', 'window': ('202504140000', '202512300000'),
            'cost_points': 0.86, 'min_risk': 1.0, 'tod': ((570, 630), (630, 840), (840, 975)), 'rvol': True, 'symbol': 'CME_MINI:MNQ1!'},
    'xauusd': {'export': ROOT/'reports/futures/native_workflow/6e66873288344112ac5da72ea92c107a/native-trades.csv',
               'sha256': 'a751d1470e52136cfdc246aa87baf737efb513e8335dc87c0ea75da3f4d7c7ea', 'window': ('202502030000', '202512300000'),
               'cost_points': 0.35, 'min_risk': 0.40, 'tod': ((1080, 120), (120, 480), (480, 1020)), 'rvol': False, 'symbol': 'OANDA:XAUUSD'},
}
MIN_EVENTS, MIN_SIDE, BOOT, SEED, P_FREEZE, TOP = 100, 30, 2000, 20261117, .10, 3
OUT = ROOT/'reports/research/pattern_indicator_c1v2'


def spec(market):
    m = MARKETS[market]
    return {'campaign': CAMPAIGN, 'market': market, 'symbol': m['symbol'], 'export_sha256': m['sha256'], 'window_armed': m['window'],
            'cost_points': m['cost_points'], 'min_risk': m['min_risk'], 'tod_buckets_et_minutes': m['tod'], 'rvol_used': m['rvol'],
            'min_events': MIN_EVENTS, 'min_side': MIN_SIDE, 'bootstrap': BOOT, 'seed': SEED, 'freeze_p': P_FREEZE, 'freeze_top': TOP,
            'rules': 'module docstring of scripts/research/pattern_indicator_c1_v2.py', 'kind': 'discovery_only', 'metric': 'target_first_rate', 'supersedes': 'PATTERN_INDICATOR_C1 net-R (defect notice)'}


def load(market):
    m = MARKETS[market]
    raw = m['export'].read_bytes()
    if hashlib.sha256(raw).hexdigest() != m['sha256']:
        raise SystemExit('Census export hash mismatch')
    import importlib.util
    s = importlib.util.spec_from_file_location('pcp', ROOT/'scripts/tradingview/pattern_census_parity.py')
    pcp = importlib.util.module_from_spec(s)
    s.loader.exec_module(pcp)
    recs = [r for r in pcp.parse(m['export']) if r['state'] == 'CONFIRMED' and m['window'][0] <= r['armed'] and r['resolved'] < m['window'][1]]
    return recs


def unit(r, market):
    m = MARKETS[market]
    d, B, I, T = r['direction'], r['breakout'], r['invalidation'], r['target']
    if None in (B, I, T) or r.get('G') is None or r.get('O') is None:
        return None
    risk, reward = abs(B - I), abs(T - B)
    if risk < m['min_risk']:
        return None
    o = r['O']['first']
    exact = None
    if r['pattern'].startswith(('BREAKOUT_RETEST', 'SWEEP_REVERSAL')):
        c = (T + 2 * I) / 3
        rk = abs(c - I)
        if rk > 0:
            exact = (2.0 if o == 'TARGET' else -1.0 if o == 'INVALIDATION' else 0.0) - m['cost_points'] / rk
    return {'pattern': r['pattern'], 'session': r['resolved'][:8], 'd': d, 'net': float(o == 'TARGET'), 'exact_r': exact, 'tf': int(o == 'TARGET'),
            'unresolved': int(o == 'NONE'), 'h12': r['O']['h12'], 'G': r['G']}


def conditions(u, market):
    m, g, d = MARKETS[market], u['G'], u['d']
    c = {}
    val = lambda k: g.get(k)
    c['C_RSI_SLOPE'] = None if val('rs') is None else val('rs') * d > 0
    r = val('r')
    for name, lo, hi in (('C_RSI_LOW', -1, 30), ('C_RSI_MID', 30, 70), ('C_RSI_HIGH', 70, 101)):
        c[name] = None if r is None else lo <= r < hi if name != 'C_RSI_HIGH' else r > 70
    c['C_VWAP_SIDE'] = None if val('vw') is None else val('vw') * d > 0
    c['C_VWAP_SLOPE'] = None if val('vs') is None else val('vs') * d > 0
    c['C_EMA_ALIGN'] = None if val('ea') is None else int(val('ea')) == d
    ap = val('ap')
    for name, lo, hi in (('C_ATR_LOW', -1, 33.3), ('C_ATR_MID', 33.3, 66.7), ('C_ATR_HIGH', 66.7, 101)):
        c[name] = None if ap is None else lo <= ap < hi
    mm = val('m')
    for i, (a, b) in enumerate(m['tod'], 1):
        c[f'C_TOD_{i}'] = None if mm is None else (a <= mm < b) if a < b else (mm >= a or mm < b)
    if m['rvol']:
        rv = val('rv')
        for name, lo, hi in (('C_RVOL_LOW', -1, .75), ('C_RVOL_MID', .75, 1.5), ('C_RVOL_HIGH', 1.5, 1e9)):
            c[name] = None if rv is None else lo <= rv < hi
    return c


def cluster_boot(values, sessions, rng, n=BOOT):
    by = defaultdict(list)
    for v, s in zip(values, sessions):
        by[s].append(v)
    keys = list(by)
    sums = np.array([sum(by[k]) for k in keys])
    cnts = np.array([len(by[k]) for k in keys])
    idx = rng.integers(0, len(keys), size=(n, len(keys)))
    return sums[idx].sum(1) / np.maximum(cnts[idx].sum(1), 1)


def diff_boot(us, flags, rng):
    """Session-cluster bootstrap of mean(net | flag) - mean(net | not flag)."""
    sessions = sorted({u['session'] for u in us})
    pos = {s: i for i, s in enumerate(sessions)}
    S = len(sessions)
    sum_t, n_t, sum_f, n_f = np.zeros(S), np.zeros(S), np.zeros(S), np.zeros(S)
    for u, f in zip(us, flags):
        i = pos[u['session']]
        if f:
            sum_t[i] += u['net']
            n_t[i] += 1
        else:
            sum_f[i] += u['net']
            n_f[i] += 1
    idx = rng.integers(0, S, size=(BOOT, S))
    mt = sum_t[idx].sum(1) / np.maximum(n_t[idx].sum(1), 1)
    mf = sum_f[idx].sum(1) / np.maximum(n_f[idx].sum(1), 1)
    return mt - mf


def analyse(market):
    rng = np.random.default_rng(SEED)
    recs = load(market)
    units = [u for u in (unit(r, market) for r in recs) if u]
    by = defaultdict(list)
    for u in units:
        by[u['pattern']].append(u)
    eligible = {p: us for p, us in by.items() if len(us) >= MIN_EVENTS}
    out = {'market': market, 'records_confirmed': len(recs), 'units': len(units), 'eligible_patterns': sorted(eligible), 'patterns': {}}
    frozen = {}
    for p, us in sorted(eligible.items()):
        net = np.array([u['net'] for u in us])
        boot = cluster_boot(list(net), [u['session'] for u in us], rng)
        h = [u['h12'] for u in us if u['h12'] is not None]
        base = {'n': len(us), 'sessions': len({u['session'] for u in us}), 'target_first': float(np.mean([u['tf'] for u in us])),
                'unresolved': float(np.mean([u['unresolved'] for u in us])), 'h12_hit': float(np.mean(h)) if h else None,
                'target_first_90ci': [float(np.quantile(boot, .05)), float(np.quantile(boot, .95))],
                'exact_net_r_level_events': (float(np.mean([u['exact_r'] for u in us if u['exact_r'] is not None])) if any(u['exact_r'] is not None for u in us) else None),
                'long': int(sum(u['d'] == 1 for u in us)), 'short': int(sum(u['d'] == -1 for u in us))}
        conds = [conditions(u, market) for u in us]
        rows = {}
        for name in conds[0]:
            pairs = [(u, c[name]) for u, c in zip(us, conds) if c[name] is not None]
            t = [u for u, f in pairs if f]
            fa = [u for u, f in pairs if not f]
            if len(t) < MIN_SIDE or len(fa) < MIN_SIDE:
                rows[name] = {'n_true': len(t), 'n_false': len(fa), 'status': 'INCONCLUSIVE'}
                continue
            d = diff_boot([u for u, _ in pairs], [f for _, f in pairs], rng)
            diff = float(np.mean([u['net'] for u in t]) - np.mean([u['net'] for u in fa]))
            rows[name] = {'n_true': len(t), 'n_false': len(fa), 'mean_true': float(np.mean([u['net'] for u in t])),
                          'mean_false': float(np.mean([u['net'] for u in fa])), 'diff': diff, 'p_benefit': float(np.mean(d <= 0)),
                          'h12_true': _m([u['h12'] for u in t]), 'h12_false': _m([u['h12'] for u in fa])}
        keep = sorted([(k, v) for k, v in rows.items() if v.get('diff', 0) > 0 and v.get('p_benefit', 1) < P_FREEZE], key=lambda kv: -kv[1]['diff'])[:TOP]
        frozen[p] = [k for k, _ in keep]
        out['patterns'][p] = {'baseline': base, 'conditions': rows, 'frozen': frozen[p], 'importance': importance(us, conds, rng)}
    out['frozen'] = frozen
    out['comparisons_tested'] = sum(1 for p in out['patterns'].values() for v in p['conditions'].values() if 'diff' in v)
    return out


def _m(xs):
    xs = [x for x in xs if x is not None]
    return float(np.mean(xs)) if xs else None


def importance(us, conds, rng):
    """Descriptive: L2-logistic of target-first on all conditions (missing = 0), permutation importance on AUC."""
    try:
        from sklearn.inspection import permutation_importance
        from sklearn.linear_model import LogisticRegression
    except ImportError:
        return None
    names = list(conds[0])
    X = np.array([[1.0 if c[n] else 0.0 for n in names] for c in conds])
    y = np.array([u['tf'] for u in us])
    if y.min() == y.max():
        return None
    mdl = LogisticRegression(C=1.0, max_iter=1000).fit(X, y)
    pi = permutation_importance(mdl, X, y, scoring='roc_auc', n_repeats=20, random_state=SEED)
    return {n: round(float(v), 4) for n, v in sorted(zip(names, pi.importances_mean), key=lambda kv: -kv[1])}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--plan', action='store_true')
    ap.add_argument('--market', choices=list(MARKETS))
    a = ap.parse_args()
    from src.research import experiment_registry as registry
    if a.plan:
        for k in MARKETS:
            b = json.dumps(spec(k), sort_keys=True).encode()
            print(k, hashlib.sha256(b).hexdigest())
        return 0
    out_dir = OUT/a.market
    if (out_dir/'results.json').exists():
        raise SystemExit('C1 v2 already completed for this market; never repeated.')
    out_dir.mkdir(parents=True, exist_ok=True)
    sb = json.dumps(spec(a.market), sort_keys=True, indent=1).encode()
    sha = hashlib.sha256(sb).hexdigest()
    (out_dir/'spec.json').write_bytes(sb)
    sid = f'PATTERN_INDICATOR_C1V2_{a.market.upper()}'
    if not any(r.get('spec_sha256') == sha for r in registry.read_registry()):
        registry.register_experiment(hypothesis=f'{CAMPAIGN}: which indicator conditions at confirmation change census-pattern outcomes ({a.market}); discovery only',
                                     strategy_id=sid, spec_sha256=sha,
                                     parameters={'kind': 'discovery_pattern_indicator', 'campaign': CAMPAIGN, 'spec': str((out_dir/'spec.json').relative_to(ROOT)),
                                                 'owner_approval': 'owner 2026-11-17: "approve all three, go"'},
                                     instrument=a.market.upper(), timeframe='5m TradingView census', partition='period A (consumed development, disclosed)',
                                     status='REGISTERED_BEFORE_ANALYSIS', timestamp=datetime.now(timezone.utc).isoformat(), source='scripts/research/pattern_indicator_c1.py')
        print(f'Registered {sid} (spec {sha[:12]}) before reading outcomes.', flush=True)
    res = analyse(a.market)
    res.update(spec_sha256=sha, completed_at=datetime.now(timezone.utc).isoformat())
    (out_dir/'results.json').write_text(json.dumps(res, indent=1))
    h = hashlib.sha256((out_dir/'results.json').read_bytes()).hexdigest()
    (out_dir/'frozen.json').write_text(json.dumps({'campaign': CAMPAIGN, 'market': a.market, 'spec_sha256': sha, 'results_sha256': h, 'frozen': res['frozen']}, indent=1))
    registry.record_spec_experiment_outcome(strategy_id=sid, spec_sha256=sha,
                                            outcome={'results_sha256': h, 'eligible_patterns': res['eligible_patterns'], 'frozen': res['frozen'],
                                                     'comparisons_tested': res['comparisons_tested']},
                                            status='DISCOVERY_COMPLETE', source=str(out_dir.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({'eligible': res['eligible_patterns'], 'frozen': res['frozen'], 'comparisons': res['comparisons_tested']}, indent=1))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
