"""Profitability review of MNQ-C1 and the paper records, from SAVED results only (owner directive 2026-11-10).

No price bar is opened, nothing is registered or traded, and no strategy is tested. Inputs:
- the development reproductions of C1 through the pinned paper engine,
  reports/paper/c1_trade_reconciliation_v3/{v2,ioc}_slip{1,3}/report.json (consumed development data, 2025-03..2026-01);
- the M2K research-shadow evidence rows, data/futures/prospective/evidence.jsonl (only trade fields are read).

Outputs reports/research/c1_profitability_review_v1/RESULT.json:
1. economics: expectancy, dispersion, costs in R, break-even extra slippage, stop sizes;
2. power: one-sided 95% lower bound > 0 at the trade counts of A1, the forward verdict and a 2019-2022 history;
3. survival: the forward account under the frozen sizing (session-block bootstrap of development trades);
4. the M2K shadow record.

The survival model applies c1_policy's cap, min($250, 0.5% x equity, 500 + day P&L, P&L - EOD floor - 100), and quantity
min(10, cap // ((stop + 3 ticks) x $2 + $1.22)); quantity 0 is a RISK_OR_LIQUIDITY_CAP refusal. Approximations: P&L is
net R x quantity x stop dollars per contract (no intrabar path, no 1%-volume cap); "half" and "zero" shift every trade's
net R by a constant.
"""
from __future__ import annotations

import collections
import json
import math
import statistics as st
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
DEV = ROOT / "reports/paper/c1_trade_reconciliation_v3"
SHADOW = ROOT / "data/futures/prospective/evidence.jsonl"
OUT = ROOT / "reports/research/c1_profitability_review_v1"
SEED, DRAWS, BLOCK, MAX_SESSIONS = 20261111, 5000, 5, 500     # 500 sessions ~ the forward's 24-month limit
EVAL_SESSIONS = 179


def arm(run: str) -> dict:
    report = json.loads((DEV / run / "report.json").read_text())
    return report["arms"][next(iter(report["arms"]))]


def economics(run: str) -> dict:
    a = arm(run)
    trades = a["trades"]
    stop_pts = [abs(t["entry_fill"] - t["stop"]) * 0.25 for t in trades]
    risk = [p * 2 * t["quantity"] for p, t in zip(stop_pts, trades)]
    net_r = [t["net_cents"] / 100 / r for t, r in zip(trades, risk)]
    m, sd = st.mean(net_r), st.pstdev(net_r)
    return {"trades": len(trades), "trades_per_session": round(len(trades) / EVAL_SESSIONS, 3),
            "net_usd": round(sum(t["net_cents"] for t in trades) / 100, 2),
            "net_usd_per_trade": round(sum(t["net_cents"] for t in trades) / 100 / len(trades), 2),
            "mean_net_r": round(m, 4), "sd_net_r": round(sd, 3), "mean_over_sd": round(m / sd, 3),
            "ci95_mean_r_iid": [round(m - 1.96 * sd / math.sqrt(len(net_r)), 3), round(m + 1.96 * sd / math.sqrt(len(net_r)), 3)],
            "win_rate": round(sum(x > 0 for x in net_r) / len(net_r), 3),
            "avg_win_r": round(st.mean([x for x in net_r if x > 0]), 3), "avg_loss_r": round(st.mean([x for x in net_r if x <= 0]), 3),
            "fees_usd_per_trade": round(sum(t["fees_cents"] for t in trades) / 100 / len(trades), 2),
            "fees_r": round(st.mean([t["fees_cents"] / 100 / r for t, r in zip(trades, risk)]), 4),
            "stop_points_median": st.median(stop_pts),
            "stop_points_p10_p90": [round(float(np.percentile(stop_pts, q)), 2) for q in (10, 90)],
            "long_trades": sum(t["side"] == 1 for t in trades),
            "long_net_usd": round(sum(t["net_cents"] for t in trades if t["side"] == 1) / 100, 2),
            "short_net_usd": round(sum(t["net_cents"] for t in trades if t["side"] == -1) / 100, 2),
            "exits": dict(collections.Counter(t["exit_kind"] for t in trades)),
            "max_closed_trade_drawdown_usd": a["stats"]["max_closed_trade_drawdown_cents"] / 100}


def power(effect: float, sd: float, n: int) -> float:
    z = effect / (sd / math.sqrt(n))
    return 0.5 * math.erfc(-(z - 1.645) / math.sqrt(2))


def sessions_v2() -> list[list[tuple[float, float]]]:
    a = arm("v2_slip1")
    by: dict[str, list[tuple[float, float]]] = collections.defaultdict(list)
    for t in a["trades"]:
        pts = abs(t["entry_fill"] - t["stop"]) * 0.25
        by[t["session"]].append((t["net_cents"] / 100 / (pts * 2 * t["quantity"]), pts))
    order = [d for d, _ in a["end_of_day"]][20:]          # the 179 evaluation sessions, in order (20 warm-up first)
    assert len(order) == EVAL_SESSIONS and set(by) <= set(order)
    return [by.get(d, []) for d in order]


