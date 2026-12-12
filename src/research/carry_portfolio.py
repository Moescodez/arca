"""CARRY-PORTFOLIO v1 engine (DRAFT: not frozen, not registered; tested on synthetic data only). Owner decisions D1-D8
(2026-12-02) are in DATA_CHECK_v1.md; C2 defaults to within-class rank weights (D7).

Scope: docs/research/carry_portfolio/SCOPE_v1.md. Data check: DATA_CHECK_v1.md. Only the signal is new; returns, sizing,
costs, statistics and twins come from the frozen TREND-PORTFOLIO v1 engine (src/research/trend_portfolio.py).

Conventions
- Connector pages: claude.ai TradingView `get_ohlcv`, daily, format columns. Bar time `t` is the session OPEN, which for
  futures is the evening before the trade date (CME 17:00 Chicago = 22:00/23:00 UTC; grains 19:00 Chicago). The trade
  date is the UTC date of t + 7 h. Bars after DATA_CUTOFF are dropped on load (the pages end one session late).
- Measurement (proposed, owner's choice D1): carry for month M is measured on the latest trading day of M, among its last
  WINDOW trading days (by the 1! calendar), on which 1! and 2! both have a bar and their closes differ. If none, the
  market has no carry signal from M.
- Carry = (F1 - F2) / F2 x 12 / m. The sign (C1) does not depend on m; the cross-sectional rank (C2) does.
- m comes from the TradingView roll calendar found in the data check: at measurement month M the front contract is the
  first cycle month on or after the next roll month after M (a roll in M itself is treated as done: assumption D3), and
  2! is the next cycle month. ZC's roll rule changed during its history (D2: switch at 2000-01, CALENDAR_CHANGES).
- Signal for holding month H uses the measurement in month H-1 and is traded at the first close of H (the frozen
  engine's `ex`), so nothing after the measurement day is used.
- C1: sign(carry). C2 as approved: rank eligible markets by carry; long the top third, short the bottom third (rounded
  down, at least one each, needs 3+ markets); the middle is not held and does not count in the sizing (assumption D4).
  C2 alternative (D7, LITERATURE_CHECK_v1.md): rank weights within each asset class, Koijen et al. (2018) eq. 19.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from src.research import trend_portfolio as T

DATA_CUTOFF = 20221031            # last trade date allowed in the data check (yyyymmdd)
SESSION_SHIFT = timedelta(hours=7)
WINDOW = 5
TRIALS = ("C1", "C2")
DISCOVERY = (199103, 200912)        # D5
CONFIRMATION = (201001, 202209)

# root: (contract cycle months, months in which TradingView rolls 1!) from DATA_CHECK_v1.md, finding 1
CALENDAR = {
    **{r: ((3, 6, 9, 12), (3, 6, 9, 12)) for r in ("ES", "NQ", "RTY", "YM", "6E", "6J", "6B", "6A", "6C", "6S")},
    **{r: ((3, 6, 9, 12), (2, 5, 8, 11)) for r in ("ZT", "ZF", "ZN", "ZB")},
    **{r: (tuple(range(1, 13)), tuple(range(1, 13))) for r in ("CL", "NG")},
    "GC": ((2, 4, 6, 8, 12), (1, 3, 5, 7, 11)),
    **{r: ((3, 5, 7, 9, 12), (2, 4, 6, 8, 11)) for r in ("SI", "HG", "ZW")},
    "ZS": ((1, 3, 5, 7, 11), (2, 4, 6, 10, 12)),
    "ZC": ((3, 5, 7, 9, 12), (3, 5, 7, 9, 12)),   # to 1999-12; see CALENDAR_CHANGES
}
# D2 (2026-12-02): ZC's TradingView roll months, dated from the TREND recorder exports' monthly roll counts: the contract
# month itself in 1989-1999, Feb/Apr/Jun/Aug/Nov from 2003, an irregular transition in 2000-2002. Fixed rule: switch at
# 2000-01. ZC measurements in 2000-2002 are counted in the report (they only affect C2's annualisation).
CALENDAR_CHANGES = {"ZC": [(200001, ((3, 5, 7, 9, 12), (2, 4, 6, 8, 11)))]}


def calendar(root: str, ym: int):
    cal = CALENDAR[root]
    for start, c in CALENDAR_CHANGES.get(root, []):
        if ym >= start:
            cal = c
    return cal


# ------------------------------------------------------------------ connector pages
def trade_date(t: int) -> int:
    d = datetime.fromtimestamp(t, tz=timezone.utc) + SESSION_SHIFT
    return d.year * 10000 + d.month * 100 + d.day


def load_page(path: str | Path, cutoff: int = DATA_CUTOFF, field: str = "c") -> Dict[int, float]:
    """{trade date yyyymmdd: close (or field "v": volume)} from one saved page, bars after `cutoff` dropped."""
    obj = json.loads(Path(path).read_text())
    bars = obj["bars"]
    if isinstance(bars, dict):
        rows = zip(bars["t"], bars[field])
    else:
        rows = ((b["t"], b[field]) for b in bars)
    out = {}
    for t, c in rows:
        d = trade_date(int(t))
        if d <= cutoff and c is not None:
            out[d] = float(c)
    return out


_NAME = re.compile(r"^(?P<ex>.+?)_(?P<root>[0-9A-Z]{1,3}?)(?P<k>[123])_p(?P<page>\d+)$")


def load_raw_dir(raw: str | Path, cutoff: int = DATA_CUTOFF, field: str = "c") -> Dict[str, Dict[int, Dict[int, float]]]:
    """{root: {1: {d8: close}, 2: {...}}} from files named like CME_MINI_ES1_p1.json (pages merged)."""
    out: Dict[str, Dict[int, Dict[int, float]]] = {}
    for f in sorted(Path(raw).glob("*.json")):
        m = _NAME.match(f.stem)
        if not m:
            continue
        out.setdefault(m["root"], {}).setdefault(int(m["k"]), {}).update(load_page(f, cutoff, field))
    return out


# ------------------------------------------------------------------ measurement and carry
def month_days(series: Dict[int, float], ym: int) -> List[int]:
    return sorted(d for d in series if d // 100 == ym)


def measurement_day(f1: Dict[int, float], f2: Dict[int, float], ym: int, window: int = WINDOW) -> Optional[int]:
    """Latest of the last `window` 1! trading days of month ym where 1! and 2! both have a bar and differ."""
    for d in reversed(month_days(f1, ym)[-window:]):
        if d in f2 and f1[d] != f2[d]:
            return d
    return None


def _next_in_cycle(months: Sequence[int], after: int, strictly: bool) -> int:
    """First month in `months` after `after` (1..12, wrapping); `strictly` excludes `after` itself."""
    for k in range(0 if not strictly else 1, 13):
        mo = (after - 1 + k) % 12 + 1
        if mo in months:
            return mo
    raise ValueError("empty cycle")


def expiry_gap(root: str, ym: int) -> int:
    """Months between the 1! and 2! contracts at a measurement in month ym (assumption D3: a roll in ym is done)."""
    cycle, rolls = calendar(root, ym)
    mo = ym % 100
    nxt_roll = _next_in_cycle(rolls, mo, strictly=True)
    front = _next_in_cycle(cycle, nxt_roll, strictly=False)
    second = _next_in_cycle(cycle, front, strictly=True)
    return (second - front) % 12 or 12


def carry_value(f1: float, f2: float, m: int) -> Optional[float]:
    if f2 is None or f1 is None or f2 <= 0 or m <= 0:
        return None
    return (f1 - f2) / f2 * 12.0 / m


def carry_map(pairs: Dict[str, Dict[int, Dict[int, float]]], months: Sequence[int],
              window: int = WINDOW) -> Dict[str, Dict[int, dict]]:
    """{root: {measurement ym: {"d": day, "carry": value, "m": gap}}} for every month with a valid measurement."""
    out: Dict[str, Dict[int, dict]] = {}
    for root, p in pairs.items():
        if 1 not in p or 2 not in p or root not in CALENDAR:
            continue
        for ym in months:
            d = measurement_day(p[1], p[2], ym, window)
            if d is None:
                continue
            m = expiry_gap(root, ym)
            c = carry_value(p[1][d], p[2][d], m)
            if c is not None:
                out.setdefault(root, {})[ym] = {"d": d, "carry": c, "m": m}
    return out


# ------------------------------------------------------------------ engine records from connector bars (validation)
def detect_rolls(f1: Dict[int, float], f2: Dict[int, float], v1: Dict[int, float], v2: Dict[int, float],
                 root: str, min_jump: float = 2.0, detail: Optional[Counter] = None) -> List[int]:
    """Days on which TradingView's 1! switched contract: exactly one per roll month of the TradingView calendar
    (where the month has data), chosen by the strongest of three signatures, in this order:
      1. identical: the first day of a run where 1! and 2! close identically (1! has rolled onto the contract 2! still
         shows), provided the day before differed;
      2. volume: the day 1! volume jumps most (>= `min_jump` x) toward yesterday's 2! volume;
      3. price: the day on which 1! continues yesterday's 2! better than yesterday's 1! by the widest margin.
    `detail` (a Counter) receives how many rolls each signature placed."""
    days = sorted(f1)
    prev = {b: a for a, b in zip(days, days[1:])}
    by_month: Dict[int, List[int]] = {}
    for b in days[1:]:
        ym = b // 100
        if (ym % 100) in calendar(root, ym)[1] and prev[b] in f2:
            by_month.setdefault(ym, []).append(b)
    out = []
    for ym, cand in sorted(by_month.items()):
        pick, how = None, None
        for b in cand:
            a = prev[b]
            if b in f2 and f1[b] == f2[b] and f1[a] != f2[a]:
                pick, how = b, "identical"
                break
        if pick is None:
            best = None
            for b in cand:
                a = prev[b]
                va, vb, w = v1.get(a) or 0, v1.get(b) or 0, v2.get(a) or 0
                if va > 0 and vb > 0 and w > 0:
                    jump = vb / va
                    if jump >= min_jump and abs(math.log(vb / w)) < abs(math.log(jump)) and (best is None or jump > best[0]):
                        best = (jump, b)
            if best:
                pick, how = best[1], "volume"
        if pick is None:
            best = None
            for b in cand:
                a = prev[b]
                gain = abs(f1[b] - f1[a]) - abs(f1[b] - f2[a])
                if gain > 0 and (best is None or gain > best[0]):
                    best = (gain, b)
            if best:
                pick, how = best[1], "price"
        if pick is not None:
            out.append(pick)
            if detail is not None:
                detail[how] += 1
    return out


def back_adjusted(f1: Dict[int, float], f2: Dict[int, float], rolls: Sequence[int]) -> List[tuple]:
    """(d8, adjusted, raw) per 1! day, additive back-adjustment at each roll day (gap = 2! - 1! on the day before the
    roll), the convention of the TREND recorder (TradingView back-adjustment is additive)."""
    days = sorted(f1)
    rolls = set(rolls)
    prev = {b: a for a, b in zip(days, days[1:])}
    offset, out = 0.0, []
    for d in reversed(days):
        out.append((d, f1[d] + offset, f1[d]))
        if d in rolls and prev.get(d) in f2:
            a = prev[d]
            offset += f2[a] - f1[a]
    return list(reversed(out))


def monthly_records(f1: Dict[int, float], f2: Dict[int, float], rolls: Sequence[int]) -> Dict[int, dict]:
    """{ym: record} in the frozen engine's format (me, ex, sd, rl, nd) via TREND's recorder mirror."""
    return {r["ym"]: {k: r[k] for k in ("me", "ex", "sd", "rl", "nd")}
            for r in T.monthly_from_daily(back_adjusted(f1, f2, rolls))}


# ------------------------------------------------------------------ signals for the frozen engine
def _eligible(data: Dict[str, Dict[int, dict]], sym: str, ym: int) -> bool:
    rec = data.get(sym, {}).get(ym)
    return bool(rec and rec.get("sd") and rec["sd"] > 0 and rec.get("ex") is not None)


def _within_class_ranks(cur: Dict[str, float]) -> Dict[str, float]:
    """Koijen et al. (2018) eq. 19 inside each asset class (the engine's groups): weight = rank - (N+1)/2, scaled so the
    class's mean |weight| is 1 (one unit of risk per market, as in C1). Classes with fewer than 2 markets are skipped;
    equal carry values share their average rank."""
    out: Dict[str, float] = {}
    groups: Dict[str, List[str]] = {}
    for s in cur:
        groups.setdefault(T.CONTRACTS[s][0], []).append(s)
    for g, syms in groups.items():
        n = len(syms)
        if n < 2:
            continue
        order = sorted(syms, key=lambda s: cur[s])
        rank: Dict[str, float] = {}
        i = 0
        while i < n:
            j = i
            while j + 1 < n and cur[order[j + 1]] == cur[order[i]]:
                j += 1
            for k in range(i, j + 1):
                rank[order[k]] = (i + j) / 2 + 1
            i = j + 1
        raw = {s: rank[s] - (n + 1) / 2 for s in syms}
        scale = sum(abs(v) for v in raw.values()) / n
        if scale > 0:
            out.update({s: v / scale for s, v in raw.items() if v != 0})
    return out


def signals(data: Dict[str, Dict[int, dict]], cmap: Dict[str, Dict[int, dict]], months: Sequence[int],
            frac: float = 1.0 / 3.0, c2_mode: str = "within_class_rank") -> Dict[str, Dict[int, Dict[str, float]]]:
    """{trial: {holding ym: {"XX1!": signal}}}. Holding month H uses the carry measured in H-1.
    c2_mode: "within_class_rank" (owner decision D7, 2026-12-02; the default) or "pooled_thirds" (the original scope)."""
    if c2_mode not in ("pooled_thirds", "within_class_rank"):
        raise ValueError(c2_mode)
    sg = lambda x: (x > 0) - (x < 0)
    out = {t: {} for t in TRIALS}
    for ym in months:
        prev = T._shift(ym, 1)
        cur = {f"{r}1!": v[prev]["carry"] for r, v in cmap.items() if prev in v and _eligible(data, f"{r}1!", ym)}
        out["C1"][ym] = {s: float(sg(c)) for s, c in cur.items() if sg(c) != 0}
        out["C2"][ym] = {}
        if c2_mode == "within_class_rank":
            out["C2"][ym] = _within_class_ranks(cur)
        elif len(cur) >= 3:
            k = max(1, int(len(cur) * frac))
            ranked = sorted(cur, key=lambda s: (cur[s], s))
            for s in ranked[:k]:
                out["C2"][ym][s] = -1.0
            for s in ranked[-k:]:
                out["C2"][ym][s] = 1.0
    return out


def evaluate(data: Dict[str, Dict[int, dict]], cmap: Dict[str, Dict[int, dict]], lo: int, hi: int,
             n_twins: int = T.N_TWINS, trend_t1: Optional[Dict[int, float]] = None,
             c2_mode: str = "within_class_rank") -> dict:
    """Both trials on holding months lo..hi with the frozen engine: net, stress, gross, twins (Holm), gates, and the
    report-only friction flag and correlation with TREND T1's monthly returns."""
    from src.research.mnq_qqqflow_analysis import holm
    months = T._months(lo, hi)
    sig = signals(data, cmap, months, c2_mode=c2_mode)
    res, p = {}, {}
    for t in TRIALS:
        net = T.run(data, sig[t], months)
        stress = T.run(data, sig[t], months, cost_mult=2.0)
        s_net, s_str = T.stats(net["months"]), T.stats(stress["months"])
        tw = T.twins_sharpe(data, sig[t], months, n_twins)
        p[t] = (1 + sum(x >= (s_net["sharpe"] if s_net["sharpe"] is not None else -9) for x in tw)) / (len(tw) + 1)
        drop = None
        if s_net["sharpe"] and s_str["sharpe"] is not None and s_net["sharpe"] > 0:
            drop = (s_net["sharpe"] - s_str["sharpe"]) / s_net["sharpe"]
        corr = None
        if trend_t1:
            pairs = [(x["ret"], trend_t1[x["ym"]]) for x in net["months"] if x["n"] > 0 and x["ym"] in trend_t1]
            if len(pairs) > 12:
                a, b = zip(*pairs)
                ma, mb = sum(a) / len(a), sum(b) / len(b)
                cov = sum((x - ma) * (y - mb) for x, y in pairs)
                va, vb = sum((x - ma) ** 2 for x in a), sum((y - mb) ** 2 for y in b)
                corr = cov / math.sqrt(va * vb) if va > 0 and vb > 0 else None
        res[t] = {"net": s_net, "stress": s_str, "gross": T.stats(net["months"], "gross"),
                  "twins_sharpe_p95": sorted(tw)[int(0.95 * len(tw))] if tw else None,
                  "friction_drop_2x_costs": drop, "friction_flag": bool(drop is not None and drop > 0.30),
                  "corr_with_trend_t1": corr,
                  "mean_markets": sum(x["n"] for x in net["months"]) / len(net["months"]) if net["months"] else 0}
    adj = holm(p)
    for t in TRIALS:
        res[t]["p_twins"], res[t]["p_holm"] = p[t], adj[t]
    best = max(TRIALS, key=lambda t: res[t]["net"]["sharpe"] if res[t]["net"]["sharpe"] is not None else -9)
    b = res[best]
    promote = bool((b["net"]["sharpe"] or 0) >= 0.40 and (b["stress"]["sharpe"] or 0) >= 0.25 and b["p_holm"] < 0.05
                   and (b["net"].get("years_positive_share") or 0) >= 0.60)
    return {"window": [lo, hi], "trials": res, "best_trial": best, "promote_to_confirmation": promote}
