#!/usr/bin/env python3
"""CONFLUENCE-v1 Phase A: does a stacked 5-indicator agreement score on chart-pattern events go with better net R than
single conditions did? Descriptive, on three consumed TradingView exports; hypothesis-only. Scope:
docs/research/confluence/SCOPE_v1.md; spec: docs/research/confluence/SPEC_PHASE_A_v1.json.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/confluence_phase_a.py --register   # once, before --run
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/confluence_phase_a.py --run        # once

Score S (0..5) at the pattern's confirmation bar (census G block; the wedge export's F block, which is recorded on the
confirmation bar), D = trade direction (+1/-1); a condition is aligned only when strictly true (0 is not aligned):
  1 (close - VWAP)/ATR x D > 0        field vw
  2 VWAP 30-min slope x D > 0         field vs
  3 EMA20 vs EMA200 sign == D         field ea
  4 EMA20 3-bar slope x D > 0         field es
  5 RSI(14) 3-bar slope x D > 0       field rs
A record with any of the five fields missing is excluded and counted. Buckets: low 0-1, mid 2-3, high 4-5; S = 5 also
reported. Activity flag RVOL >= 1.5 (NQ sets only) is reported separately and is not part of S.

Outcomes exactly as each source study scored them:
- C2 NQ / XAUUSD: exact R from the confirmation close (pattern_indicator_c2.exact; cost 0.45 NQ points / 0.35 USD per oz),
  records confirmed inside each study's armed window; twins = the census RAND_<pattern>@<confirmation> records (first
  scored twin), paired with their original. Stress = R - cost/risk again (2x cost).
- Wedge validation (NQ 2011-12..2019-10, candidates A and B): the export's R (conservative fills, cost 0.225 points);
  twins paired by Q. Stress = R - 0.225/|entry - stop|. Reported only; not part of the carry rule.

Statistics: session-cluster bootstrap, 2,000 replicates, seed 20261202 (one generator, markets in fixed order). For the
twin comparison, one-sided p = share of replicates of the mean paired difference <= 0.

Carry to Phase B only if, in BOTH C2 NQ and C2 XAUUSD (all confirmed patterns pooled):
  mean net R strictly rises low < mid < high; high-bucket net R >= +0.10; high-bucket mean (real - twin) > 0 with
  one-sided p < 0.05; high-bucket n >= 200. Otherwise CONFLUENCE v1 stops.
No threshold, pattern or market is chosen from these results.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts/research'))
import numpy as np  # noqa: E402

SPEC = ROOT / 'docs/research/confluence/SPEC_PHASE_A_v1.json'
OUT = ROOT / 'reports/research/confluence_v1/phase_a'
SID = 'CONFLUENCE-v1-PHASE-A'
BOOT, SEED = 2000, 20261202
FIELDS = ('vw', 'vs', 'ea', 'es', 'rs')
WEDGE_COST = 0.225
WEDGE_WINDOW = ('201112200000', '201911010000')


# ------------------------------------------------------------------ pure rules (tested)
def score(g: dict | None, d: int):
    """Number of the five conditions aligned with direction d, or None if any field is missing."""
    if not g or d not in (1, -1):
        return None
    v = [g.get(k) for k in FIELDS]
    if any(x is None or (isinstance(x, float) and np.isnan(x)) for x in v):
        return None
    vw, vs, ea, es, rs = v
    return int(vw * d > 0) + int(vs * d > 0) + int(int(ea) == d) + int(es * d > 0) + int(rs * d > 0)


def bucket(s: int) -> str:
    return 'low' if s <= 1 else 'mid' if s <= 3 else 'high'


def carry(markets: dict) -> dict:
    """Pre-declared carry rule over {'nq': buckets, 'xauusd': buckets}; buckets[b] has n, mean_r, twin_diff, twin_p."""
    checks = {}
    for m in ('nq', 'xauusd'):
        b = markets[m]
        mean = lambda k: b.get(k, {}).get('mean_r')
        lo, mid, hi = mean('low'), mean('mid'), mean('high')
        h = b.get('high', {})
        checks[m] = {
            'monotone_low_mid_high': None not in (lo, mid, hi) and lo < mid < hi,
            'high_net_r_ge_0_10': hi is not None and hi >= 0.10,
            'high_beats_twins': h.get('twin_diff') is not None and h['twin_diff'] > 0 and h.get('twin_p') is not None and h['twin_p'] < 0.05,
            'high_n_ge_200': h.get('n', 0) >= 200,
        }
    return {'checks': checks, 'carry_to_phase_b': all(all(c.values()) for c in checks.values())}


# ------------------------------------------------------------------ statistics
def cluster_boot(vals, sess, rng):
    by = defaultdict(list)
    for v, s in zip(vals, sess):
        by[s].append(v)
    keys = list(by)
    sums = np.array([sum(by[k]) for k in keys])
    cnts = np.array([len(by[k]) for k in keys])
    idx = rng.integers(0, len(keys), size=(BOOT, len(keys)))
    return sums[idx].sum(1) / np.maximum(cnts[idx].sum(1), 1)


def summarise(rows: list, rng) -> dict:
    """rows: dicts with R, R2, sess, hit (bool or None), twin (R or None)."""
    if not rows:
        return {'n': 0}
    R = [r['R'] for r in rows]
    sess = [r['sess'] for r in rows]
    out = {'n': len(rows), 'sessions': len(set(sess)), 'mean_r': float(np.mean(R)), 'stress_mean_r': float(np.mean([r['R2'] for r in rows])),
           'win_rate': float(np.mean([x > 0 for x in R]))}
    hits = [r['hit'] for r in rows if r['hit'] is not None]
    if hits:
        out['target_first_rate'] = float(np.mean(hits))
    if len(rows) >= 2:
        b = cluster_boot(R, sess, rng)
        out['ci95'] = [float(np.quantile(b, .025)), float(np.quantile(b, .975))]
    pairs = [(r['R'] - r['twin'], r['sess']) for r in rows if r['twin'] is not None]
    out['twin_pairs'] = len(pairs)
    if pairs:
        out['twin_mean_r'] = float(np.mean([r['twin'] for r in rows if r['twin'] is not None]))
        out['twin_diff'] = float(np.mean([x for x, _ in pairs]))
    if len(pairs) >= 2:
        bd = cluster_boot([x for x, _ in pairs], [s for _, s in pairs], rng)
        out['twin_diff_ci95'] = [float(np.quantile(bd, .025)), float(np.quantile(bd, .975))]
        out['twin_p'] = float(np.mean(bd <= 0))
    return out


def by_buckets(rows: list, rng) -> dict:
    out = {b: summarise([r for r in rows if bucket(r['S']) == b], rng) for b in ('low', 'mid', 'high')}
    out['S5'] = summarise([r for r in rows if r['S'] == 5], rng)
    out['by_score'] = {str(s): {'n': sum(r['S'] == s for r in rows),
                                'mean_r': float(np.mean([r['R'] for r in rows if r['S'] == s])) if any(r['S'] == s for r in rows) else None}
                       for s in range(6)}
    return out


# ------------------------------------------------------------------ data
def c2_rows(market: str) -> tuple[list, dict]:
    import pattern_indicator_c2 as c2
    c2.configure(market)
    s = importlib.util.spec_from_file_location('pcp', ROOT / 'scripts/tradingview/pattern_census_parity.py')
    pcp = importlib.util.module_from_spec(s)
    s.loader.exec_module(pcp)
    export = ROOT / f'reports/research/pattern_indicator_c2/{market}/census_export.csv'
    seqs = sorted(pcp.all_seqs(export))
    integ = {'records': len(seqs), 'missing': len(set(range(seqs[0], seqs[-1] + 1)) - set(seqs)), 'dups': len(seqs) - len(set(seqs))}
    recs = pcp.parse(export)
    integ['unterminated'] = sum(not r['terminated'] for r in recs)
    if integ['missing'] or integ['dups'] or integ['unterminated']:
        raise SystemExit(f'{market}: integrity failed {integ}')
    W = c2.WINDOW
    conf = [r for r in recs if r['state'] == 'CONFIRMED' and W[0] <= r['armed'] and r['resolved'] < W[1] and r.get('O') and r['O'].get('c') is not None]
    twins = defaultdict(list)
    orig = []
    for r in conf:
        if r['pattern'].startswith('RAND_'):
            pat, t0 = r['pattern'][5:].split('@')
            twins[(pat, t0)].append(r)
        else:
            orig.append(r)
    rows, counts = [], {'confirmed_patterns': len(orig), 'no_exact_r': 0, 'score_na': 0}
    for r in orig:
        R = c2.exact(r)
        if R is None:
            counts['no_exact_r'] += 1
            continue
        S = score(r.get('G'), r['direction'])
        if S is None:
            counts['score_na'] += 1
            continue
        risk = abs(r['O']['c'] - r['invalidation'])
        tw = [t for t in twins.get((r['pattern'], r['resolved']), []) if c2.exact(t) is not None]
        rv = (r.get('G') or {}).get('rv')
        rows.append({'R': R, 'R2': R - c2.COST / risk, 'sess': r['resolved'][:8], 'hit': r['O']['first'] == 'TARGET', 'S': S,
                     'pattern': r['pattern'], 'twin': c2.exact(tw[0]) if tw else None, 'rvol_hi': None if rv is None else rv >= 1.5})
    counts['scored'] = len(rows)
    return rows, integ, counts


def wedge_rows() -> tuple[list, dict, dict]:
    sys.path.insert(0, str(ROOT / 'scripts/tradingview'))
    from wedge_validation_parity import parse
    import wedge_validation_v1 as wv
    recs, seqs, unterminated = parse(ROOT / 'reports/research/wedge_validation_v1/export.csv')
    s = sorted(seqs)
    integ = {'records': len(s), 'missing': len(set(range(s[0], s[-1] + 1)) - set(s)), 'dups': len(s) - len(set(s)), 'unterminated': unterminated}
    if integ['missing'] or integ['dups'] or integ['unterminated']:
        raise SystemExit(f'wedge: integrity failed {integ}')
    inside = lambda r: r['sig'] and WEDGE_WINDOW[0] <= r['sig'] < WEDGE_WINDOW[1]
    twins = {r['pair']: r for r in recs if r['kind'] == 'T' and r['R'] is not None}
    trades = [r for r in recs if r['kind'] == 'C' and inside(r) and r['R'] is not None]
    rows, counts = [], {'trades': len(trades), 'score_na': 0}
    for r in trades:
        f = wv.feat(r.get('F'))
        S = score(f, r['d'])
        if S is None:
            counts['score_na'] += 1
            continue
        tw = twins.get(r['pair'])
        rv = f.get('rv')
        rows.append({'R': r['R'], 'R2': r['R'] - WEDGE_COST / abs(r['entry'] - r['stop']), 'sess': r['sig'][:8], 'hit': r['reason'] == 'TARGET' if r['reason'] else None,
                     'S': S, 'pattern': r['pat'], 'twin': tw['R'] if tw and tw['pat'] == r['pat'] else None,
                     'rvol_hi': None if rv is None else rv >= 1.5})
    counts['scored'] = len(rows)
    return rows, integ, counts


# ------------------------------------------------------------------ run
def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def preflight(need_registration: bool) -> dict:
    spec = json.loads(SPEC.read_text())
    if sha(SPEC) != (SPEC.parent / 'SPEC_PHASE_A_v1.sha256').read_text().split()[0]:
        raise SystemExit('spec hash differs from its sha file')
    for rel, d in {**spec['code_sha256'], **spec['inputs_sha256']}.items():
        if sha(ROOT / rel) != d:
            raise SystemExit(f'pinned file changed: {rel}')
    if (OUT / 'RESULT.json').exists():
        raise SystemExit('Phase A already ran: runs once')
    from src.research.experiment_registry import read_registry
    regs = [r for r in read_registry() if r.get('event_type') == 'experiment_registration' and r.get('strategy_id') == SID]
    if need_registration and not any(r.get('spec_sha256') == sha(SPEC) for r in regs):
        raise SystemExit('not registered under this spec')
    if not need_registration and regs:
        raise SystemExit('already registered')
    return spec


def run() -> dict:
    rng = np.random.default_rng(SEED)
    res = {'study': SID, 'spec_sha256': sha(SPEC), 'sets': {}}
    rows_by = {}
    for m in ('nq', 'xauusd'):
        rows, integ, counts = c2_rows(m)
        rows_by[m] = rows
        res['sets'][f'c2_{m}'] = {'integrity': integ, 'counts': counts, 'buckets': by_buckets(rows, rng)}
    rows, integ, counts = wedge_rows()
    rows_by['wedge'] = rows
    res['sets']['wedge_nq_2011_2019'] = {'integrity': integ, 'counts': counts, 'buckets': by_buckets(rows, rng),
                                         'by_candidate': {c: by_buckets([r for r in rows if r['pattern'] == c], rng) for c in sorted({r['pattern'] for r in rows})}}
    # report-only: by pattern x bucket, and the activity flag inside each bucket (NQ sets)
    for m in ('nq', 'xauusd'):
        rows = rows_by[m]
        res['sets'][f'c2_{m}']['by_pattern'] = {
            p: {b: {'n': len(x), 'mean_r': float(np.mean([r['R'] for r in x])) if x else None}
                for b in ('low', 'mid', 'high') for x in [[r for r in rows if r['pattern'] == p and bucket(r['S']) == b]]}
            for p in sorted({r['pattern'] for r in rows})}
    for key, rows in (('c2_nq', rows_by['nq']), ('wedge_nq_2011_2019', rows_by['wedge'])):
        res['sets'][key]['rvol_flag'] = {f'{b}_{"rvol_ge_1_5" if v else "rvol_lt_1_5"}': summarise([r for r in rows if bucket(r['S']) == b and r['rvol_hi'] is v], rng)
                                         for b in ('low', 'mid', 'high') for v in (True, False)}
    res['decision'] = carry({'nq': res['sets']['c2_nq']['buckets'], 'xauusd': res['sets']['c2_xauusd']['buckets']})
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--register', action='store_true')
    g.add_argument('--run', action='store_true')
    a = ap.parse_args()
    from src.research import experiment_registry as registry
    if a.register:
        spec = preflight(need_registration=False)
        registry.register_experiment(
            hypothesis='CONFLUENCE-v1 Phase A: net R of chart-pattern events rises with a fixed 5-indicator agreement score; '
                       'descriptive on consumed exports, hypothesis-only', strategy_id=SID, spec_sha256=sha(SPEC),
            parameters={'kind': 'descriptive_audit_consumed_exports', 'spec': str(SPEC.relative_to(ROOT)), 'owner_approval': spec['owner_approval']},
            instrument='NQ, XAUUSD', timeframe='5m TradingView census v3 exports',
            partition='consumed: C2 NQ 2019-11..2022-10, C2 XAUUSD 2015-07..2018-06, wedge validation NQ 2011-12..2019-10',
            status='REGISTERED_BEFORE_RUN', timestamp=datetime.now(timezone.utc).isoformat(), source='scripts/research/confluence_phase_a.py')
        print(f'Registered {SID} (spec {sha(SPEC)[:12]})')
        return 0
    preflight(need_registration=True)
    res = run()
    res['run_utc'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
    res['broker_execution_enabled'] = False
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'RESULT.json').write_text(json.dumps(res, indent=1, default=str) + '\n')
    h = sha(OUT / 'RESULT.json')
    registry.record_spec_experiment_outcome(strategy_id=SID, spec_sha256=res['spec_sha256'],
                                            outcome={'result_sha256': h, 'carry_to_phase_b': res['decision']['carry_to_phase_b'], 'checks': res['decision']['checks']},
                                            status='PHASE_A_COMPLETE', source=str((OUT / 'RESULT.json').relative_to(ROOT)),
                                            recorded_at=datetime.now(timezone.utc).isoformat())
    brief = {k: {b: {x: v['buckets'][b].get(x) for x in ('n', 'mean_r', 'stress_mean_r', 'twin_diff', 'twin_p')} for b in ('low', 'mid', 'high', 'S5')}
             for k, v in res['sets'].items()}
    print(json.dumps({'result_sha256': h, 'decision': res['decision'], 'buckets': brief}, indent=1, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