def survive(days, shift: float, rng) -> dict:
    eq, peak, floor, n, refused, s = 50_000.0, 50_000.0, 48_000.0, 0, 0, 0
    while s < MAX_SESSIONS and n < 250:
        i = int(rng.integers(0, len(days) - BLOCK + 1))
        for day_trades in days[i:i + BLOCK]:
            day = 0.0
            for r, pts in day_trades:
                if day <= -500 or n >= 250:
                    break
                cap = min(250.0, 0.005 * eq, 500.0 + day, eq - floor - 100.0)
                q = min(10, int(cap // ((pts + 0.75) * 2 + 1.22))) if cap > 0 else 0
                if q < 1:
                    refused += 1
                    continue
                pnl = (r + shift) * q * pts * 2
                eq, day, n = eq + pnl, day + pnl, n + 1
                if eq <= floor:
                    return {"breach": True, "trades": n, "refused": refused, "net": eq - 50_000}
            s += 1
            peak = max(peak, eq)
            floor = min(50_000.0, peak - 2_000.0)
            if s >= MAX_SESSIONS or n >= 250:
                break
    return {"breach": False, "trades": n, "refused": refused, "net": eq - 50_000}


def survival() -> dict:
    days = sessions_v2()
    mean_r = float(np.mean([r for d in days for r, _ in d]))
    rng = np.random.default_rng(SEED)
    out = {}
    for name, shift in (("development", 0.0), ("half", -mean_r / 2), ("zero", -mean_r)):
        runs = [survive(days, shift, rng) for _ in range(DRAWS)]
        trades = np.array([x["trades"] for x in runs])
        net = np.array([x["net"] for x in runs])
        out[name] = {"mean_net_r": round(mean_r + shift, 4),
                     "p_reach_250_trades_within_500_sessions": round(float((trades >= 250).mean()), 3),
                     "median_trades_within_500_sessions": int(np.median(trades)),
                     "median_refused_signals": int(np.median([x["refused"] for x in runs])),
                     "p_floor_breach": round(float(np.mean([x["breach"] for x in runs])), 3),
                     "net_usd_p5_p50_p95": [round(float(v)) for v in np.percentile(net, [5, 50, 95])],
                     "p_net_positive": round(float((net > 0).mean()), 3)}
    return {"model": __doc__.split("The survival model")[1].strip(), "seed": SEED, "draws": DRAWS, "block_sessions": BLOCK,
            "max_sessions": MAX_SESSIONS, "effects": out}


def shadow() -> dict:
    trades, seen = [], set()

    def find(x):
        if isinstance(x, dict):
            if "net_r" in x and "net_pnl_usd" in x:
                yield x
            for v in x.values():
                yield from find(v)
        elif isinstance(x, list):
            for v in x:
                yield from find(v)

    for line in SHADOW.read_text().splitlines():
        row = json.loads(line)
        if row.get("event_type") != "m2k_shadow_session":
            continue
        for t in find(row.get("simulated_trade")):
            key = (t.get("exit_time"), t.get("net_pnl_usd"))
            if key not in seen:
                seen.add(key)
                trades.append({k: t[k] for k in ("direction", "exit_reason", "exit_time", "net_pnl_usd", "net_r")})
    r = [t["net_r"] for t in trades]
    return {"trades": len(trades), "net_usd": round(sum(t["net_pnl_usd"] for t in trades), 2),
            "mean_net_r": round(st.mean(r), 3) if r else None, "sd_net_r": round(st.stdev(r), 3) if len(r) > 1 else None,
            "t_stat": round(st.mean(r) / (st.stdev(r) / math.sqrt(len(r))), 2) if len(r) > 1 else None,
            "wins": sum(t["net_pnl_usd"] > 0 for t in trades),
            "exits": dict(collections.Counter(t["exit_reason"] for t in trades)),
            "first_exit": min((t["exit_time"] for t in trades), default=None),
            "last_exit": max((t["exit_time"] for t in trades), default=None)}


def main() -> None:
    econ = {run: economics(run) for run in ("v2_slip1", "v2_slip3", "ioc_slip1", "ioc_slip3")}
    v1, v3 = econ["v2_slip1"], econ["v2_slip3"]
    per_tick = (v1["mean_net_r"] - v3["mean_net_r"]) / 2           # 2 extra ticks on every slipped fill
    sd = v1["sd_net_r"]
    pw = {}
    for label, eff in (("development", v1["mean_net_r"]), ("half", v1["mean_net_r"] / 2), ("0.10R", 0.10)):
        pw[label] = {"effect_r": round(eff, 4),
                     **{f"n{n}": round(power(eff, sd, n), 2) for n in (140, 250, 500)},
                     "n_for_80pct": round(((1.645 + 0.842) * sd / eff) ** 2)}
    result = {"schema": "c1_profitability_review_v1", "inputs": {"development": str(DEV.relative_to(ROOT)), "shadow": str(SHADOW.relative_to(ROOT))},
              "label": "Saved development results (consumed, C1 best of 40) and a research shadow. Not validation.",
              "economics": econ,
              "cost_sensitivity": {"mean_r_lost_per_extra_tick_each_fill": round(per_tick, 4),
                                   "break_even_extra_ticks_each_fill": round(v1["mean_net_r"] / per_tick, 1),
                                   "base_cost_r": round(v1["fees_r"] + per_tick, 3),
                                   "gross_r_before_base_cost": round(v1["mean_net_r"] + v1["fees_r"] + per_tick, 3)},
              "power_one_sided_95": pw, "forward_account_survival": survival(), "m2k_shadow": shadow()}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "RESULT.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: result[k] for k in ("cost_sensitivity", "power_one_sided_95", "m2k_shadow")}, indent=1))
    print(json.dumps(result["forward_account_survival"]["effects"], indent=1))
    print(json.dumps({k: {x: v[x] for x in ("trades", "mean_net_r", "sd_net_r", "win_rate", "net_usd")} for k, v in econ.items()}, indent=1))


if __name__ == "__main__":
    main()
