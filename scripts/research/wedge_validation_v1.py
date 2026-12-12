#!/usr/bin/env python3
"""WEDGE-VALIDATION-V1: R-primary validation of two NQ candidates chosen AFTER C2 (disclosed). Not proof of profitability.

    .venv/bin/python scripts/research/wedge_validation_v1.py --plan
    .venv/bin/python scripts/research/wedge_validation_v1.py --register      # only after the owner approves the plan
    .venv/bin/python scripts/research/wedge_validation_v1.py --analyse EXPORT.csv   # once

## Candidates (frozen)

- **A:** RISING_WEDGE (short), confirmed with RVOL ≥ 1.5 on the confirmation bar.
- **B:** FALLING_WEDGE (long), confirmed with VWAP − VWAP[6 bars] in the trade's direction on the confirmation bar.
- Detection is census v3, unchanged. It is verified against ARCA (MNQ 2025, runs e725775f and b93f39e6).

## Data

- CME_MINI:NQ1! 5m RTH (TradingView's 09:30–16:15 ET), back-adjustment off. History probe 2d0905f2: gap-free from 2011-11-21.
- **Signals counted:** 2011-12-20..2019-10-31, after a 20-session RVOL warm-up.
- ARCA has never used these dates. 2019-11 onward was used by C2; the index reserved windows begin 2022-11.

## Execution (WEDGE-VALIDATION-EXEC-v1, simulated in Pine, one contract per signal)

- **Entry:** the next bar's open + 1 tick adverse.
- **Skips, counted:** another session, entry through the stop, entry through the target.
- **Stop:** the census invalidation level. Touch fills at the stop − 1 tick; a gap through it fills at the open − 1 tick.
- **Target:** the census target, filled only when traded through by 1 tick. Stop first when both fall in one bar.
- **Time exit:** the close of the 12th bar held, or the session's last bar, − 1 tick.
- **Cost:** 0.225 points round turn ($4.50). Sensitivity at 2× cost.
- **R** = (d × (exit − entry) − cost) / |entry − stop|.
- **Signal-time observability:** RVOL, VWAP and the pivots all come from completed bars. Pivots are known 2 bars after
  they form. Entry is on the next bar.

## Benchmark

- **Exposure-matched random twins:** same direction, same stop/target distances, same exit rules.
- Each starts at a seeded random bar 1..24 after the signal, in the same session.
- Pairs are formed where both legs traded.

## Tests (Holm across all four)

| Test | Hypothesis | Method |
|---|---|---|
| H1_A, H1_B | mean R > 0 | session-cluster bootstrap (2,000 replicates, seed 20261120), one-sided |
| H2_A, H2_B | mean (R_candidate − R_twin) > 0 | same |

- **Overlap:** all signals count, and the clustering is by session. A non-overlapping subset (a new trade only after the
  previous one of the same candidate has exited) is reported as a sensitivity.

## Decision per candidate

| Verdict | Rule |
|---|---|
| SUPPORTED_FOR_FORWARD_PAPER | ≥ 100 trades, H1 and H2 Holm p < 0.05, mean R > 0 in ≥ 5 of the 8 calendar years 2012–2019, AND mean R > 0 at 2× cost |
| INCONCLUSIVE | < 100 trades |
| NOT_VALIDATED | everything else |

## Reported (no test)

- By year.
- By ATR-percentile tercile (regime).
- By EMA20/200 alignment with the trade.
- By time of day (09:30–10:30 / 10:30–14:00 / 14:00–16:15).
- Excluding roll weeks: the 8 calendar days before the third Friday of Mar/Jun/Sep/Dec.
- Win rate, profit factor in R, maximum drawdown in R, longest losing streak, and trades per year.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import numpy as np  # noqa: E402

OUT = ROOT/'reports/research/wedge_validation_v1'
PINE = ROOT/'tradingview/pine/arca_wedge_validation_v1_nq_run.pine'
WINDOW = ('201112200000', '201911010000')
COST, BOOT, SEED, ALPHA, MIN_TRADES = .225, 2000, 20261120, .05, 100
CANDS = ('A_RW_RVOL', 'B_FW_VWAPSLOPE')
YEARS = list(range(2012, 2020))


def spec():
    return {'id': 'WEDGE-VALIDATION-V1', 'symbol': 'CME_MINI:NQ1!', 'pine_sha256': hashlib.sha256(PINE.read_bytes()).hexdigest(),
            'candidates': {'A_RW_RVOL': 'RISING_WEDGE short, RVOL >= 1.5', 'B_FW_VWAPSLOPE': 'FALLING_WEDGE long, VWAP 30-min slope aligned'},
            'window_signals': WINDOW, 'cost_points': COST, 'bootstrap': BOOT, 'seed': SEED, 'alpha': ALPHA, 'min_trades': MIN_TRADES,
            'years': YEARS, 'execution': 'WEDGE-VALIDATION-EXEC-v1 (src/research/wedge_validation_exec.py mirror)',
            'selection_disclosure': 'candidates chosen after observing C2 NQ results', 'rules': 'module docstring of scripts/research/wedge_validation_v1.py'}


def parse(path):
    sys.path.insert(0, str(ROOT/'scripts/tradingview'))
    from wedge_validation_parity import parse as p
    return p(path)


def feat(f):
    out = {}
    for k in (f or '').split(','):
        for key in ('rv', 'vr', 'rs', 'vw', 'vs', 'ea', 'es', 'ap'):
            if k.startswith(key):
                v = k[len(key):]
                out[key] = None if v in ('na', '') else float(v)
                break
        else:
            if k.startswith('r'):
                out['r'] = None if k[1:] in ('na', '') else float(k[1:])
            elif k.startswith('m'):
                out['m'] = int(k[1:])
    return out


def boot(vals, sess, rng):
    by = defaultdict(list)
    for v, s in zip(vals, sess):
        by[s].append(v)
    keys = list(by)
    sums = np.array([sum(by[k]) for k in keys])
    cnts = np.array([len(by[k]) for k in keys])
    idx = rng.integers(0, len(keys), size=(BOOT, len(keys)))
    return sums[idx].sum(1) / np.maximum(cnts[idx].sum(1), 1)


def third_friday(y, mth):
    d = date(y, mth, 15)
    while d.weekday() != 4:
        d += timedelta(days=1)
    return d


def roll_week(day):
    d = date(int(day[:4]), int(day[4:6]), int(day[6:8]))
    for mth in (3, 6, 9, 12):
        tf = third_friday(d.year, mth)
        if tf - timedelta(days=8) <= d <= tf:
            return True
    return False


def stats(rs):
    rs = list(rs)
    if not rs:
        return {'n': 0}
    a = np.array(rs)
    eq = np.cumsum(a)
    dd = float(np.max(np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq]))
    streak = worst = 0
    for x in a:
        streak = streak + 1 if x < 0 else 0
        worst = max(worst, streak)
    wins, losses = a[a > 0].sum(), -a[a < 0].sum()
    return {'n': len(a), 'mean_r': float(a.mean()), 'win_rate': float((a > 0).mean()), 'profit_factor_r': float(wins / losses) if losses > 0 else None,
            'max_drawdown_r': dd, 'longest_losing_streak': worst, 'total_r': float(a.sum())}


def holm(ps):
    items = sorted(ps.items(), key=lambda kv: kv[1])
    out, run = {}, 0.0
    for i, (k, p) in enumerate(items):
        run = max(run, min(1.0, p * (len(items) - i)))
        out[k] = run
    return out


def analyse(export):
    recs, seqs, unterminated = parse(export)
    s = sorted(seqs)
    integ = {'n': len(s), 'missing': len(set(range(s[0], s[-1] + 1)) - set(s)) if s else None, 'dups': len(s) - len(set(s)), 'unterminated': unterminated}
    if integ['missing'] or integ['dups'] or integ['unterminated']:
        raise SystemExit(f'Integrity failed {integ}; nothing analysed')
    rng = np.random.default_rng(SEED)
    inside = lambda r: r['sig'] and WINDOW[0] <= r['sig'] < WINDOW[1]
    res = {'integrity': integ, 'candidates': {}}
    ps = {}
    for c in CANDS:
        cand = [r for r in recs if r['kind'] == 'C' and r['pat'] == c and inside(r)]
        trades = [r for r in cand if r['R'] is not None]
        skips = defaultdict(int)
        for r in cand:
            if r['R'] is None:
                skips[r['reason']] += 1
        R = [r['R'] for r in trades]
        sess = [r['sig'][:8] for r in trades]
        out = {'signals': len(cand), 'skips': dict(skips), 'all': stats(R)}
        if len(trades) >= 2:
            b = boot(R, sess, rng)
            out['all']['ci95'] = [float(np.quantile(b, .025)), float(np.quantile(b, .975))]
            ps[('H1', c)] = float(np.mean(b <= 0))
        twins = {r['pair']: r for r in recs if r['kind'] == 'T' and r['pat'] == c and r['R'] is not None}
        pairs = [(r['R'] - twins[r['pair']]['R'], r['sig'][:8]) for r in trades if r['pair'] in twins]
        out['twins'] = {'pairs': len(pairs), 'twin_mean_r': float(np.mean([twins[r['pair']]['R'] for r in trades if r['pair'] in twins])) if pairs else None}
        if len(pairs) >= 2:
            bd = boot([x for x, _ in pairs], [s_ for _, s_ in pairs], rng)
            out['twins'].update(mean_diff=float(np.mean([x for x, _ in pairs])), ci95=[float(np.quantile(bd, .025)), float(np.quantile(bd, .975))])
            ps[('H2', c)] = float(np.mean(bd <= 0))
        out['by_year'] = {y: stats([r['R'] for r in trades if r['sig'][:4] == str(y)]) for y in YEARS}
        cost2 = [(r['R'] - COST / abs(r['entry'] - r['stop'])) for r in trades]
        out['cost_2x'] = stats(cost2)
        last_exit, nonover = '', []
        for r in sorted(trades, key=lambda r: r['sig']):
            if r['sig'] >= last_exit:
                nonover.append(r['R'])
                last_exit = r['xt'] or r['sig']
        out['non_overlapping_approx'] = stats(nonover)
        fe = [(r, feat(r.get('F'))) for r in trades]
        grp = lambda f: {k: stats([r['R'] for r, x in fe if f(r, x) == k]) for k in sorted({f(r, x) for r, x in fe if f(r, x) is not None})}
        out['by_regime'] = {
            'atr_tercile': grp(lambda r, x: None if x.get('ap') is None else 'low' if x['ap'] < 33.3 else 'mid' if x['ap'] <= 66.7 else 'high'),
            'ema20_200_aligned': grp(lambda r, x: None if x.get('ea') is None else str(int(x['ea']) == r['d'])),
            'time_of_day': grp(lambda r, x: None if x.get('m') is None else '0930-1030' if x['m'] < 630 else '1030-1400' if x['m'] < 840 else '1400-1615')}
        out['excluding_roll_weeks'] = stats([r['R'] for r in trades if not roll_week(r['sig'][:8])])
        out['trades_per_year'] = len(trades) / 8
        res['candidates'][c] = out
    hp = holm(ps)
    for (h, c), v in hp.items():
        res['candidates'][c].setdefault('tests', {})[h] = {'p': ps[(h, c)], 'holm_p': v}
    for c in CANDS:
        o = res['candidates'][c]
        t = o.get('tests', {})
        pos_years = sum(1 for y in YEARS if (o['by_year'][y].get('mean_r') or 0) > 0)
        o['positive_years'] = pos_years
        if o['all']['n'] < MIN_TRADES:
            v = 'INCONCLUSIVE'
        elif (t.get('H1', {}).get('holm_p', 1) < ALPHA and t.get('H2', {}).get('holm_p', 1) < ALPHA and pos_years >= 5
              and (o['cost_2x'].get('mean_r') or 0) > 0 and o['all']['mean_r'] > 0):
            v = 'SUPPORTED_FOR_FORWARD_PAPER'
        else:
            v = 'NOT_VALIDATED'
        o['verdict'] = v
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
    OUT.mkdir(parents=True, exist_ok=True)
    if a.register:
        (OUT/'spec.json').write_bytes(sb)
        if not any(r.get('spec_sha256') == sha for r in registry.read_registry()):
            registry.register_experiment(hypothesis='WEDGE-VALIDATION-V1: NQ rising wedge + RVOL>=1.5 (short) and falling wedge + VWAP slope (long) have positive net R and beat exposure-matched random twins on never-used NQ 2011-12..2019-10',
                                         strategy_id='WEDGE_VALIDATION_V1_NQ', spec_sha256=sha,
                                         parameters={'kind': 'formal_trading_rule_validation', 'spec': str((OUT/'spec.json').relative_to(ROOT)),
                                                     'selection_disclosure': 'candidates chosen after C2', 'owner_approval': 'owner plan approval required before run'},
                                         instrument='NQ', timeframe='5m TradingView, simulated execution', partition='NQ 2011-11-21..2019-10-31 (never used by ARCA)',
                                         status='REGISTERED_BEFORE_RUN', timestamp=datetime.now(timezone.utc).isoformat(), source='scripts/research/wedge_validation_v1.py')
        print(f'Registered WEDGE_VALIDATION_V1_NQ (spec {sha[:12]}).')
        return 0
    if (OUT/'results.json').exists():
        raise SystemExit('Already analysed; never repeated.')
    if hashlib.sha256((OUT/'spec.json').read_bytes()).hexdigest() != sha:
        raise SystemExit('Spec changed since registration')
    res = analyse(Path(a.analyse))
    res.update(spec_sha256=sha, export_sha256=hashlib.sha256(Path(a.analyse).read_bytes()).hexdigest(), completed_at=datetime.now(timezone.utc).isoformat())
    (OUT/'results.json').write_text(json.dumps(res, indent=1, default=str))
    h = hashlib.sha256((OUT/'results.json').read_bytes()).hexdigest()
    registry.record_spec_experiment_outcome(strategy_id='WEDGE_VALIDATION_V1_NQ', spec_sha256=sha,
                                            outcome={'results_sha256': h, 'verdicts': {c: res['candidates'][c]['verdict'] for c in CANDS}},
                                            status='VALIDATION_COMPLETE', source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({c: {k: res['candidates'][c][k] for k in ('verdict', 'signals', 'all', 'twins', 'positive_years', 'cost_2x')} for c in CANDS}, indent=1, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
