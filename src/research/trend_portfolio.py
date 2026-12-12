"""TREND-PORTFOLIO v1: diversified time-series momentum (TSMOM) on 22 futures, built from the monthly markers written by
tradingview/pine/arca_trend_portfolio_recorder_v1.pine. Scope: docs/research/trend_portfolio/SCOPE_v1.md; data check:
DATA_CHECK_v1.md.

Conventions (TradingView back-adjustment is additive, so prices can be <= 0; nothing here divides by price):
- Per market and month m, the recorder gives me (back-adjusted close at the end of month m-1), ex (back-adjusted close on
  the first trading day of month m: the execution price), sd (EWMA, centre of mass 60 days, of daily back-adjusted point
  changes, as of me), rl (rolls between the previous ex and this ex) and nd (valid days in month m-1).
- Signal for month m, lookback L months: sign(me[m] - me[m-L]); a market is eligible when me[m-12] and sd exist.
  T1 = mean of the L = 1, 3, 12 signs; T2 = the L = 12 sign.
- Position (full-size contracts, fractional): signal x (target daily dollar vol per market) / (sd x point value), with
  target = capital x 10% / sqrt(252) / sqrt(N eligible). Held from ex[m] to ex[m+1]; P&L = contracts x (ex[m+1] - ex[m])
  x point value.
- Costs per contract and side: 1 tick x point value + fee. Trading cost on every change in contracts; each roll of an
  open position costs a round trip (2 sides). Stress doubles all costs.
- Benchmarks: random-sign twins (same eligibility, sizing and costs; sign drawn per market and month), and long-only
  risk parity (signal +1).
"""
from __future__ import annotations

import math
import random
import statistics
from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Sequence

# symbol: (group, point value $ per 1.0 of price, tick, fee $ per side per full contract, micro fraction of a full contract)
CONTRACTS = {
    "ES1!": ("equity", 50.0, 0.25, 1.50, 0.1), "NQ1!": ("equity", 20.0, 0.25, 1.50, 0.1),
    "RTY1!": ("equity", 50.0, 0.10, 1.50, 0.1), "YM1!": ("equity", 5.0, 1.0, 1.50, 0.1),
    "ZT1!": ("rates", 2000.0, 1 / 256, 1.00, 1.0), "ZF1!": ("rates", 1000.0, 1 / 128, 1.00, 1.0),
    "ZN1!": ("rates", 1000.0, 1 / 64, 1.00, 1.0), "ZB1!": ("rates", 1000.0, 1 / 32, 1.00, 1.0),
    "6E1!": ("fx", 125000.0, 0.00005, 1.50, 0.1), "6J1!": ("fx", 12500000.0, 0.0000005, 1.50, 0.1),
    "6B1!": ("fx", 62500.0, 0.0001, 1.50, 0.1), "6A1!": ("fx", 100000.0, 0.00005, 1.50, 0.1),
    "6C1!": ("fx", 100000.0, 0.00005, 1.50, 0.1), "6S1!": ("fx", 125000.0, 0.00005, 1.50, 0.1),
    "GC1!": ("metals", 100.0, 0.10, 1.50, 0.1), "SI1!": ("metals", 5000.0, 0.005, 1.50, 0.2),
    "HG1!": ("metals", 25000.0, 0.0005, 1.50, 0.1), "CL1!": ("energy", 1000.0, 0.01, 1.50, 0.1),
    "NG1!": ("energy", 10000.0, 0.001, 1.50, 0.1), "ZC1!": ("grains", 50.0, 0.25, 1.50, 0.1),
    "ZS1!": ("grains", 50.0, 0.25, 1.50, 0.1), "ZW1!": ("grains", 50.0, 0.25, 1.50, 0.1),
}
TRIALS = ("T1", "T2")
TARGET_VOL = 0.10
EWMA_ALPHA = 1.0 / 61.0
N_TWINS = 1000


