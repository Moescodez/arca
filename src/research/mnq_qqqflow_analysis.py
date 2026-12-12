"""MNQ-QQQFLOW-SUPPORT-v1 analysis (protocol docs/research/qqq_support_flow/PROTOCOL_DRAFT_v1.md, Amendment 1).

Input: the owner's TradingView "List of trades" CSV exports of the recorder
(tradingview/pine/arca_mnq_qqqflow_recorder_v1.pine): one EVENTS export and one E1 export per window.

- EVENTS rows give one record per touch: entry signal = touch features; exit signal = labels, the bar-simulated E1
  result (net and stress R, v3 method) and the mean R of its 100 same-session random twins.
- E1 rows give the broker-emulated trades (Bar Magnifier, slippage, one position, 15:30 cutoff, 15:55 flat, brake),
  used only for the funded-account simulation.

Hypotheses (Holm across H1-H6):
  H1 break rate | DR_TOUCH <= thrT          H2 follow-through | DR_BREAK <= thrB
  H3 E1 bar-sim net R > 0 and beats twins | DR_BREAK <= thrB (primary, economic)
  H4 reject rate | DR_TOUCH <= thrT and touch bar closed above L
  H5 H2 inside v3's best context (below SMA20 and EMA200, RVOL >= 1.5 at the touch)
  H6 H2 within thirds of the break bar's own move (Cochran-Mantel-Haenszel)
Nothing here changes a threshold, level or exit; everything is fixed by the frozen spec.
"""
from __future__ import annotations

import csv
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

THR_TOUCH = -0.6805
THR_BREAK = -0.6316
COST_PTS = 1.41               # 1 tick each side + $1.82 at $2/point
STRESS_PTS = 2.41
MIN_STOP_ATR = 0.25           # gates v3 G2 floor
MARKS = {"net_R": 0.10, "stress_R": 0.05, "gross_R": 0.15, "holm_p": 0.05, "n": 100}
G8_MIN_LIFT = 0.15
TICK = 0.25
MNQ_TICK_CENTS = 50


# ------------------------------------------------------------------ parsing
def _col(row: Dict[str, str], *names: str) -> str:
    low = {k.strip().lower(): v for k, v in row.items()}
    for n in names:
        if n in low:
            return low[n]
    raise KeyError(names)


def _kv(signal: str) -> Dict[str, str]:
    return dict(x.split("=", 1) for x in signal.split("|")[1:] if "=" in x)


def _f(v: Optional[str]) -> Optional[float]:
    if v is None or v in ("", "na", "NaN"):
        return None
    return float(v)


