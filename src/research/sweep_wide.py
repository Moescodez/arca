"""SWEEP-WIDE v1: reference engine (owner approved 2026-12-01). Mirrors tradingview/pine/arca_sweep_wide_recorder_v1.pine
line for line, and parses/scores the owner's TradingView export.

Signals, ATR, the 15m trend label, prior levels and roll handling are C2-SWEEP-15M's (src/research/c2_sweep15m.py,
parity-checked 212/212 against the frozen engine); this module changes only what happens after a signal:
- Picks: per side and session, the first signal that fills (any trend; the 15m trend is kept as a label only).
  Entry = next 5m open if within close +/- 0.25 ATR, else GAP_SKIP (the side stays open for a later signal).
- Stops (two pre-declared widths): sweep-bar extreme - 1 tick - k x ATR(14) at the signal bar, k in {0.5, 1.0},
  rounded a tick away from the trade. RISK_NONPOS if the entry is at or beyond the k = 0.5 stop.
- Exits: 2R target, or hold to the 15:55 bar's open. Stop first when stop and target share a bar.
- Trials: S05_2R, S05_CL, S10_2R, S10_CL. R = (direction x (exit - entry) - cost) / risk.
- Twins: 100 causal random entries per trade at or after the real entry bar, same direction; for each k the stop is
  the same ATR multiple (risk_k / signal ATR) times the ATR at the bar before the twin entry; same exits; Park-Miller
  seeded by date and side (as C2 and ORB-BOX-PRIOR).
"""
from __future__ import annotations

import math
import statistics
from collections import Counter
from typing import Dict, Iterable, List, Sequence

from src.research import c2_sweep15m as C2
from src.research.orb_box_prior import lcg

TICK = C2.TICK
COSTS = C2.COSTS
N_TWINS = 100
KS = (0.5, 1.0)
TRIALS = ("S05_2R", "S05_CL", "S10_2R", "S10_CL")


def _sim(O, H, L, e: int, d: int, entry: float, stop: float, risk: float, end: int) -> tuple:
    """One entry, both exits. Returns (px_2R, why_2R, px_close, why_close)."""
    target = entry + d * 2 * risk
    p2 = w2 = pc = wc = None
    for j in range(e, end):
        hit = (L[j] <= stop) if d > 0 else (H[j] >= stop)
        if hit:
            px = min(stop, O[j]) if d > 0 else max(stop, O[j])
            if p2 is None:
                p2, w2 = px, "S"
            if pc is None:
                pc, wc = px, "S"
            break
        if p2 is None and ((H[j] >= target + TICK) if d > 0 else (L[j] <= target - TICK)):
            p2, w2 = (max(target, O[j]) if d > 0 else min(target, O[j])), "T"
    if p2 is None:
        p2, w2 = O[end], "C"
    if pc is None:
        pc, wc = O[end], "C"
    return p2, w2, pc, wc