# ------------------------------------------------------------------ recorder mirror (parity)
def monthly_from_daily(days: Sequence[tuple]) -> List[dict]:
    """days: (d8, adj or None, raw or None) for every chart day of one market, in order. Returns the M markers the
    recorder would write (same rules, including the EWMA seed and the roll test)."""
    last_a = last_off = ev = None
    nchg = rolls = ndays = 0
    cur_ym = None
    out = []
    for d8, a, r in days:
        ym = d8 // 100
        new_month = cur_ym is not None and ym != cur_ym
        me, sd, nd = last_a, (math.sqrt(ev) if nchg >= 60 else None), ndays
        if new_month:
            ndays = 0
        if a is not None and r is not None:
            if last_a is not None:
                da = a - last_a
                ev = da * da if ev is None else (1 - EWMA_ALPHA) * ev + EWMA_ALPHA * da * da
                nchg += 1
            off = r - a
            if last_off is not None and abs(off - last_off) > 1e-9 * max(1.0, abs(r)):
                rolls += 1
            last_off, last_a = off, a
            ndays += 1
        if new_month and me is not None:
            out.append({"ym": ym, "me": me, "ex": last_a, "sd": sd, "rl": rolls, "nd": nd})
            rolls = 0
        if new_month or cur_ym is None:
            cur_ym = ym
    return out


def parse_markers(rows: Iterable[Dict[str, str]]) -> Dict[str, Dict[int, dict]]:
    """TradingView List-of-trades export -> {symbol: {yyyymm: record}} from entry comments 'M|sym|ym|me|ex|sd|rl|nd'."""
    from src.research.mnq_qqqflow_analysis import _col, pair_trades
    f = lambda v: None if v in ("na", "", None) else float(v)
    out: Dict[str, Dict[int, dict]] = defaultdict(dict)
    for t in pair_trades(rows):
        c = _col(t["entry"], "signal")
        if not c.startswith("M|"):
            continue
        _, sym, ym, me, ex, sd, rl, nd = c.split("|")[:8]
        out[sym][int(ym)] = {"me": f(me), "ex": f(ex), "sd": f(sd), "rl": int(rl), "nd": int(nd)}
    return dict(out)


