"""TREND-PORTFOLIO v1 report-only addendum (pre-declared in RUN_LOG_v1.md, items 3 and 4): T1 sub-periods, crisis
months, cost share, turnover, compounded drawdown and worst drawdown length, on the stored exports of both windows.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/trend_portfolio_addendum.py

Uses the frozen engine unchanged (src/research/trend_portfolio.py); nothing here can change pass or fail. The corrected
integer-micro feasibility table (item 2) is not computed: v1 closed at confirmation, so no account sizing is needed.
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import trend_portfolio as T  # noqa: E402
from scripts.research.trend_portfolio_analyse import WINDOWS, load, sha  # noqa: E402

EXP = ROOT / "reports/research/trend_portfolio_v1/exports"
OUT = ROOT / "reports/research/trend_portfolio_v1/addendum/RESULT.json"
SUB = {"discovery": [(199001, 199912), (200001, 200912)], "confirmation": [(201001, 201812), (201901, 202209)]}
CRISIS = {"discovery": [(200809, 200903)], "confirmation": [(202002, 202004), (202201, 202209)]}


def summary(rows: list) -> dict:
    r = [x["ret"] for x in rows if x["n"] > 0]
    if not r:
        return {"n_months": 0}
    out = {"n_months": len(r), "sum_net": sum(r)}
    if len(r) >= 3 and statistics.stdev(r) > 0:
        out["sharpe"] = statistics.mean(r) / statistics.stdev(r) * math.sqrt(12)
    return out


def drawdowns(r: list) -> dict:
    eq, peak, dd, length, run_len = 0.0, 0.0, 0.0, 0, 0
    ceq, cpeak, cdd = 1.0, 1.0, 0.0
    for v in r:
        eq += v
        ceq *= 1 + v
        if eq >= peak:
            peak, run_len = eq, 0
        else:
            run_len += 1
            length = max(length, run_len)
        dd = max(dd, peak - eq)
        cpeak = max(cpeak, ceq)
        cdd = max(cdd, 1 - ceq / cpeak)
    return {"max_dd_sum": dd, "max_dd_compounded": cdd, "worst_dd_length_months": length}


def turnover(data: dict, sig: dict, months: list) -> float:
    """Contracts traded a year (full-size equivalents, rebalances only) as a multiple of average contracts held."""
    pos, traded, held = {}, 0.0, []
    for ym in months:
        s_now = sig.get(ym, {})
        new = {}
        if s_now:
            tgt = T.TARGET_VOL / math.sqrt(252) / math.sqrt(len(s_now))
            new = {s: x * tgt / (data[s][ym]["sd"] * T.CONTRACTS[s][1]) for s, x in s_now.items()}
        traded += sum(abs(new.get(s, 0.0) - pos.get(s, 0.0)) for s in set(pos) | set(new))
        held.append(sum(abs(c) for c in new.values()))
        pos = new
    return (traded / (len(months) / 12)) / statistics.mean(held)


def window(name: str) -> dict:
    lo, hi = WINDOWS[name]
    a, b = EXP / name / f"A_{name}.csv", EXP / name / f"B_{name}.csv"
    data = load(a, b)
    months = T._months(lo, hi)
    sig = T.signals(data, months)["T1"]
    rows = T.run(data, sig, months)["months"]
    live = [x for x in rows if x["n"] > 0]
    gross, cost = sum(x["gross"] for x in live), sum(x["cost"] for x in live)
    pick = lambda p, q: [x for x in rows if p <= x["ym"] <= q]
    return {
        "inputs": {"a_sha256": sha(a), "b_sha256": sha(b)},
        "full": {**summary(rows), **drawdowns([x["ret"] for x in live])},
        "sub_periods": {f"{p}..{q}": summary(pick(p, q)) for p, q in SUB[name]},
        "crisis_months": {f"{p}..{q}": summary(pick(p, q)) for p, q in CRISIS[name]},
        "by_year_net": {str(y): sum(x["ret"] for x in live if x["ym"] // 100 == y) for y in sorted({x["ym"] // 100 for x in live})},
        "cost_share_of_gross": cost / gross if gross > 0 else None,
        "turnover_x_per_year": turnover(data, sig, months),
    }


def main() -> int:
    res = {"trial": "T1", "report_only": True, **{w: window(w) for w in ("discovery", "confirmation")}}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