class Engine(C2.Engine):
    """C2's bar handling and signals; SWEEP-WIDE picks, stops, exits and twins."""

    def _finalise(self):
        B, d8 = self.bars, self.sess
        protected = 20221101 <= d8 <= 20241031 or d8 >= 20260103
        if protected or not (self.emit_from <= d8 <= self.emit_to):
            return
        O, H, L, A, M = B["O"], B["H"], B["L"], B["A"], B["m"]
        end = M.index(955) if 955 in M else len(O) - 1
        ym = d8 // 100
        self.census[(ym, "sweeps")] += len(self.signals)
        for side in (1, -1):
            for s in [s for s in self.signals if s["d"] == side]:
                d, j = side, s["j"]
                e = j + 1
                rec = {"date": d8, "d": d, "j": j, "atr": s["atr"], "htf": s["htf"], "status": "OK"}
                limit = C2.tick_toward(s["c"] + d * 0.25 * s["atr"], d)
                stops = [C2.tick_toward(s["x"] - d * TICK - d * k * s["atr"], d) for k in KS]
                rec.update(limit=limit, stop05=stops[0], stop10=stops[1])
                if e >= end:
                    rec["status"] = "NO_ENTRY_BAR"
                elif d * (limit - O[e]) < -1e-9:
                    rec.update(status="GAP_SKIP", entry=O[e])
                elif d * (O[e] - stops[0]) <= 1e-9:
                    rec.update(status="RISK_NONPOS", entry=O[e])
                if rec["status"] != "OK":
                    self.census[(ym, "skips")] += 1
                    self.out.append(rec)
                    continue
                self.census[(ym, "trades")] += 1
                entry = O[e]
                risks = [d * (entry - st) for st in stops]
                best = max([d * ((H[k] if d > 0 else L[k]) - entry) for k in range(e, end)] + [d * (O[end] - entry), 0.0])
                rec.update(entry=entry, risk05=risks[0], risk10=risks[1], best=best)
                for kk, (st, rk) in enumerate(zip(stops, risks)):
                    p2, w2, pc, wc = _sim(O, H, L, e, d, entry, st, rk, end)
                    for t, px, why in ((TRIALS[2 * kk], p2, w2), (TRIALS[2 * kk + 1], pc, wc)):
                        pts = d * (px - entry)
                        rec[t + "_why"] = why
                        rec[t + "_r"] = (pts - self.cost) / rk
                        rec[t + "_rs"] = (pts - self.stress) / rk
                        rec[t + "_g"] = pts / rk
                        rec[t + "_cap"] = pts / best if best > 0 else None
                mult = [rk / s["atr"] for rk in risks]
                seed = (d8 * 2 + (1 if d > 0 else 2)) % 2147483647
                ps = end - e
                sums = {t: 0.0 for t in TRIALS}
                tn = 0
                for _ in range(self.n_twins):
                    seed = lcg(seed)
                    i = e + seed % ps
                    o2 = O[i]
                    r2s = [mu * A[i - 1] for mu in mult]
                    if min(r2s) <= 0:
                        continue
                    for kk, r2 in enumerate(r2s):
                        p2, _, pc, _ = _sim(O, H, L, i, d, o2, o2 - d * r2, r2, end)
                        sums[TRIALS[2 * kk]] += (d * (p2 - o2) - self.cost) / r2
                        sums[TRIALS[2 * kk + 1]] += (d * (pc - o2) - self.cost) / r2
                    tn += 1
                for t in TRIALS:
                    rec[t + "_tw"] = sums[t] / tn if tn else None
                rec["tn"] = tn
                self.out.append(rec)
                break                                   # the side's first filled signal is its trade


def run_bars(rows: Iterable[tuple], market: str = "NQ", emit_from: int = 0, emit_to: int = 99999999,
             n_twins: int = N_TWINS, roll_sessions: Iterable[int] = ()) -> List[dict]:
    eng = Engine(market, emit_from, emit_to, n_twins, roll_sessions)
    for r in rows:
        eng.feed(*r)
    eng.finish()
    return eng.out


# ------------------------------------------------------------------ export parsing and scoring
def events_from_export(rows: Iterable[Dict[str, str]], market: str = "NQ") -> List[dict]:
    """One marker trade per event; everything is in its entry comment 'W|...' (the exit comment is M_EXIT)."""
    from src.research.mnq_qqqflow_analysis import _col, pair_trades
    cost, stress = COSTS[market]
    out = []
    for t in pair_trades(rows):
        es = _col(t["entry"], "signal")
        if not es.startswith("W|"):
            continue
        x = C2._kv(es)
        rec = {"date": int(x["d8"]), "d": int(x["dir"]), "j": int(x["j"]), "htf": int(x["htf"]), "status": x.get("st", "OK"),
               "entry": C2._f(x.get("en")), "best": C2._f(x.get("best")), "tn": int(x.get("tn", "0") or 0), "market": market,
               "risk05": C2._f(x.get("rk5")), "risk10": C2._f(x.get("rk10"))}
        for i, t in enumerate(TRIALS, 1):
            r = C2._f(x.get(f"r{i}"))
            risk = rec["risk05"] if t.startswith("S05") else rec["risk10"]
            rec[f"{t}_r"], rec[f"{t}_tw"], rec[f"{t}_why"] = r, C2._f(x.get(f"t{i}")), x.get(f"w{i}")
            if r is not None and risk:
                pts = r * risk + cost
                rec[f"{t}_rs"] = (pts - stress) / risk
                rec[f"{t}_g"] = pts / risk
                rec[f"{t}_cap"] = pts / rec["best"] if rec["best"] else None
        out.append(rec)
    return out


