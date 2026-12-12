#!/usr/bin/env python3
"""Candidate C desk economics (docs/xauusd/CANDIDATE_C_DESK_CHECK.md): synthetic arithmetic only, no market data.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/candidate_c_desk_econ.py
"""
# Candidate C desk economics: synthetic arithmetic only, no market data.
import numpy as np
rng = np.random.default_rng(20261107)
prices = (3400, 4800)            # bracket; no current quote read
sig = (0.15, 0.18, 0.21)         # 0.2137 = MOP Table 1 gold 1969-2009
stress_rt = 6.50                 # GOLD-MGC-COSTS-v1 stress round turn, per MGC
print("== MGC futures, 1 contract, per year ==")
for p in prices:
    n = 10 * p
    for trades in (4, 12):
        cost = (6 + trades) * stress_rt        # 6 rolls + trades, each one stress round turn
        print(f"price {p}: notional ${n:,.0f}; {trades} trades+6 rolls = ${cost:.0f}/yr = {100*cost/n:.2f}% of notional; "
              + "; ".join(f"SR drag at vol {s:.0%}: {cost/n/s:.3f}" for s in sig))
    for s in sig:
        print(f"   gross $/yr at vol {s:.0%}: SR0.1 ${0.1*s*n:,.0f}  SR0.2 ${0.2*s*n:,.0f}  SR0.3 ${0.3*s*n:,.0f}; $vol/yr ${s*n:,.0f}")
print("== spot CFD extra carry vs futures (admin fee on notional, both sides) ==")
for fee in (0.008, 0.01, 0.03):
    print(f"fee {fee:.1%}: SR drag " + ", ".join(f"vol {s:.0%}: {fee/s:.3f}" for s in sig))
print("== power: years for t=2, t at 16y and 50y ==")
for sr in (0.1, 0.2, 0.3, 0.4, 0.5):
    print(f"SR {sr}: years for t=2 {4/sr**2:.0f}; t(16y) {sr*16**0.5:.2f}; t(50y) {sr*50**0.5:.2f}")
print("== synthetic drawdown, 10 years daily, 4,000 paths, in units of annual vol ==")
days, paths = 2520, 4000
for sr in (0.0, 0.2, 0.4):
    mu, sd = sr / 252, 1 / np.sqrt(252)
    r = rng.normal(mu, sd, size=(paths, days))
    eq = np.cumsum(r, axis=1)
    dd = (np.maximum.accumulate(eq, axis=1) - eq).max(axis=1)
    neg = (eq[:, -1] < 0).mean()
    print(f"SR {sr}: max DD median {np.median(dd):.2f} sigma, 95th pct {np.percentile(dd,95):.2f} sigma; P(10y P&L<0) {neg:.0%}")
