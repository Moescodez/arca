#!/usr/bin/env python3
"""C1 forward expected-vs-observed monitor (M6, owner approved 2026-11-17). Read-only; descriptive only.

    .venv/bin/python scripts/paper/c1_expectation_monitor.py [--folder DIR]

Reads the active forward group's run reports and journals (default reports/paper/forward/TF-PAPER-MNQ-C1-v2) and
compares what is observed with the development base of the forward execution model (docs/research/c1_forward/
REPRODUCTION.md, full v2: 199 sessions, 110 trades, +$3,728.86 at 1 tick, +$2,958.08 at 3 ticks, PF 1.386 / 1.291):
- trade rate per evaluation session against 110/199, with a Poisson 95% band for the observed session count;
- net per trade against the base, with a z-score from the observed spread;
- profit factor, mean R, and the random control arm alongside.
It never changes the engine, the protocol or any journal, never feeds the frozen verdict (forward_stats does that),
and writes only reports/research/c1_expectation_monitor_v1/. With no journal yet it reports 'nothing to compare'.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

OUT = ROOT/'reports/research/c1_expectation_monitor_v1'
BASE = {'sessions': 199, 'trades': 110, 'net_1tick': 3728.86, 'net_3tick': 2958.08, 'pf_1tick': 1.386, 'pf_3tick': 1.291,
        'source': 'docs/research/c1_forward/REPRODUCTION.md section 4, full v2'}
RUNS = ('c1_s1', 'c1_s3', 'control_s1')


def label(reward):
    from src.paper_execution.runner import reward_label
    return reward_label(reward)


def eval_sessions(journal):
    roles = {}
    for line in journal.read_text().splitlines():
        e = json.loads(line).get('event', {})
        if e.get('type') == 'SESSION':
            roles[e['session']] = e.get('role')
    return sorted(d for d, r in roles.items() if r == 'EVALUATION')


def arm_view(trades, sessions, base_net=None):
    nets = [t['net_cents'] / 100 for t in trades]
    rs = [t.get('r_multiple_float') for t in trades if t.get('r_multiple_float') is not None]
    n, s = len(nets), len(sessions)
    lam = BASE['trades'] / BASE['sessions'] * s
    out = {'sessions': s, 'trades': n, 'trades_per_session': n / s if s else None, 'expected_trades': lam,
           'expected_band_95': [max(0.0, lam - 1.96 * math.sqrt(lam)), lam + 1.96 * math.sqrt(lam)] if lam else None,
           'net_usd': sum(nets), 'net_per_trade': sum(nets) / n if n else None, 'mean_r': sum(rs) / len(rs) if rs else None}
    gw, gl = sum(x for x in nets if x > 0), -sum(x for x in nets if x < 0)
    out['profit_factor'] = gw / gl if gl > 0 else None
    out['trade_rate_flag'] = bool(out['expected_band_95'] and not (out['expected_band_95'][0] <= n <= out['expected_band_95'][1]))
    if base_net is not None and n >= 2:
        m = sum(nets) / n
        sd = math.sqrt(sum((x - m) ** 2 for x in nets) / (n - 1))
        out['base_net_per_trade'] = base_net / BASE['trades']
        out['z_vs_base'] = (m - out['base_net_per_trade']) / (sd / math.sqrt(n)) if sd > 0 else None
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--folder')
    a = ap.parse_args()
    if a.folder:
        folder = Path(a.folder)
    else:
        from src.paper_execution import forward_versions
        folder = forward_versions.folder()
    res = {'kind': 'READ_ONLY_FORWARD_MONITOR_DESCRIPTIVE', 'folder': str(folder), 'base': BASE, 'runs': {},
           'generated_at': datetime.now(timezone.utc).isoformat()}
    base_for = {'c1_s1': BASE['net_1tick'], 'c1_s3': BASE['net_3tick'], 'control_s1': None}
    primary = label(Fraction(2))
    for run in RUNS:
        rep, jr = folder/run/'report.json', folder/run/'journal.jsonl'
        if not (rep.exists() and jr.exists()):
            continue
        report = json.loads(rep.read_text())
        sess = eval_sessions(jr)
        arms = {}
        for key, arm in report.get('arms', {}).items():
            lab = key.split(':', 1)[-1]
            arms[lab] = arm_view(arm.get('trades', []), sess, base_for[run] if lab == primary else None)
        res['runs'][run] = {'evaluation_sessions': len(sess), 'first': sess[0] if sess else None, 'last': sess[-1] if sess else None, 'arms': arms}
    res['status'] = 'NOTHING_TO_COMPARE' if not res['runs'] else 'COMPARED'
    out = (folder/'_expectation_monitor') if a.folder else OUT      # a test folder never overwrites the real output
    out.mkdir(parents=True, exist_ok=True)
    (out/'monitor.json').write_text(json.dumps(res, indent=1, default=str))
    if res['status'] == 'NOTHING_TO_COMPARE':
        print('Nothing to compare: no forward journal yet (the first evaluation session is expected 2026-11-23).')
        return 0
    lines = ['# C1 forward: expected vs observed (descriptive; never part of the verdict)', '',
             f"Base: {BASE['source']}: {BASE['trades']} trades / {BASE['sessions']} sessions, +${BASE['net_1tick']:,.2f} (1 tick), +${BASE['net_3tick']:,.2f} (3 ticks).", '',
             '| Run | Arm | Eval sessions | Trades (expected, 95% band) | Net | Net/trade (base) | z vs base | PF | Mean R |', '|---|---|---|---|---|---|---|---|---|']
    for run, v in res['runs'].items():
        for lab, x in v['arms'].items():
            band = x['expected_band_95']
            lines.append(f"| {run} | {lab} | {x['sessions']} | {x['trades']} ({x['expected_trades']:.1f}, {band[0]:.1f}–{band[1]:.1f}){' ⚠' if x['trade_rate_flag'] else ''} | "
                         f"{x['net_usd']:+.2f} | {'' if x['net_per_trade'] is None else f'{x['net_per_trade']:+.2f}'}{'' if x.get('base_net_per_trade') is None else f' ({x['base_net_per_trade']:+.2f})'} | "
                         f"{'' if x.get('z_vs_base') is None else f'{x['z_vs_base']:+.2f}'} | {'' if x['profit_factor'] is None else f'{x['profit_factor']:.2f}'} | {'' if x['mean_r'] is None else f'{x['mean_r']:+.3f}'} |")
    (out/'MONITOR.md').write_text('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
