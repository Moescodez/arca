"""Power for the GC pre-2018 feasibility gate (docs/xauusd/GC_PRE2018_FEASIBILITY_GATE.md): analytic minimum detectable
effects and a Monte Carlo check with serially dependent, gold-ledger-like outcomes. Synthetic only: reads no market data.

    .venv/bin/python scripts/gold/gc_pre2018_power.py > reports/futures/claude_research/gold_gc_pre2018_cost_v1/power.json
"""
import json
import numpy as np
from statistics import NormalDist

Z = NormalDist().inv_cdf
SD = 1.27                       # per-trade SD of net R, saved G1-G6 ledgers (checkpoint)
DEV_SESSIONS, VAL_SESSIONS = 1237 - 50, 622 - 25      # minus about 10 roll sessions a year
FREQS = {"R1-like 7%": 0.07, "G2/G4-like 10%": 0.10, "G1/G3-like 37%": 0.37, "every session": 1.0}


def mde(n, alpha, power=0.8, rho=0.0):
    deff = (1 + 2 * rho)                                  # AR(1)-style variance inflation for the mean
    return (Z(1 - alpha) + Z(power)) * SD * np.sqrt(deff / n)


def outcomes(rng, n, mean, rho):
    """Gold-ledger-like R with an exact mean: stop -1.03 (p 0.50), target +1.95 (p 0.30), time exit N(m, 0.45) (p 0.20),
    m set so the expected value equals `mean`; serial dependence through an AR(1) Gaussian copula."""
    p_s, p_t = 0.50, 0.30
    m = (mean - p_s * -1.03 - p_t * 1.95) / (1 - p_s - p_t)
    e = rng.standard_normal(n)
    x = np.empty(n)
    x[0] = e[0]
    for i in range(1, n):
        x[i] = rho * x[i - 1] + np.sqrt(1 - rho ** 2) * e[i]
    from scipy.stats import norm
    uu = norm.cdf(x)
    return np.where(uu < p_s, -1.03, np.where(uu < p_s + p_t, 1.95, rng.normal(m, 0.45, n)))


def sim_power(n, mean, alpha, rho, reps=2000, seed=1):
    rng = np.random.default_rng(seed)
    hits, sds = 0, []
    for _ in range(reps):
        r = outcomes(rng, n, mean, rho)
        sds.append(r.std(ddof=1))
        t = r.mean() / (r.std(ddof=1) / np.sqrt(n))
        hits += t > Z(1 - alpha)
    return hits / reps, float(np.mean(sds))


out = {"sd_assumed": SD, "dev_sessions": DEV_SESSIONS, "val_sessions": VAL_SESSIONS, "rows": []}
for label, f in FREQS.items():
    for part, sess in (("development", DEV_SESSIONS), ("validation", VAL_SESSIONS)):
        n = int(sess * f)
        row = {"frequency": label, "partition": part, "trades": n,
               "mde_alpha05": round(mde(n, 0.05), 3), "mde_alpha05_rho0.1": round(mde(n, 0.05, rho=0.1), 3),
               "mde_holm3": round(mde(n, 0.05 / 3), 3), "mde_partition10": round(mde(n, 0.005), 3),
               "mde_registry_bonferroni_760": round(mde(n, 0.05 / 760), 3)}
        out["rows"].append(row)
checks = []
for n, mean in ((440, 0.0), (440, 0.07), (440, 0.15), (440, 0.20), (83, 0.20), (220, 0.20), (1187, 0.07)):
    p, sd = sim_power(n, mean, 0.05, 0.1)
    checks.append({"trades": n, "true_mean_r": mean, "rho": 0.1, "simulated_power_alpha05": p, "simulated_sd": round(sd, 3),
                   "analytic_power": round(1 - NormalDist().cdf(Z(0.95) - mean / (sd * np.sqrt(1.2 / n))), 3)})
out["monte_carlo"] = checks
print(json.dumps(out, indent=1))
