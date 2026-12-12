"""Research risk scenario v1 (owner, 2026-11-13): size saved trade ledgers at a nominal risk per trade.

Policy: configs/research_risk_scenarios_v3.json (v3, 2026-11-29: $400 primary; v1, v2 kept). Research only. It re-sizes existing fills; it does not rerun signals,
and it changes neither MNQ-C1's frozen $250 rule nor any registered trial or paper-execution protocol.

A trade row needs: session, entry_ms (sortable), dir, entry_px, stop_px, exit_px, and optionally prior5 (volume).
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any

POLICY = Path(__file__).resolve().parents[2] / "configs" / "research_risk_scenarios_v3.json"


@lru_cache(maxsize=1)
def load_policy(path: str = str(POLICY)) -> dict[str, Any]:
    return json.loads(Path(path).read_text())


def size(stop_ticks: float, product: dict, budget: float, reserve_ticks: int) -> dict[str, Any]:
    """Micro-equivalent contracts within the budget. Whole tens become minis only when the mini fee is on file."""
    unit_risk = (stop_ticks + reserve_ticks) * product["tick_value"]
    mini_fee = product.get("mini_round_trip_fee")

    def cost(q: int) -> tuple[float, int, int]:
        minis = q // 10 if mini_fee is not None else 0
        micros = q - 10 * minis
        return unit_risk * q + minis * (mini_fee or 0) + micros * product["round_trip_fee"], minis, micros

    per_micro = unit_risk + product["round_trip_fee"]
    q = math.floor(budget / per_micro) if per_micro > 0 else 0
    while mini_fee is not None and cost(q + 1)[0] <= budget:      # cheaper mini fees free budget for more contracts
        q += 1
    planned, minis, micros = cost(q)
    return {"micro_equivalent": q, "minis": minis, "micros": micros,
            "fees": minis * (mini_fee or 0) + micros * product["round_trip_fee"],
            "risk_to_stop": stop_ticks * product["tick_value"] * q, "planned_risk": planned}


def resize(trades: list[dict], product: dict, budget: float, policy: dict | None = None) -> list[dict]:
    p = policy or load_policy()
    s = p["sizing"]
    out = []
    for t in sorted(trades, key=lambda r: (r["session"], str(r["entry_ms"]))):
        stop_ticks = round(abs(t["entry_px"] - t["stop_px"]) / product["tick"], 6)
        z = size(stop_ticks, product, budget, s["reserve_ticks"])
        q = z["micro_equivalent"]
        row = {"session": t["session"], "contracts": q, "minis": z["minis"], "micros": z["micros"], "executable": q > 0}
        if q:
            per = t["dir"] * (t["exit_px"] - t["entry_px"]) / product["tick"] * product["tick_value"]
            gross = per * q
            net = gross - z["fees"]
            stress = net - 2 * s["stress_extra_ticks_per_side"] * product["tick_value"] * q
            vol = t.get("prior5")
            row.update(gross=gross, fees=z["fees"], net=net, stress_net=stress, risk_to_stop=z["risk_to_stop"],
                       planned_risk=z["planned_risk"], net_r=net / z["risk_to_stop"], stress_r=stress / z["risk_to_stop"],
                       liquidity_breach=None if not vol else q > s["liquidity_share_of_prior_5_minute_volume_max"] * vol)
        out.append(row)
    return out


def summarize(rows: list[dict], budget: float, years: float, symbol: str, policy: dict | None = None) -> dict[str, Any]:
    p = policy or load_policy()
    ex = [r for r in rows if r["executable"]]
    n = len(ex)
    if not n:
        return {"budget": budget, "trades": len(rows), "executable": 0}
    eq = peak = dd = 0.0
    eq_r = peak_r = dd_r = 0.0
    run = run_usd = worst_run = 0
    worst_run_usd = 0.0
    for r in ex:
        eq += r["net"]
        peak, dd = max(peak, eq), max(dd, max(peak, eq) - eq)
        eq_r += r["net_r"]
        peak_r, dd_r = max(peak_r, eq_r), max(dd_r, max(peak_r, eq_r) - eq_r)
        if r["net"] < 0:
            run, run_usd = run + 1, run_usd + r["net"]
            worst_run, worst_run_usd = max(worst_run, run), min(worst_run_usd, run_usd)
        else:
            run, run_usd = 0, 0.0
    days = defaultdict(float)
    for r in ex:
        days[r["session"]] += r["net"]
    net, gross, stress = (sum(r[k] for r in ex) for k in ("net", "gross", "stress_net"))
    worst_trade = min(r["net"] for r in ex)
    worst_trade_stress = min(r["stress_net"] for r in ex)
    worst_day = min(days.values())
    max_q = max(r["contracts"] for r in ex)
    liq = [r["liquidity_breach"] for r in ex if r["liquidity_breach"] is not None]
    fit = {}
    for acct, a in p["funded_accounts"].items():
        if not isinstance(a, dict) or "mll" not in a:
            continue
        cap = a["max_mgc"] if symbol == "MGC" else a["max_micros"]
        reasons = [k for k, bad in (("drawdown >= MLL", dd >= a["mll"]), ("a trade loss >= DLL", -worst_trade_stress >= a["dll"]),
                                    ("a day loss >= DLL", -worst_day >= a["dll"]), ("contracts above limit", max_q > cap)) if bad]
        fit[acct] = {"fits": not reasons, "reasons": reasons}
    return {
        "budget": budget, "trades": len(rows), "executable": n, "not_executable": len(rows) - n,
        "contracts_mean": sum(r["contracts"] for r in ex) / n, "contracts_max": max_q,
        "minis_used": any(r["minis"] for r in ex),
        "risk_utilisation_mean": sum(r["planned_risk"] for r in ex) / n / budget,
        "mean_risk_to_stop_usd": sum(r["risk_to_stop"] for r in ex) / n,
        "gross_usd": gross, "fees_usd": sum(r["fees"] for r in ex), "net_usd": net, "stress_net_usd": stress,
        "net_per_trade_usd": net / n, "stress_net_per_trade_usd": stress / n,
        "net_r_mean": sum(r["net_r"] for r in ex) / n, "stress_r_mean": sum(r["stress_r"] for r in ex) / n,
        "net_per_year_usd": net / years,
        "max_drawdown_usd": dd, "max_drawdown_r": dd_r,
        "worst_losing_streak_trades": worst_run, "worst_losing_streak_usd": worst_run_usd,
        "worst_trade_usd": worst_trade, "worst_trade_stress_usd": worst_trade_stress, "worst_day_usd": worst_day,
        "liquidity_breaches": (sum(liq), len(liq)) if liq else None,
        "capital_for_50pct_drawdown_usd": 2 * dd, "capital_for_25pct_drawdown_usd": 4 * dd,
        "funded_account_fit": fit,
    }