def score(events: Sequence[dict]) -> dict:
    """Per trial on traded events: net, stress, gross R; win rate; streak; drawdown; capture; cost share; longs/shorts;
    paired one-sided test against twins; Holm over the four trials."""
    from src.research.mnq_qqqflow_analysis import holm
    ok = sorted([e for e in events if e["status"] == "OK" and e.get("S05_2R_r") is not None],
                key=lambda e: (e["date"], e.get("market", ""), e["d"]))
    res, p = {}, {}
    mean = statistics.mean
    for t in TRIALS:
        r = [e[f"{t}_r"] for e in ok]
        diff = [e[f"{t}_r"] - e[f"{t}_tw"] for e in ok if e.get(f"{t}_tw") is not None]
        eq = peak = dd = 0.0
        streak = worst = 0
        for v in r:
            eq += v
            peak = max(peak, eq)
            dd = max(dd, peak - eq)
            streak = streak + 1 if v < 0 else 0
            worst = max(worst, streak)
        caps = [e[f"{t}_cap"] for e in ok if e.get(f"{t}_cap") is not None]
        rk = "risk05" if t.startswith("S05") else "risk10"
        share = [COSTS[e.get("market", "NQ")][0] / e[rk] for e in ok if e.get(rk)]
        side = lambda s: [e[f"{t}_r"] for e in ok if e["d"] == s]
        res[t] = {"n": len(r), "net_R": mean(r) if r else None,
                  "stress_R": mean([e[f"{t}_rs"] for e in ok]) if r else None,
                  "gross_R": mean([e[f"{t}_g"] for e in ok]) if r else None,
                  "win_rate": sum(v > 0 for v in r) / len(r) if r else None,
                  "worst_losing_streak": worst, "max_drawdown_R": dd, "total_R": sum(r),
                  "capture_median": statistics.median(caps) if caps else None,
                  "cost_share_median": statistics.median(share) if share else None,
                  "long": {"n": len(side(1)), "net_R": mean(side(1)) if side(1) else None},
                  "short": {"n": len(side(-1)), "net_R": mean(side(-1)) if side(-1) else None},
                  "twin_mean_R": mean([e[f"{t}_tw"] for e in ok if e.get(f"{t}_tw") is not None]) if diff else None,
                  "diff_vs_twins_R": mean(diff) if diff else None}
        if len(diff) >= 3 and statistics.stdev(diff) > 0:
            tstat = mean(diff) / (statistics.stdev(diff) / math.sqrt(len(diff)))
            p[t] = 1 - statistics.NormalDist().cdf(tstat)
        else:
            p[t] = None
    adj = holm(p)
    best = max(TRIALS, key=lambda t: (res[t]["net_R"] if res[t]["net_R"] is not None else -1e9))
    b = res[best]
    promote = bool(b["n"] >= 200 and b["net_R"] >= 0.10 and b["stress_R"] >= 0.05 and b["gross_R"] >= 0.15
                   and adj[best] is not None and adj[best] < 0.05)
    return {"trials": res, "p_raw": p, "p_holm": adj, "best_trial": best, "promote_to_confirmation": promote,
            "counts": {"events": len(events), "traded": len(ok), "by_status": dict(Counter(e["status"] for e in events))}}