def read_rows(path: Path) -> List[Dict[str, str]]:
    with Path(path).open(newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def pair_trades(rows: Iterable[Dict[str, str]]) -> List[Dict[str, Dict[str, str]]]:
    """Group export rows by trade number into {'entry': row, 'exit': row}."""
    by: Dict[str, Dict[str, Dict[str, str]]] = defaultdict(dict)
    for r in rows:
        kind = _col(r, "type").strip().lower()
        by[_col(r, "trade number", "trade #")]["entry" if kind.startswith("entry") else "exit"] = r
    return [v for _, v in sorted(by.items(), key=lambda kv: int(kv[0])) if "entry" in v and "exit" in v]


def events_from_export(rows: Iterable[Dict[str, str]]) -> List[Dict]:
    out = []
    for t in pair_trades(rows):
        es, xs = _col(t["entry"], "signal"), _col(t["exit"], "signal")
        if not es.startswith("T|") or not xs.startswith("X|"):
            continue
        e, x = _kv(es), _kv(xs)
        out.append({
            "lv": e["lv"], "L": float(e["L"]), "a": float(e["a"]), "d": e["d"], "m": int(e["m"]),
            "drt": _f(e.get("drt")), "cd6": _f(e.get("cd6")), "rt": _f(e.get("rt")), "cab": e.get("cab") == "1",
            "s20": e.get("s20"), "e200": e.get("e200"), "rv15": e.get("rv15"),
            "b": x["b"], "f": x.get("f", ""), "drb": _f(x.get("drb")), "rb": _f(x.get("rb")),
            "e1": _f(x.get("e1")), "e1s": _f(x.get("e1s")), "o": _f(x.get("o")), "sa": _f(x.get("sa")),
            "tw": _f(x.get("tw")), "tws": _f(x.get("tws")), "tn": int(x.get("tn", "0") or 0),
        })
    return out


# ------------------------------------------------------------------ statistics
def two_prop(a_hit: int, a_n: int, b_hit: int, b_n: int) -> Optional[float]:
    """Two-sided two-proportion z test (pooled), as v3's two_prop_p."""
    if min(a_n, b_n) == 0:
        return None
    p = (a_hit + b_hit) / (a_n + b_n)
    se = math.sqrt(p * (1 - p) * (1 / a_n + 1 / b_n))
    if se == 0:
        return None
    z = (a_hit / a_n - b_hit / b_n) / se
    return 2 * (1 - statistics.NormalDist().cdf(abs(z)))


def cmh(strata: Sequence[Tuple[int, int, int, int]]) -> Optional[float]:
    """Cochran-Mantel-Haenszel test (no continuity correction) over 2x2 strata (a_hit, a_n, b_hit, b_n)."""
    num = var = 0.0
    for ah, an, bh, bn in strata:
        n = an + bn
        if an == 0 or bn == 0 or n < 2:
            continue
        hits = ah + bh
        num += ah - an * hits / n
        var += an * bn * hits * (n - hits) / (n * n * (n - 1))
    if var <= 0:
        return None
    chi = num * num / var
    return 2 * (1 - statistics.NormalDist().cdf(math.sqrt(chi)))


def holm(p: Dict[str, Optional[float]]) -> Dict[str, Optional[float]]:
    items = sorted([(k, v) for k, v in p.items() if v is not None], key=lambda kv: kv[1])
    m, out, run = len(items), {k: None for k in p}, 0.0
    for i, (k, v) in enumerate(items):
        run = max(run, min(1.0, (m - i) * v))
        out[k] = run
    return out


def boot_mean_ci(xs: Sequence[float], seed: int = 20261201, draws: int = 5000) -> Tuple[float, float]:
    rng = random.Random(seed)
    n = len(xs)
    means = sorted(sum(rng.choice(xs) for _ in range(n)) / n for _ in range(draws))
    return means[int(0.025 * draws)], means[int(0.975 * draws) - 1]


def one_sided_p_positive(xs: Sequence[float]) -> Optional[float]:
    """One-sided t-test p-value for mean(xs) > 0."""
    if len(xs) < 3:
        return None
    sd = statistics.stdev(xs)
    if sd == 0:
        return 0.0 if statistics.mean(xs) > 0 else 1.0
    t = statistics.mean(xs) / (sd / math.sqrt(len(xs)))
    return 1 - statistics.NormalDist().cdf(t)


# ------------------------------------------------------------------ hypotheses
def _resolved_breaks(evs):
    return [e for e in evs if e["b"] == "B" and e["f"] in ("R", "C")]


def _split(rows, pred, hit):
    a = [r for r in rows if pred(r)]
    b = [r for r in rows if not pred(r)]
    return sum(hit(r) for r in a), len(a), sum(hit(r) for r in b), len(b)


def h3_rows(evs: List[Dict], thr_break: float = THR_BREAK) -> List[Dict]:
    return [e for e in evs if e["b"] == "B" and e["drb"] is not None and e["drb"] <= thr_break
            and e["e1"] is not None and e["sa"] is not None and e["sa"] >= MIN_STOP_ATR and e["tw"] is not None]


def analyse_events(evs: List[Dict], thr_touch: float = THR_TOUCH, thr_break: float = THR_BREAK) -> Dict:
    flow_t = lambda e: e["drt"] is not None and e["drt"] <= thr_touch
    flow_b = lambda e: e["drb"] is not None and e["drb"] <= thr_break
    resolved = [e for e in evs if e["b"] in ("B", "R") and e["drt"] is not None]
    breaks = [e for e in _resolved_breaks(evs) if e["drb"] is not None]
    res, p = {}, {}

    h1 = _split(resolved, flow_t, lambda e: e["b"] == "B")
    p["H1"], res["H1"] = two_prop(*h1), {"break_rate_flagged": h1[0] / h1[1] if h1[1] else None, "n_flagged": h1[1],
                                         "break_rate_other": h1[2] / h1[3] if h1[3] else None, "n_other": h1[3]}
    h2 = _split(breaks, flow_b, lambda e: e["f"] == "R")
    p["H2"], res["H2"] = two_prop(*h2), {"follow_rate_flagged": h2[0] / h2[1] if h2[1] else None, "n_flagged": h2[1],
                                         "follow_rate_other": h2[2] / h2[3] if h2[3] else None, "n_other": h2[3]}

    rows = h3_rows(evs, thr_break)
    net = [e["e1"] for e in rows]
    stress = [e["e1s"] for e in rows if e["e1s"] is not None]
    gross = [e["e1"] + COST_PTS / (e["sa"] * e["a"]) for e in rows]
    diff = [e["e1"] - e["tw"] for e in rows]
    p["H3"] = one_sided_p_positive(diff)
    res["H3"] = {"n": len(rows), "mean_net_R": statistics.mean(net) if net else None,
                 "ci95_net_R": boot_mean_ci(net) if len(net) > 2 else None,
                 "mean_stress_R": statistics.mean(stress) if stress else None,
                 "mean_gross_R": statistics.mean(gross) if gross else None,
                 "mean_twin_R": statistics.mean([e["tw"] for e in rows]) if rows else None,
                 "mean_diff_vs_twins_R": statistics.mean(diff) if diff else None,
                 "p_net_positive": one_sided_p_positive(net)}

    touched = [e for e in evs if e["b"] in ("B", "R") and e["drt"] is not None]
    h4 = _split(touched, lambda e: flow_t(e) and e["cab"], lambda e: e["b"] == "R")
    p["H4"], res["H4"] = two_prop(*h4), {"reject_rate_absorption": h4[0] / h4[1] if h4[1] else None, "n_absorption": h4[1],
                                         "reject_rate_other": h4[2] / h4[3] if h4[3] else None, "n_other": h4[3]}

    ctx = [e for e in breaks if e["s20"] == "1" and e["e200"] == "1" and e["rv15"] == "1"]
    h5 = _split(ctx, flow_b, lambda e: e["f"] == "R")
    p["H5"], res["H5"] = two_prop(*h5), {"follow_rate_flagged": h5[0] / h5[1] if h5[1] else None, "n_flagged": h5[1],
                                         "follow_rate_other": h5[2] / h5[3] if h5[3] else None, "n_other": h5[3]}

    moves = sorted(e["rb"] for e in breaks if e["rb"] is not None)
    if len(moves) >= 3:
        c1, c2 = moves[len(moves) // 3], moves[2 * len(moves) // 3]
        strata = []
        for lo, hi in ((-math.inf, c1), (c1, c2), (c2, math.inf)):
            s = [e for e in breaks if e["rb"] is not None and lo <= e["rb"] < hi]
            strata.append(_split(s, flow_b, lambda e: e["f"] == "R"))
        p["H6"] = cmh(strata)
        res["H6"] = {"move_tercile_cuts": [c1, c2], "strata": strata}
    else:
        p["H6"], res["H6"] = None, {"note": "too few breaks"}

    adj = holm(p)
    h3 = res["H3"]
    h3_pass = (h3["n"] >= MARKS["n"] and h3["mean_net_R"] is not None and h3["mean_net_R"] >= MARKS["net_R"]
               and h3["mean_stress_R"] is not None and h3["mean_stress_R"] >= MARKS["stress_R"]
               and h3["mean_gross_R"] is not None and h3["mean_gross_R"] >= MARKS["gross_R"]
               and adj["H3"] is not None and adj["H3"] < MARKS["holm_p"])
    return {"hypotheses": res, "p_raw": p, "p_holm": adj, "H3_meets_marks": bool(h3_pass),
            "counts": {"touches": len(evs), "resolved_touches": len(resolved), "resolved_breaks": len(breaks)}}


# ------------------------------------------------------------------ funded-account layer
def units_from_e1(rows: Iterable[Dict[str, str]], shift_R: float = 0.0):
    """E1 broker trades -> account_sim TradeUnits (MNQ, 1 contract, ticks). shift_R moves each trade's result by
    -shift_R x its stop distance (the zero-edge baseline)."""
    from src.paper_execution.account_sim import TradeUnit

    units = []
    for t in pair_trades(rows):
        es = _col(t["entry"], "signal")
        if not es.startswith("E1|"):
            continue
        kv = _kv(es)
        fill = float(_col(t["entry"], "price usd", "price"))
        exit_px = float(_col(t["exit"], "price usd", "price"))
        stop_ticks = max(1, round((float(kv["st"]) - fill) / TICK))
        gross = round((fill - exit_px) / TICK - shift_R * stop_ticks)
        try:
            dd_usd = abs(float(_col(t["exit"], "drawdown usd", "drawdown", "adverse excursion usd") or 0))
        except KeyError:
            dd_usd = 0.0
        dd_usd = max(dd_usd, max(0.0, (exit_px - fill) * 20.0))   # at least the realised adverse move (NQ $20/point)
        adverse = max(0, round(dd_usd / 5.0))             # NQ quantity 1: $5 per tick
        session = _col(t["entry"], "date and time", "date/time")[:10]
        units.append(TradeUnit(signal_id=_col(t["entry"], "trade number", "trade #"), session=session, side=-1,
                               stop_ticks=stop_ticks, gross_ticks=gross, adverse_ticks=adverse, quantity=1,
                               liquidity_cap=None, tick_value_cents=MNQ_TICK_CENTS))
    return units


def funded_grid(sessions: List[str], units, rules: dict, *, draws: int = 1000, block: int = 5, seed: int = 20261201) -> List[Dict]:
    from src.paper_execution.account_sim import block_resample
    from src.research.mnq_qqqflow_funded import lifecycle

    out = []
    for size_label in ("100K", "300K"):
        for policy in ("FLEX", "DAILY"):
            for den in (16, 12, 8):
                obs = lifecycle(sessions, units, rules, size_label=size_label, policy=policy, mode="scaled", risk_fraction_den=den)
                sims = [lifecycle(s, u, rules, size_label=size_label, policy=policy, mode="scaled", risk_fraction_den=den)
                        for s, u in block_resample(sessions, units, block=block, seed=seed, draws=draws)]
                net = sorted(r["net_cash_cents"] / 100 for r in sims)
                out.append({"account": size_label, "policy": policy, "risk": f"DD/{den}", "observed": obs,
                            "p_pass": sum(r["evaluations_passed"] > 0 for r in sims) / len(sims),
                            "p_payout": sum(r["payouts"] > 0 for r in sims) / len(sims),
                            "median_net_usd": net[len(net) // 2], "p5_net_usd": net[int(0.05 * len(net))],
                            "mean_net_usd": sum(net) / len(net), "p_net_positive": sum(x > 0 for x in net) / len(net)})
    return out


def choose_account(grid: List[Dict]) -> Dict:
    """Pre-declared choice: highest median net cash, ties broken by P(net > 0)."""
    return max(grid, key=lambda r: (r["median_net_usd"], r["p_net_positive"]))


def g8(real: Dict, baseline: Dict) -> Dict:
    lift = real["p_pass"] - baseline["p_pass"]
    return {"p_pass": real["p_pass"], "baseline_p_pass": baseline["p_pass"], "lift": lift, "passes": lift >= G8_MIN_LIFT}
