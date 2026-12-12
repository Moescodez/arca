"""B6: prop-account pass simulator. A day-grouped bootstrap of saved per-trade R, sized at a fixed dollar risk, under
the frozen research rules in `configs/prop_pass_sim_v1.json`. Research only: no orders, and the rules are not current
vendor rules.

Every result is reported next to a **zero-edge baseline**: the same trade-day shapes with the mean R removed. A pass
rate is evidence of an edge only to the extent it beats that baseline. With 2:1 payoffs and a 3,000 / 2,000 target /
loss structure, luck alone passes a material share of attempts.

Assumptions (stated, not hidden):
- Net dollars = R × risk per trade. R already includes fees at its original size; re-sizing changes fees slightly.
  `risk_scenarios.resize` does that exactly when a ledger has prices.
- Days are drawn with replacement from the observed trading days, so the within-day order of trades is kept.
  Days with no trade are skipped (no time limit applies in the Combine).
- A breach is checked after each trade against the loss level set at the previous end of day.
"""
from __future__ import annotations

import json
import math
from collections import OrderedDict
from pathlib import Path
from statistics import median
from typing import Dict, List, Sequence, Tuple

import numpy as np

CONFIG = Path(__file__).resolve().parents[2] / "configs/prop_pass_sim_v1.json"


def load_rules(path: Path = CONFIG) -> Dict:
    return json.loads(Path(path).read_text())


def trade_days(series: Sequence[Tuple[str, float]]) -> List[List[float]]:
    days: "OrderedDict[str, List[float]]" = OrderedDict()
    for d, x in sorted(series, key=lambda t: t[0]):
        days.setdefault(d, []).append(float(x))
    return list(days.values())


def simulate_once(days: Sequence[Sequence[float]], order: Sequence[int], risk_usd: float, rules: Dict) -> Dict:
    start = rules["starting_balance"]
    bal = start
    level = start - rules["max_loss_limit"]
    locked = bool(rules.get("mll_static"))          # static drawdown: the floor never moves
    best_day, traded, profit_days = 0.0, 0, []
    for n, k in enumerate(order, 1):
        day_pnl = 0.0
        for r in days[k]:
            if day_pnl <= -rules["daily_loss_limit"]:
                break                                   # DLL: stop for the day, not a failure
            pnl = r * risk_usd
            bal += pnl
            day_pnl += pnl
            if bal <= level:
                return {"outcome": "FAIL", "days": n, "balance": bal}
        traded += 1
        best_day = max(best_day, day_pnl)
        # end of day: trail the loss level, lock it at the start once start + MLL is reached
        if not locked:
            level = max(level, bal - rules["max_loss_limit"])
            if bal >= start + rules["max_loss_limit"]:
                level, locked = start, True
        target = max(rules["profit_target"], best_day / rules["consistency_best_day_share_of_target"])
        if bal - start >= target and traded >= rules["minimum_trading_days"]:
            return {"outcome": "PASS", "days": n, "balance": bal}
    return {"outcome": "NO_DECISION", "days": len(order), "balance": bal}


def simulate(series: Sequence[Tuple[str, float]], risk_usd: float, rules: Dict | None = None, sims: int = 5000,
             seed: int = 20261125, demean: bool = False) -> Dict:
    rules = rules or load_rules()
    days = trade_days(series)
    if not days:
        return {"sims": 0, "note": "no trades"}
    if demean:
        mu = float(np.mean([x for d in days for x in d]))
        days = [[x - mu for x in d] for d in days]
    rng = np.random.default_rng(seed)
    outs = [simulate_once(days, rng.integers(0, len(days), rules["max_days"]), risk_usd, rules) for _ in range(sims)]
    p = {o: sum(1 for x in outs if x["outcome"] == o) / sims for o in ("PASS", "FAIL", "NO_DECISION")}
    pass_days = [x["days"] for x in outs if x["outcome"] == "PASS"]
    all_days = [x["days"] for x in outs if x["outcome"] != "NO_DECISION"]
    months = (median(all_days) / 21.0) if all_days else None
    fee = rules["monthly_fee_usd"]
    return {"risk_usd": risk_usd, "sims": sims, "trade_days": len(days), "demeaned": demean,
            "mean_R": float(np.mean([x for d in days for x in d])),
            "p_pass": p["PASS"], "p_fail": p["FAIL"], "p_no_decision": p["NO_DECISION"],
            "median_days_to_pass": median(pass_days) if pass_days else None,
            "expected_attempts_per_pass": (1 / p["PASS"]) if p["PASS"] else None,
            "approx_fee_per_pass_usd": (fee * max(1.0, math.ceil(months or 1)) / p["PASS"]) if p["PASS"] else None}


def with_baseline(series: Sequence[Tuple[str, float]], risks: Sequence[float] = (250, 500, 1000), sims: int = 5000,
                  rules: Dict | None = None) -> Dict:
    rules = rules or load_rules()
    out = {"rules": rules["id"], "rules_status": rules["status"], "by_risk": {}}
    for r in risks:
        a = simulate(series, r, rules, sims)
        b = simulate(series, r, rules, sims, demean=True)
        out["by_risk"][str(int(r))] = {"strategy": a, "zero_edge_baseline": b,
                                       "pass_minus_baseline": (a.get("p_pass", 0) - b.get("p_pass", 0))}
    return out
