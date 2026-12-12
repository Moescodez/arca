"""$1,000/day feasibility: sizing arithmetic, hypothetical account-path simulation and tier-validation power.

No market data is read and no strategy is run. Every strategy profile here is HYPOTHETICAL and stated as an assumption;
the measured evidence (no Arca strategy has a supported edge) is cited in the report, not produced here.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/daily_target_feasibility.py
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports/research/daily_target_feasibility_v1"
COSTS = json.loads((ROOT / "configs/contract_costs_2026-11-13.json").read_text())
SEED, PATHS, DAYS = 20261113, 4000, 120

# Hypothetical per-trade payoff profiles in R, shaped like Arca's tight-structural-stop exits
# (about two-thirds stopped at -1R, winners right-skewed). Losses overrun: 3% of stops lose 1.5R, the rest 1.05R.
PROFILES = {"NO_EDGE (measured reality)": (0.00, .68), "GATE_MINIMUM +0.10R": (.10, .65), "LEAD_IN_SAMPLE +0.18R": (.18, .68)}
FREQ = {"SELECTIVE 0.8/day": [.40, .45, .12, .03], "ACTIVE 2/day": [.05, .25, .35, .35]}   # P(0,1,2,3 trades)
RISKS = (250, 500, 750, 1000)
ACCOUNTS = {"$2K (50K, target $3,000)": (2000, 3000), "$3K (100K, target $6,000)": (3000, 6000),
            "$8K (Tradeify Select 300K, target $14,000)": (8000, 14000)}


def draw_r(mu: float, q: float, size, rng) -> np.ndarray:
    loss = np.where(rng.random(size) < .03, -1.5, -1.05)
    mean_loss = -(.03 * 1.5 + .97 * 1.05)
    w = (mu - q * mean_loss) / (1 - q)                        # winner mean that gives the profile's mean
    win = rng.exponential(w, size)
    return np.where(rng.random(size) < q, loss, win)


def simulate(mu, q, probs, risk, budget, target, rng):
    n = rng.choice(4, size=(PATHS, DAYS), p=probs)
    r = draw_r(mu, q, (PATHS, DAYS, 3), rng) * risk
    r[np.arange(3)[None, None, :] >= n[:, :, None]] = 0.0
    bal, peak_eod = np.zeros(PATHS), np.zeros(PATHS)
    alive, passed = np.ones(PATHS, bool), np.zeros(PATHS, bool)
    pass_day = np.full(PATHS, np.nan)
    daily = r.sum(axis=2)
    for d in range(DAYS):
        floor = np.where(peak_eod >= budget + 100, 100.0, peak_eod - budget)   # trails EOD, locks at start + $100
        for k in range(3):
            act = alive & ~passed
            bal = np.where(act, bal + r[:, d, k], bal)
            breach = act & (bal <= floor)
            alive &= ~breach                                                  # touch = failure; never recovers
        newly = alive & ~passed & (bal >= target)
        pass_day[newly] = d + 1
        passed |= newly
        peak_eod = np.maximum(peak_eod, bal)
    eq = np.cumsum(daily, axis=1)
    mdd = np.max(np.maximum.accumulate(np.concatenate([np.zeros((PATHS, 1)), eq], axis=1), axis=1)[:, 1:] - eq, axis=1)
    month = daily[:, :100].reshape(PATHS, 5, 20).sum(axis=2)
    return {"pass": float(passed.mean()), "fail_before_target": float((~alive).mean()),
            "median_days_to_pass": float(np.nanmedian(pass_day)) if passed.any() else None,
            "mean_daily_usd": float(daily.mean()), "p_day_ge_1000": float((daily >= 1000).mean()),
            "p_losing_day": float((daily < 0).mean()), "p_no_trade_day": float((n == 0).mean()),
            "worst_day_usd": float(daily.min()), "p_losing_month": float((month < 0).mean()),
            "median_120d_max_drawdown_usd": float(np.median(mdd)), "p90_120d_max_drawdown_usd": float(np.quantile(mdd, .9))}


def sizing_table() -> list[dict]:
    rows = []
    for pts in (20, 33, 60, 108):                         # stops: tight, the screen's median structural, 0.25 ATR, 0.5 ATR
        for risk in RISKS:
            row = {"stop_points": pts, "stop_ticks": int(pts / .25), "risk_usd": risk}
            for firm in ("Topstep_TopstepX", "Tradeify", "Apex_Tradovate"):
                f = COSTS["round_turn_usd"][firm]
                micro = pts * 2 + 2 * .5 + f["MNQ"]        # stop + 1 tick a side slippage reserve + fees
                mini = pts * 20 + 2 * 5 + f["NQ"]
                qm, qn = math.floor(risk / micro), math.floor(risk / mini)
                row[firm] = {"per_MNQ_usd": round(micro, 2), "per_NQ_usd": round(mini, 2), "MNQ": qm, "NQ": qn,
                             "MNQ_budget_used": round(qm * micro / risk, 2), "NQ_budget_used": round(qn * mini / risk, 2),
                             "fees_R_MNQ": round(f["MNQ"] / (pts * 2), 4), "fees_R_NQ": round(f["NQ"] / (pts * 20), 4)}
            rows.append(row)
    return rows


def tier_power() -> dict:
    z = 1.645 + .842                                      # one-sided alpha 0.05, power 80%
    return {f"SD {sd}R": {f"diff {dlt}R": math.ceil(2 * z * z * sd * sd / dlt / dlt) for dlt in (.05, .10, .20, .30)}
            for sd in (1.2, 2.0)}


def required_risk() -> dict:
    out = {}
    for name, (mu, _) in PROFILES.items():
        if mu <= 0:
            out[name] = "impossible: no positive expectancy"
            continue
        out[name] = {f: round(1000 / (mu * sum(i * p for i, p in enumerate(pr))), 0) for f, pr in FREQ.items()}
    return out


def main() -> int:
    rng = np.random.default_rng(SEED)
    sims = {}
    for pname, (mu, q) in PROFILES.items():
        for fname, probs in FREQ.items():
            for risk in RISKS:
                for aname, (budget, target) in ACCOUNTS.items():
                    sims[f"{pname} | {fname} | ${risk} | {aname}"] = simulate(mu, q, probs, risk, budget, target, rng)
    doc = {"id": "ARCA-DAILY-TARGET-FEASIBILITY-v1", "class": "HYPOTHETICAL profiles; no market data; not evidence",
           "assumptions": {"profiles": {k: {"mean_r": v[0], "stop_rate": v[1]} for k, v in PROFILES.items()},
                           "losses": "1.05R, 3% at 1.5R (overrun)", "winners": "exponential, mean set to match the profile mean",
                           "frequency": FREQ, "paths": PATHS, "days": DAYS, "seed": SEED,
                           "account": "EOD trailing floor checked after every trade (touch fails, no recovery), locks at start + $100; "
                                      "evaluation ends at the target; intraday excursions beyond the stop are not modelled"},
           "required_risk_per_trade_for_1000_a_day": required_risk(), "sizing": sizing_table(), "tier_power_n_per_tier": tier_power(),
           "simulations": sims, "written_at": datetime.now(timezone.utc).isoformat()}
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / "FEASIBILITY.json"
    p.write_text(json.dumps(doc, indent=1) + "\n")
    print("required risk per trade for $1,000/day:", json.dumps(doc["required_risk_per_trade_for_1000_a_day"]))
    print("tier power (trades per tier):", json.dumps(doc["tier_power_n_per_tier"]))
    for k, v in sims.items():
        if "$8K" in k or "$1000" in k or "$500" in k:
            print(f"{k:<92} pass {v['pass']:.2f} fail {v['fail_before_target']:.2f} days {v['median_days_to_pass']} "
                  f"$/day {v['mean_daily_usd']:+.0f} P(>=1000) {v['p_day_ge_1000']:.2f} P(loss day) {v['p_losing_day']:.2f} "
                  f"P(loss month) {v['p_losing_month']:.2f} worst day {v['worst_day_usd']:.0f} DD90 {v['p90_120d_max_drawdown_usd']:.0f}")
    print("sha256", hashlib.sha256(p.read_bytes()).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
