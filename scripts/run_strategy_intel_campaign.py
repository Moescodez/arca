#!/usr/bin/env python3
"""ARCA-STRATEGY-INTEL-20261116 campaign, owner-approved 2026-11-16. Six registered trials on MNQ development data.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_strategy_intel_campaign.py --plan   # frozen plan; opens no prices
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_strategy_intel_campaign.py          # registers all six, then runs

Plan: docs/research/ARCA_STRATEGY_INTELLIGENCE_READINESS_2026-11-16.md section 9. Everything here is fixed before any
bar is read.

**Data:** research_workbench.binding(), MNQ 2025-03-17..2026-01-02. This window has been reused by many earlier
studies, so results are discovery evidence only. The 2026-H1 validation and every reserved window stay unread.

**Trials:**
- **T1** RESCORE_ORB15_V1_MODE_A (descriptive).
- **T2** RESCORE_MOMENTUM_V1_MODE_A (descriptive). Frozen verdicts are unchanged. Mode B is re-run as a reproduction check
  against the saved ledgers.
- **T3/T4/T5** ORB owner method variants A/B/C:
  - Mode A (1 contract) is primary. 3-tick stress, Mode B, and N1/N2 random twins (200 each).
  - **T3 only:** E, six preregistered context splits of A's Mode A ledger.
  - **B, C and the 6 splits:** incremental tests against A, Holm across all 8.
- **T6** CAUSAL_PATTERNS_V1 on MNQ 5-minute bars:
  - five patterns, each against matched random-time twins (200), Holm across the 5.
- A completed trial is never repeated. If a trial crashes before finishing, a rerun records a RESUMED_AFTER_INCOMPLETE event.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/'scripts/research'))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.backtest import evaluation_modes as modes  # noqa: E402
from src.backtest import replay_engine as engine  # noqa: E402
from src.backtest import research_execution as execution  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.backtest.intraday_momentum import CONFIG as MOM_CONFIG, IntradayMomentum  # noqa: E402
from src.backtest.orb15_break_retest import CONFIG as ORB_CONFIG, ORB15BreakRetest  # noqa: E402
from src.backtest.orb_owner_method import FILTERS, ORBOwnerMethod  # noqa: E402
from src.backtest.orb_owner_specs import CONTEXT_SPLITS, VARIANTS  # noqa: E402
from src.backtest.replay_engine import WINDOW, RegisteredRules  # noqa: E402
from src.backtest.replay_resting_limit import RestingLimitV2Engine  # noqa: E402
from src.backtest.structural_exit_engine import StructuralFundedEngine, StructuralMarketEdgeEngine  # noqa: E402
from src.research import admission_gates, experiment_registry as registry  # noqa: E402
from src.research.causal_patterns import VERSION as PAT_VERSION, CausalPatternDetector  # noqa: E402

CAMPAIGN = 'ARCA-STRATEGY-INTEL-20261116'
OUT = ROOT/'reports/futures/claude_research/strategy_intel_20261116'
REPS = 200
PERMS = 5000
TICK, PV, FEE = .25, 2.0, 1.22
TWIN_BAR_ENDS = list(range(595, 691, 5))           # 09:55..11:30, the ORB signal window after the earliest retest
PATTERNS = ['RECTANGLE', 'TRIPLE_TOP', 'TRIPLE_BOTTOM', 'RISING_WEDGE', 'FALLING_WEDGE']
PAT_CONFIRM_WINDOW = (590, 900)                    # confirmation bar ends 09:50..15:00 ET
PAT_TWIN_ENDS = list(range(600, 901, 5))
VERDICT_RULE = ('INSUFFICIENT_EVIDENCE if fewer than 30 Mode A trades. REJECTED if Mode A mean net R <= 0 or Holm p >= 0.05 '
                'vs N1. SUPPORTED_CANDIDATE only if mean net R > 0, Holm p < 0.05 vs N1 and N2, long and short mean net R '
                'both >= 0, and gates-v2 qualification passes. Otherwise INSUFFICIENT_EVIDENCE. An indicator "adds value" '
                'only if its incremental test is Holm p < 0.05 across the 8 ORB comparisons. Development only; never live trading.')
SPECS = {
    'T1_RESCORE_ORB15_V1_MODE_A': {'strategy': 'MNQ_ORB15_BREAK_RETEST_OF_V1', 'kind': 'descriptive_rescore', 'mode': 'MARKET_EDGE',
                                   'frozen_verdict': 'REJECTED (unchanged)'},
    'T2_RESCORE_MOMENTUM_V1_MODE_A': {'strategy': 'MNQ_INTRADAY_MOMENTUM_1515_V1', 'kind': 'descriptive_rescore', 'mode': 'MARKET_EDGE',
                                      'frozen_verdict': 'REJECTED (unchanged)'},
    'T3_ORB_OWNER_A': {'config': VARIANTS['A'], 'kind': 'formal_trading_rule', 'context_splits': CONTEXT_SPLITS},
    'T4_ORB_OWNER_B': {'config': VARIANTS['B'], 'kind': 'formal_trading_rule', 'incremental_vs': 'A'},
    'T5_ORB_OWNER_C': {'config': VARIANTS['C'], 'kind': 'formal_trading_rule', 'incremental_vs': 'A'},
    'T6_CAUSAL_PATTERNS_MNQ_5M': {'detector': PAT_VERSION, 'patterns': PATTERNS, 'kind': 'formal_pattern_study',
                                  'trade': 'entry next 1m open +1 tick after the confirmation close; stop = invalidation; target = measured; '
                                           'stop first on ties; target needs a tick through; flat 15:45 open -1 tick; fee $1.22',
                                  'confirm_window_et_minutes': PAT_CONFIRM_WINDOW,
                                  'null': 'same session, same direction, same stop and target distances, random 5m bar end 10:00-15:00',
                                  'verdict': 'per pattern: INSUFFICIENT_EVIDENCE if < 30 traded events; else PREDICTIVE_CANDIDATE if mean net R > 0 '
                                             'and Holm p < 0.05 across 5 patterns; else NOT_PREDICTIVE'},
}
COMMON = {'campaign': CAMPAIGN, 'instrument': 'MNQ', 'data': 'research_workbench.binding() MNQ 2025-03-17..2026-01-02 (reused, disclosed)',
          'methodology': modes.METHODOLOGY, 'engine': 'replay_resting_limit_v2', 'costs': 'tick 0.25, $2/pt, fee $1.22; slip 1 (primary), 3 (stress)',
          'replications': REPS, 'permutations': PERMS, 'verdict_rule': VERDICT_RULE, 'seed_base': 2026111620}


def spec_bytes(name):
    return json.dumps({'trial': name, **COMMON, **SPECS[name]}, sort_keys=True, indent=1, default=str).encode()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def holm(ps: dict):
    items = sorted(ps.items(), key=lambda kv: kv[1])
    out, run = {}, 0.0
    for i, (k, p) in enumerate(items):
        run = max(run, min(1.0, p * (len(items) - i)))
        out[k] = run
    return out


def mean(xs):
    return sum(xs) / len(xs) if xs else None


def ledger_summary(trades):
    rs = [t['net_r'] for t in trades]
    by = lambda d: [t['net_r'] for t in trades if t['direction'] == d]
    return {'trades': len(trades), 'net_usd': round(sum(t['net_pnl'] for t in trades), 2), 'mean_net_r': mean(rs),
            'mean_gross_r': mean([t['gross_pnl'] / t['initial_risk_usd'] for t in trades]),
            'win_rate': mean([r > 0 for r in rs]), 'long': {'n': len(by(1)), 'mean_net_r': mean(by(1))},
            'short': {'n': len(by(-1)), 'mean_net_r': mean(by(-1))},
            'exits': pd.Series([t['exit_reason'] for t in trades]).value_counts().to_dict() if trades else {},
            'max_dd_usd': _dd([t['net_pnl'] for t in trades]), 'by_month': _by_month(trades)}


def _dd(p):
    eq = peak = dd = 0.0
    for x in p:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return round(dd, 2)


def _by_month(trades):
    out = {}
    for t in trades:
        m = t['session'][:7]
        out.setdefault(m, [0, 0.0])
        out[m][0] += 1
        out[m][1] = round(out[m][1] + t['net_r'], 4)
    return out


def anatomy(trades):
    rows = [{'session': t['session'], 'entry_ms': t['entry_time'], 'gross': t['gross_pnl'], 'fees': t['fees'], 'net': t['net_pnl'],
             'risk': t['initial_risk_usd'], 'own_r': t['net_r'], 'prior5': None, 'dir': t['direction'],
             'exit': 'stop' if 'STOP' in t['exit_reason'] else 'target' if 'TARGET' in t['exit_reason'] else 'flat' if 'FLAT' in t['exit_reason'] else 'other'}
            for t in trades]
    if len(rows) < 2 or len({round(r['net'] / r['risk'], 12) for r in rows}) < 2:
        return None     # edge_anatomy needs a nonzero spread; qualification then fails closed
    return __import__('edge_anatomy').metrics(rows)


def perm_test(group, rest, seed):
    """One-sided: is mean(group) > mean(rest)? Label permutation."""
    if len(group) < 5 or len(rest) < 5:
        return {'n_in': len(group), 'n_out': len(rest), 'diff': None, 'p': 1.0, 'note': 'fewer than 5 on a side; p set to 1'}
    rng = np.random.default_rng(seed)
    pool = np.array(group + rest)
    obs = float(np.mean(group) - np.mean(rest))
    k, hits = len(group), 0
    for _ in range(PERMS):
        rng.shuffle(pool)
        hits += (pool[:k].mean() - pool[k:].mean()) >= obs - 1e-12
    return {'n_in': len(group), 'n_out': len(rest), 'mean_in': float(np.mean(group)), 'mean_out': float(np.mean(rest)), 'diff': obs,
            'p': float((1 + int(hits)) / (PERMS + 1))}


# ----------------------------------------------------------------------------------------------- benchmarks (ORB)
class Twin(RegisteredRules):
    schedule: dict = {}

    def _on_entry_bar(self, r, emit):
        self.previous = r
        item = self.schedule.get((r.session, r.end_minute))
        if r.session not in self.evaluation or item is None or not WINDOW[0] <= r.end_minute <= WINDOW[1]:
            return None
        d, dist, tdist = item
        return {'config': self.config['id'], 'session': r.session, 'contract': r.contract, 'signal_time': r.iso_end, 'direction': d,
                'signal_close': float(r.close), 'stop': execution.tickround(r.close - d * dist, self.tick, -d), 'limit': float(r.close) + d * self.tick,
                'target_price': float(r.close) + d * tdist, 'prior5_volume': float(r.volume), 'htf_aligned': True, 'signal_eligible': True,
                'reason': 'ELIGIBLE', 'setup': 'RANDOM', 'volatility_regime': 'UNCLASSIFIED', 'atr': 0.}


def twins(data, info, trades, config, seed, same_direction):
    rng = random.Random(seed)
    means = []
    for rep in range(REPS):
        sched = {}
        for t in trades:
            dist, tdist = abs(t['entry'] - t['initial_stop']), abs(t['target'] - t['entry'])
            d = t['direction'] if same_direction else rng.choice((1, -1))
            for _ in range(50):
                end = rng.choice(TWIN_BAR_ENDS)
                if (t['session'], end) not in sched:
                    break
            sched[(t['session'], end)] = (d, dist, tdist)
        cls = type('TwinRep', (Twin,), {'schedule': sched})
        e = StructuralMarketEdgeEngine(data, {**config, 'id': f"{config['id']}-twin-{rep}"}, info, slip=1, strategy_cls=cls).run()
        means.append(mean([x['net_r'] for x in e.trades]) or 0.0)
    return means


# ----------------------------------------------------------------------------------------------- trials
def t_rescore(name, data, info, cls, config, saved_path):
    a = modes.MarketEdgeEngine(data, config, info, slip=1, strategy_cls=cls).run()
    a3 = modes.MarketEdgeEngine(data, config, info, slip=3, strategy_cls=cls).run()
    b = RestingLimitV2Engine(data, config, info, slip=1, strategy_cls=cls).run()
    if modes.signal_keys(a) != modes.signal_keys(b):
        raise SystemExit('Mode A/B signal mismatch')
    saved = json.loads(saved_path.read_text())['arms']['primary_slip1']['ledger']
    repro = len(saved) == len(b.trades) and all(abs(x['net_pnl'] - y['net_pnl']) < 1e-6 and x['signal_time'] == y['signal_time'] for x, y in zip(saved, b.trades))
    return {'mode_a': ledger_summary(a.trades), 'mode_a_stress3': ledger_summary(a3.trades), 'mode_b': ledger_summary(b.trades),
            'signals': len(a.decisions), 'mode_a_dispositions': modes.summarize(a)['dispositions'],
            'mode_b_dispositions': modes.summarize(b)['dispositions'], 'mode_b_reproduces_saved_ledger': repro,
            'mode_a_anatomy': anatomy(a.trades), 'ledger_mode_a': a.trades,
            'verdict': 'DESCRIPTIVE (frozen verdict REJECTED unchanged)'}


def t_orb(name, data, info, config, seed):
    a = StructuralMarketEdgeEngine(data, config, info, slip=1, strategy_cls=ORBOwnerMethod).run()
    a3 = StructuralMarketEdgeEngine(data, config, info, slip=3, strategy_cls=ORBOwnerMethod).run()
    b = StructuralFundedEngine(data, config, info, slip=1, strategy_cls=ORBOwnerMethod).run()
    if modes.signal_keys(a) != modes.signal_keys(b):
        raise SystemExit('Mode A/B signal mismatch')
    s = ledger_summary(a.trades)
    print(f"{name}: Mode A {s['trades']} trades, mean net R {s['mean_net_r']}", flush=True)
    res = {'mode_a': s, 'mode_a_stress3': ledger_summary(a3.trades), 'mode_b': ledger_summary(b.trades), 'signals': len(a.decisions),
           'no_trade_setups': pd.Series([x['result'] for x in getattr(a.strategy, 'no_trades', [])]).value_counts().to_dict(),
           'mode_a_dispositions': modes.summarize(a)['dispositions'], 'initial_rr': _q([d.get('initial_rr') for d in a.decisions]),
           'ledger_mode_a': a.trades, 'decisions_mode_a': a.decisions}
    bench = {}
    if len(a.trades) >= 5:
        for null, same in (('N1', False), ('N2', True)):
            ms = twins(data, info, a.trades, config, seed + (1 if same else 0), same)
            actual = s['mean_net_r']
            bench[null] = {'p': (1 + sum(m >= actual for m in ms)) / (REPS + 1), 'median_mean_net_r': statistics.median(ms),
                           'p05': sorted(ms)[int(.05 * REPS)], 'p95': sorted(ms)[int(.95 * REPS) - 1]}
            print(f"  {null}: p {bench[null]['p']:.4f}, random median {bench[null]['median_mean_net_r']:.4f}", flush=True)
        for k, v in holm({k: v['p'] for k, v in bench.items()}).items():
            bench[k]['holm_p'] = v
    res['benchmarks'] = bench
    pm = anatomy(a.trades)
    sm = anatomy(a3.trades)
    shares = [1 / d['prior5_volume'] for d in a.decisions if d.get('disposition') == 'FILLED' and d.get('prior5_volume')]
    # Mode A drawdown gate: 1-contract drawdown against the same $2,000 limit the frozen account uses (preregistered here).
    res['qualification'] = admission_gates.qualification(pm, stress_net_r=sm['mean_net_r'] if sm else None, account_limit_usd=2000,
                                                         capacity={'stress_net_r': sm['mean_net_r'] if sm else None,
                                                                   'volume_share': statistics.median(shares) if shares else None}) if pm else None
    res['anatomy'] = pm
    n, mr = s['trades'], s['mean_net_r']
    if n < 30:
        v = 'INSUFFICIENT_EVIDENCE'
    elif mr is None or mr <= 0 or bench.get('N1', {}).get('holm_p', 1) >= .05:
        v = 'REJECTED'
    elif (bench['N2']['holm_p'] < .05 and (s['long']['mean_net_r'] or 0) >= 0 and (s['short']['mean_net_r'] or 0) >= 0
          and res['qualification'] and res['qualification'].get('passed')):
        v = 'SUPPORTED_CANDIDATE'
    else:
        v = 'INSUFFICIENT_EVIDENCE'
    res['verdict'] = v
    return res


def _q(xs):
    xs = sorted(x for x in xs if x is not None)
    return {'n': len(xs), 'p25': xs[len(xs) // 4], 'median': xs[len(xs) // 2], 'p75': xs[3 * len(xs) // 4]} if xs else {'n': 0}


def context_splits(res_a, seed):
    decs = {d['signal_time']: d for d in res_a['decisions_mode_a']}
    out = {}
    for i, f in enumerate(CONTEXT_SPLITS):
        yes, no = [], []
        for t in res_a['ledger_mode_a']:
            d = decs[t['signal_time']]
            ctx = {**d['context'], 'prev_session': d.get('prev_session')}
            (yes if FILTERS[f](ctx, t['direction'], d['signal_close']) else no).append(t['net_r'])
        out[f] = perm_test(yes, no, seed + i)
    return out


def incremental(res_x, res_a, seed):
    keys = {t['signal_time'] for t in res_x['ledger_mode_a']}
    rest = [t['net_r'] for t in res_a['ledger_mode_a'] if t['signal_time'] not in keys]
    return perm_test([t['net_r'] for t in res_x['ledger_mode_a']], rest, seed)


# ----------------------------------------------------------------------------------------------- patterns
def session_arrays(frame, sessions):
    out = {}
    f = frame[frame.session_end_date.astype(str).isin(sessions)]
    for s, g in f.groupby(f.session_end_date.astype(str)):
        g = g.sort_values('bar_start_utc')
        et = g.bar_start_et
        utc = pd.to_datetime(g.bar_start_utc, utc=True)
        out[s] = {'utc': ((utc - pd.Timestamp('1970-01-01', tz='UTC')) // pd.Timedelta(seconds=1)).to_numpy(np.int64),
                  'm': (et.dt.hour * 60 + et.dt.minute).to_numpy(), 'o': g.open.to_numpy(float), 'h': g.high.to_numpy(float),
                  'l': g.low.to_numpy(float), 'c': g.close.to_numpy(float)}
    return out


def bars5(arr, s):
    rows = []
    m = arr['m']
    for k in range(78):
        idx = np.where((m >= 570 + 5 * k) & (m < 575 + 5 * k))[0]
        if len(idx) != 5:
            continue
        rows.append({'session': s, 'end_m': 575 + 5 * k, 'end_utc': int(arr['utc'][idx[-1]]) + 60, 'high': float(arr['h'][idx].max()),
                     'low': float(arr['l'][idx].min()), 'close': float(arr['c'][idx[-1]])})
    return rows


def sim(arr, start_utc, d, stop_dist, tgt_dist):
    """Enter at the open of the minute starting at start_utc. Returns net R or None if no entry."""
    i = np.searchsorted(arr['utc'], start_utc)
    if i >= len(arr['utc']) or arr['utc'][i] != start_utc or arr['m'][i] >= 945:
        return None
    entry = execution.tickround(arr['o'][i] + d * TICK, TICK, d)
    stop, tgt = entry - d * stop_dist, entry + d * tgt_dist
    risk = (stop_dist + TICK) * PV + FEE
    for j in range(i, len(arr['m'])):
        o, h, l = arr['o'][j], arr['h'][j], arr['l'][j]
        if arr['m'][j] >= 945:
            px = o - d * TICK
            break
        if j > i and d * (o - stop) <= 0:
            px = o - d * TICK
            break
        if (l <= stop) if d == 1 else (h >= stop):
            px = stop - d * TICK
            break
        if (h >= tgt + TICK) if d == 1 else (l <= tgt - TICK):
            px = tgt
            break
    else:
        px = arr['c'][-1]
    return (d * (px - entry) * PV - FEE) / risk


def t_patterns(data_frame, info, seed):
    sessions = sorted(set(info['warmup_sessions']) | set(info['evaluation_sessions']))
    evals, rolls = set(info['evaluation_sessions']), set(info['roll_sessions'])
    arrs = session_arrays(data_frame, sessions)
    det = CausalPatternDetector()
    events = []
    for s in sessions:
        if s not in arrs:
            continue
        for b in bars5(arrs[s], s):
            for e in det.add_bar(b):
                e['session'] = s
                e['confirm_end_m'] = b['end_m']
                events.append(e)
    traded = {p: [] for p in PATTERNS}
    status = {}
    for e in events:
        status.setdefault(e['pattern'], {}).setdefault(e['status'], 0)
        status[e['pattern']][e['status']] += 1
        if e['status'] != 'CONFIRMED' or e['session'] not in evals or e['session'] in rolls:
            continue
        if not PAT_CONFIRM_WINDOW[0] <= e['confirm_end_m'] <= PAT_CONFIRM_WINDOW[1]:
            continue
        arr = arrs[e['session']]
        i = np.searchsorted(arr['utc'], e['confirmation_utc'])
        if i >= len(arr['utc']):
            continue
        entry = execution.tickround(arr['o'][i] + e['direction'] * TICK, TICK, e['direction'])
        sd, td = e['direction'] * (entry - e['invalidation_level']), e['direction'] * (e['measured_target'] - entry)
        if sd <= 0 or td <= 0:
            continue
        r = sim(arr, e['confirmation_utc'], e['direction'], sd, td)
        if r is not None:
            traded[e['pattern']].append({'session': e['session'], 'confirmation_utc': e['confirmation_utc'], 'direction': e['direction'],
                                         'stop_dist': sd, 'tgt_dist': td, 'net_r': r, 'first_detectable_utc': e['first_detectable_utc']})
    res, ps = {}, {}
    for k, p in enumerate(PATTERNS):
        tr = traded[p]
        actual = mean([t['net_r'] for t in tr])
        rng = random.Random(seed + k)
        means = []
        if tr:
            for _ in range(REPS):
                rs = []
                for t in tr:
                    arr = arrs[t['session']]
                    end = rng.choice(PAT_TWIN_ENDS)
                    idx = np.where(arr['m'] == end)[0]
                    if len(idx):
                        r = sim(arr, int(arr['utc'][idx[0]]), t['direction'], t['stop_dist'], t['tgt_dist'])
                        if r is not None:
                            rs.append(r)
                means.append(mean(rs) or 0.0)
            ps[p] = (1 + sum(m >= actual for m in means)) / (REPS + 1)
        res[p] = {'events_by_status': status.get(p, {}), 'traded': len(tr), 'mean_net_r': actual,
                  'long': mean([t['net_r'] for t in tr if t['direction'] == 1]), 'short': mean([t['net_r'] for t in tr if t['direction'] == -1]),
                  'n_long': sum(t['direction'] == 1 for t in tr), 'n_short': sum(t['direction'] == -1 for t in tr),
                  'win_rate': mean([t['net_r'] > 0 for t in tr]), 'random_median': statistics.median(means) if means else None,
                  'p': ps.get(p), 'trades': tr}
        print(f"T6 {p}: {len(tr)} traded, mean net R {actual}, p {ps.get(p)}", flush=True)
    for p, hp in holm(ps).items():
        res[p]['holm_p'] = hp
    for p in PATTERNS:
        r = res[p]
        r['verdict'] = ('INSUFFICIENT_EVIDENCE' if r['traded'] < 30 else
                        'PREDICTIVE_CANDIDATE' if (r['mean_net_r'] or 0) > 0 and r.get('holm_p', 1) < .05 else 'NOT_PREDICTIVE')
    return res


# ----------------------------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--plan', action='store_true')
    args = ap.parse_args()
    shas = {n: sha(spec_bytes(n)) for n in SPECS}
    if args.plan:
        print(json.dumps({'campaign': CAMPAIGN, 'spec_sha256': shas, **COMMON, 'trials': SPECS}, indent=1, default=str))
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    done = {n for n in SPECS if (OUT/n/'results.json').exists()}
    if done == set(SPECS):
        raise SystemExit('Campaign complete; never repeated.')
    regs = registry.read_registry()
    registered = {r.get('spec_sha256') for r in regs}
    for n in SPECS:
        if n in done:
            continue
        (OUT/n).mkdir(exist_ok=True)
        (OUT/n/'spec.json').write_bytes(spec_bytes(n))
        sid = SPECS[n].get('config', {}).get('id') or f"{SPECS[n].get('strategy', 'MNQ_CAUSAL_PATTERNS')}-{n}"
        if shas[n] in registered:
            exp = next(r.get('experiment_id') for r in regs if r.get('spec_sha256') == shas[n])
            now = datetime.now(timezone.utc).isoformat()
            registry.append_event({'event_id': sha(json.dumps({'event': 'resumed_after_incomplete', 'experiment_id': exp, 'at': now}).encode()),
                                   'event_type': 'experiment_resumed_after_incomplete', 'experiment_id': exp, 'strategy_id': sid,
                                   'spec_sha256': shas[n], 'campaign': CAMPAIGN, 'recorded_at': now, 'broker_execution_enabled': False,
                                   'note': 'Earlier attempt crashed before results (runner defect, commit 1d26769); same frozen spec, not a new trial.'})
        else:
            registry.register_experiment(hypothesis=f'{CAMPAIGN} {n}', strategy_id=sid, spec_sha256=shas[n],
                                         parameters={'kind': SPECS[n]['kind'], 'campaign': CAMPAIGN, 'spec': str((OUT/n/'spec.json').relative_to(ROOT)),
                                                     'owner_approval': 'owner message 2026-11-16: "approve the campaign, run it"'},
                                         instrument='MNQ', timeframe='5m signals on 1m replay', partition='MNQ development 2025-03-17..2026-01-02 (reused, disclosed)',
                                         status='REGISTERED_BEFORE_RUN', timestamp=datetime.now(timezone.utc).isoformat(),
                                         source='scripts/run_strategy_intel_campaign.py')
        SPECS[n]['_sid'] = sid
    print(f'Registered {len(SPECS) - len(done)} trials before opening price data.', flush=True)
    b = w.binding()
    if w.sha(ROOT/b['snapshot']) != b['sha256']:
        raise SystemExit('Snapshot hash mismatch')
    frame = pd.read_pickle(ROOT/b['snapshot'])
    info = {'evaluation_sessions': list(b['evaluation_sessions']), 'warmup_sessions': list(b['warmup_sessions']), 'roll_sessions': list(b['roll_sessions'])}
    data = engine.MinuteData(frame)
    seed = COMMON['seed_base']
    results = {}

    def save(n, res):
        res.update(trial=n, spec_sha256=shas[n], completed_at=datetime.now(timezone.utc).isoformat())
        w.write(OUT/n/'results.json', res)
        h = sha((OUT/n/'results.json').read_bytes())
        (OUT/n/'results.sha256').write_text(h)
        slim = {k: v for k, v in res.items() if not k.startswith(('ledger', 'decisions')) and k not in ('anatomy', 'mode_a_anatomy')}
        if n.startswith('T6'):
            slim = {p: {k: v for k, v in r.items() if k != 'trades'} for p, r in res.items() if p in PATTERNS}
        registry.record_spec_experiment_outcome(strategy_id=SPECS[n]['_sid'], spec_sha256=shas[n],
                                                outcome={'results_sha256': h, 'summary': json.loads(json.dumps(slim, default=str))},
                                                status=str(res.get('verdict', 'COMPLETED')), source=str((OUT/n).relative_to(ROOT)),
                                                recorded_at=datetime.now(timezone.utc).isoformat())
        print(f'{n} saved, verdict {res.get("verdict")}', flush=True)

    t0 = time.time()
    if 'T1_RESCORE_ORB15_V1_MODE_A' not in done:
        save('T1_RESCORE_ORB15_V1_MODE_A', t_rescore('T1', data, info, ORB15BreakRetest, ORB_CONFIG, ROOT/'reports/futures/claude_research/orb15_break_retest_v1/results.json'))
    if 'T2_RESCORE_MOMENTUM_V1_MODE_A' not in done:
        save('T2_RESCORE_MOMENTUM_V1_MODE_A', t_rescore('T2', data, info, IntradayMomentum, MOM_CONFIG, ROOT/'reports/futures/claude_research/intraday_momentum_mnq_v1/results.json'))
    orb = {}
    for n, key in (('T3_ORB_OWNER_A', 'A'), ('T4_ORB_OWNER_B', 'B'), ('T5_ORB_OWNER_C', 'C')):
        if n in done:
            orb[key] = json.loads((OUT/n/'results.json').read_text())
            continue
        orb[key] = t_orb(n, data, info, VARIANTS[key], seed + 10 * ord(key))
        if key != 'A':
            orb[key]['incremental_vs_A'] = incremental(orb[key], orb['A'], seed + 100 + ord(key))
        else:
            orb[key]['context_splits'] = context_splits(orb['A'], seed + 200)
        if key == 'C':
            comps = {'B': orb['B']['incremental_vs_A']['p'], 'C': orb['C']['incremental_vs_A']['p'],
                     **{f: orb['A']['context_splits'][f]['p'] for f in CONTEXT_SPLITS}}
            orb['C']['holm_8_incremental'] = holm(comps)
        save(n, orb[key])
        print(f'elapsed {time.time() - t0:.0f}s', flush=True)
    if 'T6_CAUSAL_PATTERNS_MNQ_5M' not in done:
        res = t_patterns(frame, info, seed + 600)
        res['verdict'] = 'SEE_PER_PATTERN'
        save('T6_CAUSAL_PATTERNS_MNQ_5M', res)
    print(f'Campaign finished in {time.time() - t0:.0f}s', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
