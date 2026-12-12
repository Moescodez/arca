#!/usr/bin/env python3
"""Code competency harness for the capability audit (2026-11-18). Read-only; synthetic data only; no market data, registry
writes, trials or network.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/capability_audit/competency_harness.py [--out FILE]

Each check compares ARCA code with an answer computed independently here from the published definition (TradingView/Pine
documentation for indicators, textbook formulas for statistics) or from a scenario whose truth is fixed by construction.
Causality is tested by prefix invariance: a detector run on data truncated at time t must emit exactly the same outputs up
to t as when run on the full history.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts/research'))
RESULTS = []


def record(discipline, check, status, detail, **data):
    RESULTS.append({'discipline': discipline, 'check': check, 'status': status, 'detail': detail, **data})


def synthetic_bars(n=600, seed=7, start='2025-03-03 14:30', freq='5min'):
    rng = np.random.default_rng(seed)
    close = 20000 + np.cumsum(rng.normal(0, 6, n))
    open_ = np.r_[close[0], close[:-1]] + rng.normal(0, 1.5, n)
    high = np.maximum(open_, close) + rng.gamma(2, 2, n)
    low = np.minimum(open_, close) - rng.gamma(2, 2, n)
    vol = rng.integers(200, 2000, n).astype(float)
    idx = pd.date_range(start, periods=n, freq=freq, tz='UTC')
    return pd.DataFrame({'open': open_, 'high': high, 'low': low, 'close': close, 'volume': vol}, index=idx)


# ------------------------------------------------------------------ independent references (definitions, not ARCA code)
def ref_rma(x, n):
    """Pine ta.rma: first value = SMA of the first n values, then alpha = 1/n."""
    x = np.asarray(x, float)
    out = np.full(len(x), np.nan)
    first = n - 1
    out[first] = x[:n].mean()
    for i in range(first + 1, len(x)):
        out[i] = (out[i - 1] * (n - 1) + x[i]) / n
    return out


def ref_rsi(close, n=14):
    d = np.diff(np.asarray(close, float))
    g, l = np.clip(d, 0, None), np.clip(-d, 0, None)
    ag, al = ref_rma(g, n), ref_rma(l, n)
    rsi = 100 - 100 / (1 + ag / al)
    return np.r_[np.nan, rsi]


def ref_ema(x, n):
    """Pine ta.ema: seeded with the SMA of the first n values, alpha = 2/(n+1)."""
    x = np.asarray(x, float)
    out = np.full(len(x), np.nan)
    a = 2 / (n + 1)
    out[n - 1] = x[:n].mean()
    for i in range(n, len(x)):
        out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out


def ref_atr(h, l, c, n=14):
    """Pine ta.atr: RMA of true range; TR[0] = high - low."""
    h, l, c = (np.asarray(v, float) for v in (h, l, c))
    tr = np.r_[h[0] - l[0], np.maximum(h[1:] - l[1:], np.maximum(abs(h[1:] - c[:-1]), abs(l[1:] - c[:-1])))]
    return ref_rma(tr, n)


def ref_holm(ps):
    items = sorted(ps.items(), key=lambda kv: kv[1])
    m, run, out = len(items), 0.0, {}
    for i, (k, p) in enumerate(items):
        run = max(run, min(1.0, (m - i) * p))
        out[k] = run
    return out


# ------------------------------------------------------------------ technical analysis: indicators
def check_indicators():
    from src.research import tradingview_reproducible_indicators as tv
    f = synthetic_bars()
    c = f.close.to_numpy()
    ref = ref_rsi(c)
    arca = tv.wilder_rsi(f.close).to_numpy()
    err = np.nanmax(abs(arca - ref))
    record('TA', 'RSI (tradingview_reproducible_indicators.wilder_rsi) vs Pine definition', 'PASS' if err < 1e-9 else 'FAIL',
           f'max abs difference {err:.2e} over {len(c)} bars')
    # duplicates labelled RSI elsewhere
    dups = {}
    from src.research import chart_indicators, ticker_orchestrator, arca_options_scan
    full = chart_indicators._rsi(c)
    dups['chart_indicators._rsi (ewm seeded at first bar)'] = {k: float(full[k] - ref[k]) for k in (20, 50, 200)}
    dups['ticker_orchestrator._rsi (simple 14-bar mean: Cutler RSI)'] = {k: float(ticker_orchestrator._rsi(c[:k + 1]) - ref[k]) for k in (20, 50, 200)}
    dups['arca_options_scan._rsi (ewm seeded at first bar)'] = {k: float(arca_options_scan._rsi(pd.Series(c[:k + 1])) - ref[k]) for k in (20, 50, 200)}
    worst = max(abs(v) for d in dups.values() for v in d.values())
    record('TA', 'RSI duplicates vs Pine definition (difference in RSI points at bars 20 / 50 / 200)',
           'INCONSISTENT' if worst > 0.5 else 'CONSISTENT', f'{len(dups)} other implementations; worst gap {worst:.2f} RSI points',
           gaps={k: {str(b): round(v, 3) for b, v in d.items()} for k, d in dups.items()})
    # ATR
    h, l = f.high.to_numpy(), f.low.to_numpy()
    ra = ref_atr(h, l, c)
    from src.research import weekly_expectancy
    span = range(60, 600)
    co = chart_indicators._atr(h, l, c)
    series = {'chart_indicators._atr (SMA of TR)': [co[i] for i in span],
              'ticker_orchestrator._atr (SMA of last 14 TR)': [ticker_orchestrator._atr(h[:i + 1], l[:i + 1], c[:i + 1]) for i in span],
              'weekly_expectancy._atr_from_df (SMA of last 14 TR)': [weekly_expectancy._atr_from_df(
                  pd.DataFrame({'High': h[:i + 1], 'Low': l[:i + 1], 'Close': c[:i + 1]})) for i in span]}
    rel = {k: round(float(np.max(np.abs(np.array(v, float) - ra[60:600]) / ra[60:600])) * 100, 2) for k, v in series.items()}
    record('TA', 'ATR implementations vs Pine ta.atr (Wilder RMA): worst % difference over bars 60-599',
           'INCONSISTENT' if max(rel.values()) > 2 else 'CONSISTENT',
           'all three use a simple mean of true range, not Wilder smoothing', max_pct_diff=rel)
    # EMA: pandas ewm(adjust=False) seeds at the first value; Pine seeds with an SMA
    from src.research import chart_indicators as ci
    e20, e200 = ci._ema(c, 20), ci._ema(c, 200)
    r20, r200 = ref_ema(c, 20), ref_ema(c, 200)
    gap = {'EMA20 at bar 25': float(e20[25] - r20[25]), 'EMA20 at bar 120': float(e20[120] - r20[120]),
           'EMA200 at bar 210': float(e200[210] - r200[210]), 'EMA200 at bar 590': float(e200[590] - r200[590])}
    record('TA', 'EMA (pandas ewm, adjust=False) vs Pine ta.ema seeding, in index points',
           'SEED_DIFFERENCE' if abs(gap['EMA200 at bar 210']) > 0.5 else 'CONSISTENT',
           'differences decay with history; EMA200 needs several hundred bars of warm-up to agree',
           gap={k: round(v, 3) for k, v in gap.items()})


def check_vwap_and_rvol():
    from src.research import tradingview_reproducible_indicators as tv
    f = synthetic_bars(n=24, freq='1h', start='2025-03-03 20:00')            # crosses UTC midnight inside one futures session
    tp = (f.high + f.low + f.close) / 3
    session = pd.Series(np.where(f.index < pd.Timestamp('2025-03-03 22:00', tz='UTC'), 'S1', 'S2'), index=f.index)
    ref = (tp * f.volume).groupby(session).cumsum() / f.volume.groupby(session).cumsum()
    got = tv.session_vwap(f, session)
    err = float((got - ref).abs().max())
    record('TA', 'session_vwap with an explicit session key vs definition', 'PASS' if err < 1e-9 else 'FAIL', f'max abs difference {err:.2e}')
    default = tv.session_vwap(f)                                              # default key = calendar date of the index
    resets = int((default.diff().abs() > 0).sum())
    wrong = float((default - ref).abs().max())
    record('TA', 'session_vwap default key on a futures session spanning UTC midnight (adversarial)',
           'CALLER_MUST_SUPPLY_KEY' if wrong > 1e-6 else 'PASS',
           f'the default resets at the calendar date, not the session boundary: max error {wrong:.2f} points; '
           f'research callers must pass a session key', resets=resets)
    # relative volume by clock: value and causality
    g = synthetic_bars(n=78 * 30, freq='5min', start='2025-01-02 14:30')
    sess = pd.Series(np.repeat(np.arange(30), 78), index=g.index).astype(str)
    clock = pd.Series(np.tile(np.arange(78), 30), index=g.index)
    rv = tv.relative_volume_by_clock(g, sess, clock, lookback_sessions=20)
    i = 78 * 25 + 10
    manual = g.volume.iloc[i] / np.median([g.volume.iloc[78 * s + 10] for s in range(5, 25)])
    trunc = tv.relative_volume_by_clock(g.iloc[:i + 1], sess.iloc[:i + 1], clock.iloc[:i + 1], 20)
    same = bool(np.allclose(trunc.to_numpy(), rv.iloc[:i + 1].to_numpy(), equal_nan=True))
    record('TA', 'relative_volume_by_clock: value vs manual median of prior 20 sessions; prefix invariance',
           'PASS' if abs(rv.iloc[i] - manual) < 1e-9 and same else 'FAIL', f'value error {abs(rv.iloc[i] - manual):.2e}; prefix-invariant {same}')


# ------------------------------------------------------------------ technical analysis: causality of structure detectors
def prefix_invariance(name, fn, frame, cut, compare):
    full, part = fn(frame), fn(frame.iloc[:cut])
    ok, detail = compare(full, part, frame.index[cut - 1])
    record('TA', f'causality (prefix invariance) of {name}', 'PASS' if ok else 'FAIL_USES_FUTURE_DATA', detail)


def check_causality():
    from src.research import tradingview_reproducible_indicators as tv
    f = synthetic_bars()

    def zones_cmp(full, part, t_end):
        a = full[full.confirmed_time <= t_end].reset_index(drop=True)
        b = part.reset_index(drop=True)
        return a.equals(b), f'{len(a)} confirmed zones up to the cut; identical {a.equals(b)}'
    prefix_invariance('confirmed_pivot_zones', tv.confirmed_pivot_zones, f, 300, zones_cmp)

    def div_cmp(full, part, t_end):
        a, b = full.loc[:t_end, ['bullish', 'bearish']], part[['bullish', 'bearish']]
        return a.equals(b), f'{int(a.values.sum())} divergence signals up to the cut; identical {a.equals(b)}'
    prefix_invariance('confirmed_rsi_divergence', tv.confirmed_rsi_divergence, f, 300, div_cmp)

    from src.research import pattern_detection_rules as pdr
    h, l = f.high.to_numpy(), f.low.to_numpy()
    cut = 300
    pf, tf_ = pdr._pivots(h, l)
    pp, tp_ = pdr._pivots(h[:cut], l[:cut])
    # A causal pivot detector may only report pivots it could confirm before the cut; compare those reported in the prefix.
    early_full = sorted(set(pf[pf < cut - 3]) | set(tf_[tf_ < cut - 3]))
    early_part = sorted(set(pp[pp < cut - 3]) | set(tp_[tp_ < cut - 3]))
    ok = early_full == early_part
    record('TA', 'causality (prefix invariance) of pattern_detection_rules._pivots (equity app; scipy find_peaks)',
           'PASS' if ok else 'FAIL_USES_FUTURE_DATA',
           f'pivots before bar {cut - 3}: full history {len(early_full)}, truncated {len(early_part)}; '
           'prominence threshold uses the std of the whole series, and peaks need no right-hand confirmation delay')


# ------------------------------------------------------------------ technical analysis: signal semantics (scenarios fixed by construction)
def check_signal_semantics():
    from src.backtest import research_signals as rs

    def frame_for(rows, day='2025-03-04'):
        base = pd.Timestamp(f'{day} 09:45', tz='America/New_York')
        out = []
        for i, r in enumerate(rows):
            t = base + pd.Timedelta(minutes=5 * (i + 1))
            out.append({'session_end_date': day, 'bar_end_et': t, 'bar_end_utc': t.tz_convert('UTC'), 'selected_contract': 'NQH5',
                        'volume': 100.0, 'trend': r.get('trend', 1), 'structure_long': True, 'structure_short': True,
                        'support': 100.0, 'resistance': 120.0, 'ema20': 110.0, **{k: r[k] for k in ('open', 'high', 'low', 'close')}})
        return pd.DataFrame(out)

    def minute_for(day='2025-03-04', hi=118.0, lo=102.0):
        t = pd.date_range(f'{day} 09:31', periods=15, freq='1min', tz='America/New_York')
        return pd.DataFrame({'session_end_date': day, 'high': hi, 'low': lo, 'open': 110.0, 'close': 110.0}, index=t)

    info = {'evaluation_sessions': {'2025-03-04'}}
    reclaim = {'family': 'STRUCTURE_RECLAIM', 'id': 'T'}
    filler = [{'open': 110, 'high': 111, 'low': 109, 'close': 110}] * 2
    cases = {
        'sweep below support then close back above (reclaim): long': (filler + [{'open': 100.5, 'high': 101.5, 'low': 99.0, 'close': 101.0}], 1),
        'break below support and close below (breakdown): no long': (filler + [{'open': 100.5, 'high': 101.0, 'low': 98.0, 'close': 99.0}], 0),
        'sweep and reclaim against the higher-timeframe trend: no signal': (filler + [{'open': 100.5, 'high': 101.5, 'low': 99.0, 'close': 101.0, 'trend': -1}], 0),
        'reclaim close inside one tick of support: no signal': (filler + [{'open': 99.9, 'high': 100.6, 'low': 99.0, 'close': 100.1}], 0),
    }
    wrong = []
    for name, (rows, want) in cases.items():
        got = rs.signals(reclaim, minute_for(), frame_for(rows), info)
        d = got[-1]['direction'] if got else 0
        if d != want:
            wrong.append(f'{name}: got {d}, expected {want}')
    record('TA', 'sweep-and-reclaim vs breakdown vs counter-trend (research_signals v2, STRUCTURE_RECLAIM)',
           'PASS' if not wrong else 'FAIL', f'{len(cases) - len(wrong)}/{len(cases)} scenarios correct' + ('; ' + '; '.join(wrong) if wrong else ''))
    retest = {'family': 'OR_RETEST', 'id': 'T'}
    up = [{'open': 117, 'high': 118.5, 'low': 116.5, 'close': 118.0}, {'open': 118, 'high': 119.5, 'low': 117.8, 'close': 119.0}]
    sc = {'breakout above the opening-range high, then retest that closes back above: long': (
              up + [{'open': 118.2, 'high': 119.2, 'low': 117.9, 'close': 118.6}], 1),   # retest bar must close up (bullish)
          'breakout, then a failed breakout closing back below the range low: no long': (
              up + [{'open': 118, 'high': 118.2, 'low': 101.0, 'close': 101.5}, {'open': 101.5, 'high': 118.3, 'low': 101.4, 'close': 118.4}], 0),
          'touch of the opening-range high without a prior close-through breakout: no signal': (
              [{'open': 116, 'high': 118.2, 'low': 115.9, 'close': 117.6}, {'open': 117.5, 'high': 118.1, 'low': 117.4, 'close': 117.9}], 0)}
    wrong = []
    for name, (rows, want) in sc.items():
        got = rs.signals(retest, minute_for(), frame_for(filler[:1] + rows), info)
        d = got[-1]['direction'] if got else 0
        if d != want:
            wrong.append(f'{name}: got {d}, expected {want}')
    record('TA', 'opening-range breakout-retest vs failed breakout vs mere touch (research_signals v2, OR_RETEST)',
           'PASS' if not wrong else 'FAIL', f'{len(sc) - len(wrong)}/{len(sc)} scenarios correct' + ('; ' + '; '.join(wrong) if wrong else ''))


# ------------------------------------------------------------------ statistics
def check_statistics():
    cases = [{'a': .01, 'b': .04, 'c': .03, 'd': .2}, {'a': .001, 'b': .001, 'c': .5}, {'a': .04, 'b': .03, 'c': .02, 'd': .01}]
    from src.research import evidence_gate, sector_rs, es_market_discovery_verify as esv
    from src.backtest.gold import f1_eval
    from src.research.advanced_price_action import integration
    impls = {'evidence_gate.holm': evidence_gate.holm, 'sector_rs.holm': sector_rs.holm, 'f1_eval.holm': f1_eval.holm,
             'es_market_discovery_verify.reference_holm': lambda ps: dict(zip(ps, esv.reference_holm(list(ps.values())))),
             'advanced_price_action.integration._holm': lambda ps: {r['k']: r['holm_adjusted_p'] for r in _apa(integration, ps)}}
    bad = []
    for name, fn in impls.items():
        for ps in cases:
            try:
                got = fn(dict(ps))
                got = {k: (v['adjusted'] if isinstance(v, dict) and 'adjusted' in v else v) for k, v in got.items()}
                if any(abs(float(got[k]) - ref_holm(ps)[k]) > 1e-6 for k in ps):
                    bad.append(f'{name} on {ps}')
            except Exception as e:
                bad.append(f'{name}: {type(e).__name__}')
    from src.backtest.strategy_qualification_protocol import holm_bonferroni
    for ps in cases:
        res = holm_bonferroni(ps)['results']
        if any(res[k]['rejected'] != (ref_holm(ps)[k] <= .05) for k in ps):
            bad.append(f'strategy_qualification_protocol.holm_bonferroni rejections on {ps}')
    record('STAT', f'Holm correction: {len(impls) + 1} implementations vs reference (adjusted p / rejections)',
           'PASS' if not bad else 'FAIL', 'all agree' if not bad else '; '.join(bad), duplicates=len(impls) + 1)
    from src.research.advanced_price_action.stage1_analysis import _wilson
    lo, hi = _wilson(8, 10)
    record('STAT', 'Wilson 95% interval for 8/10 vs textbook (0.4902, 0.9433)',
           'PASS' if abs(lo - .4902) < 1e-3 and abs(hi - .9433) < 1e-3 else 'FAIL', f'got ({lo}, {hi})')
    # Newey-West variance of the mean vs an independent Bartlett-kernel computation
    rng = np.random.default_rng(3)
    e = rng.normal(size=500)
    x = np.convolve(e, [1, .6, .3], mode='same')
    xc = x - x.mean()
    ref = (xc @ xc + 2 * sum((1 - k / 6) * (xc[k:] @ xc[:-k]) for k in range(1, 6))) / len(x) / len(x)
    got = f1_eval.newey_west_var(x, 5)
    record('STAT', 'Newey-West (Bartlett, 5 lags) variance of a mean vs independent computation',
           'PASS' if abs(got - ref) < 1e-12 else 'FAIL', f'relative error {abs(got - ref) / ref:.1e}')
    # dependence: coverage of iid vs stationary bootstrap intervals on AR(1) data with known mean 0
    from src.research.sector_rs import stationary_bootstrap_ci
    cover_iid = cover_sb = 0
    sims = 60
    for s in range(sims):
        r = np.random.default_rng(100 + s)
        z = np.zeros(200)
        for t in range(1, 200):
            z[t] = .7 * z[t - 1] + r.normal()
        boots = [z[r.integers(0, 200, 200)].mean() for _ in range(400)]
        lo_i, hi_i = np.quantile(boots, [.025, .975])
        cover_iid += lo_i <= 0 <= hi_i
        ci = stationary_bootstrap_ci(z, mean_block=10, n=400, seed=s)['ci95']
        cover_sb += ci[0] <= 0 <= ci[1]
    record('STAT', 'interval coverage under autocorrelation (AR(1) phi=0.7, nominal 95%, 60 simulations)',
           'PASS' if cover_sb / sims >= .8 and cover_sb > cover_iid else 'WEAK',
           f'iid bootstrap covers {cover_iid}/{sims}; ARCA stationary block bootstrap covers {cover_sb}/{sims}',
           iid=cover_iid / sims, stationary=cover_sb / sims)


def _apa(integration, ps):
    rows = [{'k': k, 'bootstrap_sign_p': v, 'minimum_sample_met': True} for k, v in ps.items()]
    integration._holm(rows)
    return rows


# ------------------------------------------------------------------ probability and decision gates
def check_probability_and_gates():
    from src.research import evidence_gate as g
    # 70% winners of +0.5R and 30% losers of -1.5R: high win rate, negative expectancy (0.7*0.5 - 0.3*1.5 = -0.10R)
    wins = [.5] * 70 + [-1.5] * 30
    mean_r = float(np.mean(wins))
    v = g.discovery_gate(n=100, mean_r=mean_r, min_n=60, twins={'status': 'OK', 'increment_paired': .05})
    record('PROB', 'high win rate (70%) with negative expectancy (-0.10R): discovery gate must not promote',
           'PASS' if v['verdict'] != 'PROMOTE' else 'FAIL', f"verdict {v['verdict']} (gate reads mean net R, not win rate)")
    v = g.discovery_gate(n=108, mean_r=.104, min_n=60, twins={'status': 'BIAS_SUSPECT', 'increment_paired': .073, 'increment_fair': -.01})
    record('PROB', 'biased twin benchmark (H5-like): gate must use the fair increment, not the paired one',
           'PASS' if v['verdict'] != 'PROMOTE' and v['basis'].startswith('fair') else 'FAIL', f"verdict {v['verdict']}, basis {v['basis']}")
    v = g.validation_gate(n=60, ps={'mean': .001}, positive_years=6, years_needed=5, cost_2x_mean_r=.2)
    record('PROB', 'tiny validation sample with a striking p-value: gate must return INCONCLUSIVE',
           'PASS' if v['verdict'] == 'INCONCLUSIVE' else 'FAIL', f"verdict {v['verdict']}")
    v = g.validation_gate(n=150, ps={'mean': .03, 'twins': .04, 'drift': .2}, positive_years=6, years_needed=5, cost_2x_mean_r=.1)
    record('PROB', 'two of three raw p < 0.05 but Holm fails: gate must not validate',
           'PASS' if v['verdict'] == 'NOT_VALIDATED' else 'FAIL', f"verdict {v['verdict']}")
    # calibration tooling: is there a reusable function (not inline in one study)?
    import importlib
    hits = []
    for mod in ('src.research.strategy_calibration', 'src.opportunity.score_calibration'):
        m = importlib.import_module(mod)
        hits += [f'{mod}.{n}' for n in dir(m) if any(w in n.lower() for w in ('brier', 'reliab', 'auc', 'logloss', 'calibration_curve'))]
    record('PROB', 'reusable probability-forecast scoring (Brier/reliability/AUC/log loss) outside single studies',
           'MISSING' if not hits else 'PRESENT', 'only inline in the gold F1 evaluation and individual study scripts' if not hits else ', '.join(hits))


def check_research_tools():
    import check_proposal as cp
    base = {'title': 'X', 'as_of': '2026-12-01T00:00:00+00:00', 'mechanism': 'opening range breakout continuation on NQ',
            'who_pays': 'late stop orders', 'falsifier': 'mean net R <= 0', 'markets': ['NQ'], 'horizon': 'intraday',
            'entry_type': 'breakout', 'keywords': ['orb'], 'data': {'sources': ['bars'], 'available_at': 'bar close', 'needs_order_flow': False},
            'sample': {'trades_per_year': 120, 'discovery_years': 3, 'validation_years': 4},
            'benchmarks': ['random-entry twins with the same exits', 'direction-only baseline']}
    idx = []
    adv = {
        'placeholder who_pays is refused': ({**base, 'who_pays': 'tbd'}, lambda r: r['verdict'] == 'REFUSED'),
        'no random-entry benchmark is flagged': ({**base, 'benchmarks': ['buy and hold']}, lambda r: any('random' in f.lower() for f in r.get('flags', []))),
        'needs aggressor-side order flow is flagged (not held)': ({**base, 'data': {**base['data'], 'needs_order_flow': True}},
                                                                 lambda r: any('order flow' in f.lower() for f in r.get('flags', []))),
        'expected validation sample below 100 is flagged': ({**base, 'sample': {'trades_per_year': 10, 'discovery_years': 3, 'validation_years': 4}},
                                                            lambda r: any('validation sample' in f.lower() for f in r.get('flags', []))),
    }
    wrong = [n for n, (p, ok) in adv.items() if not ok(cp.check(p, idx))]
    record('RR', 'proposal checker on adversarial proposals (refusal and flags)', 'PASS' if not wrong else 'FAIL',
           f'{len(adv) - len(wrong)}/{len(adv)} handled' + ('; failed: ' + ', '.join(wrong) if wrong else ''))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=str(ROOT / 'docs/research/capability_audit/COMPETENCY_HARNESS_RESULTS.json'))
    a = ap.parse_args()
    for fn in (check_indicators, check_vwap_and_rvol, check_causality, check_signal_semantics, check_statistics,
               check_probability_and_gates, check_research_tools):
        try:
            fn()
        except Exception as e:                                      # a crash is a result, not hidden
            record('ERROR', fn.__name__, 'ERROR', f'{type(e).__name__}: {e}')
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(RESULTS, indent=1, default=str))
    for r in RESULTS:
        print(f"{r['discipline']:5} {r['status']:24} {r['check']}\n      {r['detail']}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
