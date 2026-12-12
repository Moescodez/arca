#!/usr/bin/env python3
"""DEMONSTRATION ONLY (capability audit 2026-11-18). Not a registered trial, not evidence, establishes no strategy.

Reads the saved per-session output of the registered descriptive study market_behaviour_survey_v1 (NQ, development discovery
half, first admitted session to 2025-08-29; already consumed). Opens no price data. Shows how ARCA separates
P(break), P(continuation | break, condition), E[signed move | ...] and net-of-cost expectancy, with a baseline, a control,
uncertainty and multiple testing, and why none of it is a trading edge.

Fixed before computing (written into this file first):
  event      first 5-minute close beyond the 15-minute opening range (survey fields or_break_dir, or_break_px)
  outcome    signed move from the break close to the session close, dir * (close - or_break_px), in points and in ATR14 units
  condition  break direction agrees / disagrees with the overnight gap (sign of open - prev_close): known at 09:30, before
             any break. No outcome-derived or full-sample thresholds.
  baseline   P(close beyond break price in break direction) for the same sessions under a random direction = sign-flip null
  tests      overall, agree, disagree: one-sided sign-flip test of mean signed move > 0; Holm over the 3
  costs      the survey's round-trip cost column (one tick a side plus fees, in points)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from src.research.advanced_price_action.stage1_analysis import _wilson  # noqa: E402  (reused, verified)
from src.research.evidence_gate import holm  # noqa: E402  (reused, verified)
from src.research.sector_rs import stationary_bootstrap_ci  # noqa: E402  (reused; block bootstrap)

df = pd.read_csv(ROOT / 'reports/futures/claude_research/market_behaviour_survey_v1/sessions.csv')
nq = df[df.market == 'NQ'].copy()
n_sessions = len(nq)
ev = nq[nq.or_break_dir.isin([1, -1]) & nq.or_break_px.notna()].copy()
ev['signed'] = ev.or_break_dir * (ev.close - ev.or_break_px)
ev['signed_atr'] = ev.signed / ev.atr14
ev['gap'] = np.sign(ev.open - ev.prev_close)
ev['agree'] = np.where(ev.gap == 0, np.nan, (ev.gap == ev.or_break_dir).astype(float))


def sign_flip_p(x, draws=20000, seed=1):
    x = np.asarray(x, float)
    rng = np.random.default_rng(seed)
    obs = x.mean()
    null = (rng.choice([-1, 1], size=(draws, len(x))) * np.abs(x)).mean(axis=1)
    return float((null >= obs).mean())


def summary(s, label):
    x, n = s.signed.to_numpy(), len(s)
    cont = int((x > 0).sum())
    lo, hi = _wilson(cont, n)
    ci = stationary_bootstrap_ci(x, mean_block=5, n=2000, seed=7)['ci95'] if n >= 20 else [None, None]
    net = x - s.cost.to_numpy()
    return {'label': label, 'n': n, 'p_continuation': round(cont / n, 3), 'p_continuation_wilson95': [lo, hi],
            'mean_signed_points': round(float(x.mean()), 2), 'mean_signed_points_block_ci95': [round(v, 2) for v in ci] if ci[0] is not None else None,
            'median_signed_points': round(float(np.median(x)), 2), 'mean_signed_atr': round(float(s.signed_atr.mean()), 3),
            'p5_p95_signed_points': [round(float(np.quantile(x, .05)), 1), round(float(np.quantile(x, .95)), 1)],
            'mean_net_points_after_cost': round(float(net.mean()), 2), 'rejected_back_inside_share': round(float(s.or_rejected.mean()), 3),
            'sign_flip_p_one_sided': sign_flip_p(x)}


rows = [summary(ev, 'all opening-range breaks'),
        summary(ev[ev.agree == 1], 'break agrees with overnight gap'),
        summary(ev[ev.agree == 0], 'break against overnight gap')]
adj = holm({r['label']: r['sign_flip_p_one_sided'] for r in rows})
for r in rows:
    r['holm_adjusted_p'] = round(adj[r['label']], 4)
out = {'DEMONSTRATION_ONLY': True, 'source': 'reports/futures/claude_research/market_behaviour_survey_v1/sessions.csv (registered descriptive survey; consumed)',
       'market': 'NQ', 'sessions': n_sessions, 'p_break': round(len(ev) / n_sessions, 3), 'period': [str(nq.day.min()), str(nq.day.max())],
       'rows': rows}
dest = ROOT / 'docs/research/capability_audit/DEMO_ORB_CONDITIONAL.json'
dest.write_text(json.dumps(out, indent=1))
print(json.dumps(out, indent=1))