# ------------------------------------------------------------------ portfolio
def _months(lo: int, hi: int) -> List[int]:
    out, y, m = [], lo // 100, lo % 100
    while y * 100 + m <= hi:
        out.append(y * 100 + m)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _shift(ym: int, k: int) -> int:
    y, m = divmod(ym // 100 * 12 + ym % 100 - 1 - k, 12)
    return y * 100 + m + 1


def signals(data: Dict[str, Dict[int, dict]], months: Sequence[int]) -> Dict[str, Dict[int, Dict[str, float]]]:
    """{trial: {ym: {sym: signal}}} for eligible markets."""
    sg = lambda x: (x > 0) - (x < 0)
    out = {t: {} for t in TRIALS}
    for ym in months:
        for t in TRIALS:
            out[t][ym] = {}
        for sym, s in data.items():
            cur, past = s.get(ym), {L: s.get(_shift(ym, L)) for L in (1, 3, 12)}
            if not cur or cur["sd"] is None or cur["sd"] <= 0 or cur["me"] is None or any(p is None or p["me"] is None for p in past.values()):
                continue
            sig = {L: sg(cur["me"] - past[L]["me"]) for L in (1, 3, 12)}
            out["T1"][ym][sym] = (sig[1] + sig[3] + sig[12]) / 3.0
            out["T2"][ym][sym] = float(sig[12])
    return out


def run(data: Dict[str, Dict[int, dict]], sig: Dict[int, Dict[str, float]], months: Sequence[int],
        capital: float = 1.0, cost_mult: float = 1.0, integer_micro: bool = False) -> dict:
    """Monthly returns of one signal map. Positions in full-size contracts (fractional unless integer_micro, which rounds
    to whole micro contracts and returns them as full-size equivalents)."""
    pos: Dict[str, float] = {}
    rets, zero_rounded, held = [], 0, 0
    for ym in months:
        s_now = sig.get(ym, {})
        n = len(s_now)
        new = {}
        if n:
            tgt = capital * TARGET_VOL / math.sqrt(252) / math.sqrt(n)
            for sym, x in s_now.items():
                _, pv, _, _, micro = CONTRACTS[sym]
                c = x * tgt / (data[sym][ym]["sd"] * pv)
                if integer_micro:
                    q = round(c / micro)
                    zero_rounded += q == 0 and x != 0
                    held += x != 0
                    c = q * micro
                new[sym] = c
        nxt = _shift(ym, -1)
        pnl = cost = 0.0
        for sym in set(pos) | set(new):
            _, pv, tick, fee, micro = CONTRACTS[sym]
            side = (tick * pv + fee) * cost_mult
            cost += abs(new.get(sym, 0.0) - pos.get(sym, 0.0)) * side
            c = new.get(sym, 0.0)
            if c and data[sym].get(nxt) and data[sym][nxt]["ex"] is not None and data[sym][ym]["ex"] is not None:
                pnl += c * (data[sym][nxt]["ex"] - data[sym][ym]["ex"]) * pv
                cost += abs(c) * data[sym][nxt]["rl"] * 2 * side
        rets.append({"ym": ym, "ret": (pnl - cost) / capital, "gross": pnl / capital, "cost": cost / capital, "n": n})
        pos = new
    return {"months": rets, "zero_rounded_share": zero_rounded / held if held else None}


def stats(rets: Sequence[dict], key: str = "ret") -> dict:
    r = [x[key] for x in rets if x["n"] > 0]
    if len(r) < 3 or statistics.pstdev(r) == 0:
        return {"n_months": len(r), "sharpe": None}
    mu, sd = statistics.mean(r), statistics.stdev(r)
    eq = peak = dd = 0.0
    for v in r:
        eq += v
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    yearly = defaultdict(float)
    for x in rets:
        if x["n"] > 0:
            yearly[x["ym"] // 100] += x[key]
    return {"n_months": len(r), "ann_return": mu * 12, "ann_vol": sd * math.sqrt(12), "sharpe": mu / sd * math.sqrt(12),
            "max_drawdown": dd, "years_positive_share": sum(v > 0 for v in yearly.values()) / len(yearly) if yearly else None}


def twins_sharpe(data, sig, months, n: int = N_TWINS, seed: int = 20261201) -> List[float]:
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        rs = {ym: {sym: rng.choice((-1.0, 1.0)) * (abs(x) if x else 1.0) for sym, x in s.items()} for ym, s in sig.items()}
        out.append(stats(run(data, rs, months)["months"])["sharpe"] or 0.0)
    return out


def evaluate(data: Dict[str, Dict[int, dict]], lo: int, hi: int, n_twins: int = N_TWINS) -> dict:
    """Both trials on months lo..hi: net, stress, gross; random-sign twins (one-sided p, Holm); long-only risk parity."""
    from src.research.mnq_qqqflow_analysis import holm
    months = _months(lo, hi)
    sig = signals(data, months)
    long_only = {ym: {s: 1.0 for s in d} for ym, d in sig["T2"].items()}
    lo_stats = stats(run(data, long_only, months)["months"])
    res, p = {}, {}
    for t in TRIALS:
        net = run(data, sig[t], months)
        stress = run(data, sig[t], months, cost_mult=2.0)
        s_net = stats(net["months"])
        tw = twins_sharpe(data, sig[t], months, n_twins)
        p[t] = (1 + sum(x >= (s_net["sharpe"] or -9) for x in tw)) / (len(tw) + 1)
        groups = {}
        for g in sorted({v[0] for v in CONTRACTS.values()}):
            gs = {ym: {s: x for s, x in d.items() if CONTRACTS[s][0] == g} for ym, d in sig[t].items()}
            groups[g] = stats(run(data, gs, months)["months"])
        res[t] = {"net": s_net, "stress": stats(stress["months"]), "gross": stats(net["months"], "gross"),
                  "twins_sharpe_mean": statistics.mean(tw), "twins_sharpe_p95": sorted(tw)[int(0.95 * len(tw))],
                  "long_only_sharpe": lo_stats["sharpe"], "by_group": groups,
                  "mean_markets": statistics.mean([x["n"] for x in net["months"]]) if net["months"] else 0}
    adj = holm(p)
    for t in TRIALS:
        r = res[t]
        r["p_twins"], r["p_holm"] = p[t], adj[t]
    best = max(TRIALS, key=lambda t: res[t]["net"]["sharpe"] or -9)
    b = res[best]
    promote = bool((b["net"]["sharpe"] or 0) >= 0.40 and (b["stress"]["sharpe"] or 0) >= 0.25 and b["p_holm"] is not None
                   and b["p_holm"] < 0.05 and (b["net"]["sharpe"] or 0) > (b["long_only_sharpe"] or 0)
                   and (b["net"]["years_positive_share"] or 0) >= 0.60)
    return {"window": [lo, hi], "trials": res, "best_trial": best, "promote_to_confirmation": promote}


def feasibility(data, sig, months, capitals=(10000, 25000, 50000, 100000)) -> dict:
    """Report-only: integer micro sizing at each account size (full-size where no micro exists)."""
    out = {}
    for c in capitals:
        r = run(data, sig, months, capital=c, integer_micro=True)
        out[f"${c}"] = {**stats(r["months"]), "zero_rounded_share": r["zero_rounded_share"]}
    return out
