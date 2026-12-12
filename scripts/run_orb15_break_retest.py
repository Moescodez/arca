#!/usr/bin/env python3
"""MNQ_ORB15_BREAK_RETEST_OF_V1, structural baseline: preregister, then run on MNQ development data with benchmarks.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_orb15_break_retest.py --plan     # prints the frozen plan; opens no prices
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_orb15_break_retest.py            # registers, then runs (never repeats)

Everything below is fixed before any MNQ bar is read (see SPEC). Data: the admitted MNQ development binding
(research_workbench.binding(): 2025-03-17..2026-01-02, 179 evaluation sessions, roll sessions excluded). This window
has been reused by many earlier MNQ studies; results are discovery evidence on reused data, never validation. The
2026-H1 independent-validation window and every reserved window are not read.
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

import pandas as pd  # noqa: E402
from src.backtest import replay_engine as engine  # noqa: E402
from src.backtest import replay_resting_limit as resting  # noqa: E402
from src.backtest import research_execution as execution  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.backtest.orb15_break_retest import CONFIG, STRATEGY_ID, ORB15BreakRetest  # noqa: E402
from src.backtest.replay_engine import RegisteredRules, WINDOW  # noqa: E402
from src.research import admission_gates, experiment_registry as registry  # noqa: E402

OUT = ROOT/'reports/futures/claude_research/orb15_break_retest_v1'
REPS = 200            # admission gates v2: max(200, 50 x m) with m = 2 (N1, N2)
SEEDS = {'N1': 2026111601, 'N2': 2026111602}
RANDOM_BAR_ENDS = list(range(595, 691, 5))   # 09:55..11:30: the earliest a retest can complete, to the window end
SPEC = {
    'id': STRATEGY_ID, 'version': 1, 'variant': 'structural_baseline', 'order_flow': 'UNAVAILABLE (all ARCA futures data is 1-minute OHLCV)',
    'rules': 'src/backtest/orb15_break_retest.py module docstring (frozen 2026-11-16)',
    'config': CONFIG, 'instrument': 'MNQ', 'data': 'research_workbench.binding() MNQ development 2025-03-17..2026-01-02 (reused, disclosed)',
    'engine': 'replay_resting_limit_v2 (RestingLimitV2Engine), strategy_cls=ORB15BreakRetest',
    'costs': 'research_execution.PRODUCTS MNQ: tick 0.25, $2/pt, fee $1.22 round turn; slippage 1 tick (primary) and 3 ticks (stress)',
    'sizing_and_limits': 'engine frozen: risk cap min($250, 0.5% equity, ...), 2 trades/day, -$500 daily lock, EOD floor, 1% volume cap, flat 15:45',
    'benchmarks': {'N1': 'same sessions and signal count; random direction; random 5m bar end in 09:55-11:30; same stop distance in points',
                   'N2': 'as N1 but the strategy\'s own direction', 'replications': REPS, 'seeds': SEEDS,
                   'p_value': '(1 + replications with net >= actual) / (replications + 1), Holm across N1 and N2'},
    'splits': ['long vs short', 'calendar month', 'opening-range width above vs below the median of the prior 20 sessions (causal)'],
    'qualification': 'src/research/admission_gates.qualification (gates v2 defaults; no exceptions)',
    'verdict_rule': ('INSUFFICIENT_EVIDENCE if fewer than 30 trades. REJECTED if primary net <= 0, or Holm p >= 0.05 against N1. '
                     'SUPPORTED_CANDIDATE only if qualification passes AND Holm p < 0.05 against both N1 and N2. Otherwise '
                     'INSUFFICIENT_EVIDENCE. A supported candidate earns only a validation proposal; never live trading.'),
    'prior_evidence': ('No ORB/retest trial in the registry has passed. Closest prior: trade_first A3 on MNQ (6-bar retest, opposite-'
                       'boundary stop), 31 trades, -$1,551. This spec differs in stop, invalidation and window.'),
}


class Scheduled(RegisteredRules):
    """Benchmark entries: at scheduled (session, bar end minute) a signal with a given direction and stop distance."""
    schedule: dict = {}

    def _on_entry_bar(self, r, emit):
        self.previous = r
        item = self.schedule.get((r.session, r.end_minute))
        if r.session not in self.evaluation or item is None or not WINDOW[0] <= r.end_minute <= WINDOW[1]:
            return None
        d, dist = item
        stop = execution.tickround(r.close - d * dist, self.tick, -d)
        return {'config': self.config['id'], 'session': r.session, 'contract': r.contract, 'signal_time': r.iso_end, 'direction': d,
                'signal_close': float(r.close), 'stop': stop, 'limit': float(r.close) + d * self.tick, 'prior5_volume': float(r.volume),
                'htf_aligned': True, 'signal_eligible': True, 'reason': 'ELIGIBLE', 'setup': 'RANDOM', 'volatility_regime': 'UNCLASSIFIED', 'atr': 0.}


def rows_for_anatomy(trades):
    out = []
    for t in trades:
        risk = abs(t['entry'] - t['initial_stop']) * 2.0 * t['quantity']
        reason = t['exit_reason']
        out.append({'session': t['session'], 'entry_ms': t['entry_time'], 'gross': t['gross_pnl'], 'fees': t['fees'], 'net': t['net_pnl'],
                    'risk': risk, 'own_r': t['net_r'], 'prior5': None, 'dir': t['direction'],
                    'exit': 'stop' if 'STOP' in reason else 'target' if 'TARGET' in reason else 'flat' if 'FLAT' in reason else 'other:' + reason})
    return out


def run_engine(data, info, slip, strategy_cls, config):
    e = resting.RestingLimitV2Engine(data, config, info, product='MNQ', slip=slip, strategy_cls=strategy_cls)
    e.run()
    return e


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--plan', action='store_true')
    args = ap.parse_args()
    spec_bytes = json.dumps(SPEC, sort_keys=True, indent=1).encode()
    spec_sha = hashlib.sha256(spec_bytes).hexdigest()
    if args.plan:
        print(json.dumps({'spec_sha256': spec_sha, **SPEC}, indent=1)); return 0
    if (OUT/'results.json').exists():
        raise SystemExit('Results exist; a completed plan is never repeated.')
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/'spec.json').write_bytes(spec_bytes)
    info = w.binding()
    registry.register_experiment(hypothesis='A 15-minute opening-range breakout followed by a held retest of the broken boundary within 6 bars '
                                            'predicts continuation on MNQ (structural baseline, no order flow).',
                                 strategy_id=STRATEGY_ID, spec_sha256=spec_sha,
                                 parameters={'kind': 'formal_trading_rule', 'campaign': 'ARCA-AUTONOMOUS-20261116', 'spec': str((OUT/'spec.json').relative_to(ROOT)),
                                             'benchmarks': SPEC['benchmarks'], 'verdict_rule': SPEC['verdict_rule']},
                                 instrument='MNQ', timeframe='5m signals on 1m replay', partition='MNQ development 2025-03-17..2026-01-02 (reused, disclosed)',
                                 status='REGISTERED_BEFORE_RUN', timestamp=datetime.now(timezone.utc).isoformat(), source='scripts/run_orb15_break_retest.py')
    print(f'Registered {STRATEGY_ID} (spec {spec_sha[:12]}) before opening price data.', flush=True)
    frame = pd.read_pickle(ROOT/info['snapshot'])
    if w.sha(ROOT/info['snapshot']) != info['sha256']:
        raise SystemExit('Snapshot hash mismatch')
    data = engine.MinuteData(frame)
    run_info = {'evaluation_sessions': list(info['evaluation_sessions']), 'warmup_sessions': list(info['warmup_sessions']),
                'roll_sessions': list(info['roll_sessions'])}
    results = {'spec_sha256': spec_sha, 'started_at': time.time(), 'arms': {}}
    primary = run_engine(data, run_info, 1, ORB15BreakRetest, CONFIG)
    stress = run_engine(data, run_info, 3, ORB15BreakRetest, CONFIG)
    for name, e in (('primary_slip1', primary), ('stress_slip3', stress)):
        rows = rows_for_anatomy(e.trades)
        results['arms'][name] = {'trades': len(e.trades), 'decisions': len(e.decisions),
                                 'dispositions': pd.Series([d['disposition'] for d in e.decisions]).value_counts().to_dict(),
                                 'metrics': __import__('edge_anatomy').metrics(rows) if len(rows) >= 2 else None, 'ledger': e.trades}
        print(f"{name}: {len(e.trades)} trades, net {sum(t['net_pnl'] for t in e.trades):.2f}", flush=True)
    # benchmarks: one random twin per executed primary trade, same session, same stop distance (points)
    actual = primary.trades
    actual_net = sum(t['net_pnl'] for t in actual)
    nulls = {}
    for null, seed in SEEDS.items():
        rng = random.Random(seed)
        nets = []
        for rep in range(REPS):
            sched = {}
            for t in actual:
                dist = abs(t['entry'] - t['initial_stop'])
                d = rng.choice((1, -1)) if null == 'N1' else t['direction']
                for _ in range(50):
                    end = rng.choice(RANDOM_BAR_ENDS)
                    if (t['session'], end) not in sched:
                        break
                sched[(t['session'], end)] = (d, dist)
            cls = type('Sched', (Scheduled,), {'schedule': sched})
            e = run_engine(data, run_info, 1, cls, dict(CONFIG, id=f'{STRATEGY_ID}-{null}-{rep}'))
            nets.append(sum(t['net_pnl'] for t in e.trades))
        p = (1 + sum(n >= actual_net for n in nets)) / (REPS + 1)
        nulls[null] = {'p': p, 'median_net': statistics.median(nets), 'p05': sorted(nets)[int(.05 * REPS)], 'p95': sorted(nets)[int(.95 * REPS) - 1],
                       'actual_net': actual_net}
        print(f"{null}: p {p:.4f}, random median net {statistics.median(nets):.2f}", flush=True)
    ps = sorted(nulls.items(), key=lambda kv: kv[1]['p'])
    for i, (k, v) in enumerate(ps):
        v['holm_p'] = min(1.0, max(v2['p'] * (len(ps) - j) for j, (k2, v2) in enumerate(ps[:i + 1])))
    results['benchmarks'] = nulls
    # splits (primary arm)
    tr = pd.DataFrame(actual)
    splits = {}
    if len(tr):
        splits['by_side'] = tr.groupby('direction').agg(trades=('net_pnl', 'size'), net=('net_pnl', 'sum'), mean_r=('net_r', 'mean')).round(4).to_dict('index')
        splits['by_month'] = tr.assign(m=tr.session.str[:7]).groupby('m').agg(trades=('net_pnl', 'size'), net=('net_pnl', 'sum')).round(2).to_dict('index')
        sigs = {d['session'] + d['signal_time']: d for d in primary.decisions}
        widths = {}
        for s, g in frame.assign(et=frame.bar_start_et).groupby('session_end_date'):
            m = g.et.dt.hour * 60 + g.et.dt.minute
            o = g[(m >= 570) & (m < 585)]
            if len(o) == 15:
                widths[str(s)] = float(o.high.max() - o.low.min())
        days = sorted(widths)
        regime = {}
        for i, s in enumerate(days):
            prior = [widths[x] for x in days[max(0, i - 20):i]]
            if len(prior) == 20:
                regime[s] = 'wide' if widths[s] > statistics.median(prior) else 'narrow'
        tr['regime'] = tr.session.map(regime).fillna('warmup')
        splits['by_or_width_regime'] = tr.groupby('regime').agg(trades=('net_pnl', 'size'), net=('net_pnl', 'sum'), mean_r=('net_r', 'mean')).round(4).to_dict('index')
    results['splits'] = splits
    pm = results['arms']['primary_slip1']['metrics']
    sm = results['arms']['stress_slip3']['metrics']
    shares = [d['planned_quantity'] / d['prior5_volume'] for d in primary.decisions
              if d.get('disposition') == 'ORDER_SUBMITTED' and d.get('prior5_volume')]
    capacity = {'stress_net_r': sm['mean_net_r'] if sm else None, 'volume_share': statistics.median(shares) if shares else None}
    results['capacity'] = capacity
    qual = admission_gates.qualification(pm, stress_net_r=sm['mean_net_r'] if sm else None, account_limit_usd=2000,
                                         capacity=capacity) if pm else None
    results['qualification'] = qual
    n = len(actual)
    if n < 30:
        verdict = 'INSUFFICIENT_EVIDENCE'
    elif actual_net <= 0 or nulls['N1']['holm_p'] >= .05:
        verdict = 'REJECTED'
    elif qual and qual.get('passed') and nulls['N1']['holm_p'] < .05 and nulls['N2']['holm_p'] < .05:
        verdict = 'SUPPORTED_CANDIDATE'
    else:
        verdict = 'INSUFFICIENT_EVIDENCE'
    results['verdict'] = verdict
    results['completed_at'] = time.time()
    w.write(OUT/'results.json', results)
    sha = hashlib.sha256((OUT/'results.json').read_bytes()).hexdigest()
    (OUT/'results.sha256').write_text(sha)
    registry.record_spec_experiment_outcome(strategy_id=STRATEGY_ID, spec_sha256=spec_sha,
        outcome={'results_sha256': sha, 'verdict': verdict, 'trades': n, 'net_usd': round(actual_net, 2),
                 'stress_net_usd': round(sum(t['net_pnl'] for t in stress.trades), 2),
                 'mean_net_r': pm['mean_net_r'] if pm else None, 'holm_p': {k: v['holm_p'] for k, v in nulls.items()}},
        status=verdict, source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({'verdict': verdict, 'trades': n, 'net': round(actual_net, 2), 'holm': {k: v['holm_p'] for k, v in nulls.items()},
                      'qualification_passed': qual.get('passed') if qual else None}), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
