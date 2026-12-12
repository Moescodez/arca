"""Alpha attribution and benchmark-coverage check for saved study results (M1-M2, owner approved 2026-11-17).

Read-only arithmetic on trade records that a study already produced; no prices are loaded and no trial is run.
Plan: docs/research/ALPHA_RESEARCH_FACTORY_PLAN_2026-11-17.md.

For one trial it reports, side by side (these are separate comparisons, not an additive decomposition):
- net and gross mean R, and the cost share (gross - net);
- the random-timing baseline: twins with the same direction and exits. `increment_fair` = mean R of all trades minus
  mean R of all completed twins; `increment_paired` = mean (R - twin R) over trades whose twin completed;
- coverage: trades without a completed twin and their mean R. BIAS_SUSPECT when coverage < 100% and the paired
  trades' mean exceeds the unpaired trades' mean by more than one standard error of the unpaired mean (standard
  deviation of all trades / sqrt(unpaired n)): the benchmark is then missing the strategy's worse cases and the paired
  increment is flattered. INCOMPLETE when coverage < 100% without that pattern; COMPLETE otherwise;
- a direction-only baseline where the study recorded market drift (direction x the market's average change over the
  same holding days, in R);
- by side and exit mix.
"""
from __future__ import annotations

import math
from collections import Counter


def _mean(x):
    return sum(x) / len(x) if x else None


def _sd(x):
    if len(x) < 2:
        return None
    m = _mean(x)
    return math.sqrt(sum((v - m) ** 2 for v in x) / (len(x) - 1))


def attribute(trades, twins, *, cost_r=None, drift_r=None):
    """trades: dicts with R (net), d (+1/-1), key (twin key or None), reason.
    twins: {key: twin net R} for completed twins only.
    cost_r: optional function trade -> cost in R (so gross R = R + cost_r(trade)).
    drift_r: optional function trade -> direction-only R for the same holding period (or None)."""
    R = [t['R'] for t in trades]
    n = len(R)
    out = {'n': n, 'mean_r': _mean(R), 'sd_r': _sd(R)}
    if cost_r is not None and trades:
        gross = [t['R'] + cost_r(t) for t in trades]
        out['gross_mean_r'] = _mean(gross)
        out['cost_share_r'] = out['gross_mean_r'] - out['mean_r']
    paired = [t for t in trades if t.get('key') in twins]
    unpaired = [t for t in trades if t.get('key') not in twins]
    tw = [twins[t['key']] for t in paired]
    pm, um = _mean([t['R'] for t in paired]), _mean([t['R'] for t in unpaired])
    out['twins'] = {'paired_n': len(paired), 'coverage': len(paired) / n if n else None,
                    'paired_strategy_mean_r': pm, 'twin_mean_r': _mean(tw),
                    'increment_paired': _mean([t['R'] - twins[t['key']] for t in paired]),
                    'increment_fair': (out['mean_r'] - _mean(tw)) if paired else None,
                    'unpaired_n': len(unpaired), 'unpaired_mean_r': um}
    status = 'NO_TWINS' if not paired else 'COMPLETE'
    if paired and unpaired:
        se = (out['sd_r'] or 0) / math.sqrt(len(unpaired)) if out['sd_r'] else None
        out['twins']['unpaired_se'] = se
        status = 'BIAS_SUSPECT' if se is not None and pm - um > se else 'INCOMPLETE'
    out['twins']['status'] = status
    if drift_r is not None:
        dr = [v for v in (drift_r(t) for t in trades) if v is not None]
        out['direction_only'] = {'n': len(dr), 'mean_r': _mean(dr)}
    out['by_side'] = {}
    for d in (1, -1):
        s = [t for t in trades if t['d'] == d]
        sp = [t for t in s if t.get('key') in twins]
        out['by_side'][str(d)] = {'n': len(s), 'mean_r': _mean([t['R'] for t in s]),
                                  'paired_n': len(sp), 'twin_mean_r': _mean([twins[t['key']] for t in sp])}
    out['exits'] = dict(Counter(t.get('reason') for t in trades))
    return out
