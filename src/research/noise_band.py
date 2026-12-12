"""NOISEBAND-NQ-v1 study code (draft; protocol docs/research/noise_band/PROTOCOL_DRAFT_v0.md). Not registered, not run.

Signals follow Zarattini, Aziz & Barbon (2024), with every parameter frozen at the paper's value:
- move m(d, c) = |close of the decision bar for check c / open(09:30) - 1|;
- sigma(d, c) = mean of m over the 14 most recent earlier admitted sessions that have a value at that check, looking
  back at most 20 sessions (fewer than 14 values: no decision);
- Upper = max(open, prior close) * (1 + sigma); Lower = min(open, prior close) * (1 - sigma), where the prior close is
  the last close of the previous admitted session. On a roll session (selected contract differs from the previous
  session's) the prior close belongs to another contract, so both anchors are the session's own open;
- checks at 10:00, 10:30, ..., 15:30; the decision bar is the last bar starting in [c - 30, c - 1];
- target at each check: long if close > max(Upper, VWAP), short if close < min(Lower, VWAP), otherwise flat.

The last line is the paper's entry (outside the band) combined with its trailing stop (band or VWAP, whichever is
tighter). A long whose close is above Upper but below VWAP would be stopped at the same check it entered, so it is
flat here. It is stateless, so each check's target depends only on data available at that check.

Execution: `src.backtest.replay_market_next_open` (next-minute open, slippage against the trader). Nothing here reads
files: callers pass `SessionBars` built from bound, admitted data after registration.
"""
from __future__ import annotations

import math
import random
from bisect import bisect_left
from statistics import mean, pstdev, stdev
from typing import Dict, List, Optional, Sequence

from src.backtest.replay_market_next_open import (MNQ, OPEN_MINUTE, Contract, Intent, SessionBars, execute)

STUDY_ID = "NOISEBAND-NQ-v1"
LOOKBACK = 14
MAX_LOOKBACK_SESSIONS = 20                    # sigma uses the 14 most recent values found within 20 sessions
CHECKS = tuple(range(600, 931, 30))          # 10:00 .. 15:30 ET
T2_FLAT_CHECK = 930                           # T2: go flat at the 15:30 check instead of holding to 15:59


def decision_bar(bars: SessionBars, check: int) -> Optional[int]:
    """Index of the last bar starting in [check - 30, check - 1], or None."""
    j = bisect_left(bars.minutes, check) - 1
    return j if j >= 0 and bars.minutes[j] >= check - 30 else None


def session_open(bars: SessionBars) -> Optional[float]:
    return bars.open[0] if bars.minutes and bars.minutes[0] == OPEN_MINUTE else None


def session_close(bars: SessionBars) -> Optional[float]:
    return bars.close[-1] if bars.minutes else None


def is_roll(prev: SessionBars, cur: SessionBars) -> bool:
    return bool(prev.contract and cur.contract and prev.contract != cur.contract)


def vwap_through(bars: SessionBars, j: int) -> float:
    pv = vol = 0.0
    for k in range(j + 1):
        tp = (bars.high[k] + bars.low[k] + bars.close[k]) / 3.0
        pv += tp * bars.volume[k]
        vol += bars.volume[k]
    if vol > 0:
        return pv / vol
    return sum(bars.close[: j + 1]) / (j + 1)


def moves(bars: SessionBars) -> Dict[int, float]:
    o = session_open(bars)
    out = {}
    if o is None:
        return out
    for c in CHECKS:
        j = decision_bar(bars, c)
        if j is not None:
            out[c] = abs(bars.close[j] / o - 1.0)
    return out


def intents_for_window(sessions: Sequence[SessionBars], variant: str = "T1") -> List[Dict]:
    """Per session: intents plus a record of skipped checks. Uses only sessions before d for sigma and the prior close."""
    if variant not in ("T1", "T2"):
        raise ValueError("variant must be T1 or T2")
    history = [moves(s) for s in sessions]
    out = []
    for d, bars in enumerate(sessions):
        rec = {"session": bars.session, "intents": [], "skipped": []}
        out.append(rec)
        if d < LOOKBACK:
            rec["skipped"].append("WARM_UP")
            continue
        o, prior = session_open(bars), session_close(sessions[d - 1])
        if o is None or prior is None:
            rec["skipped"].append("NO_OPEN_BAR" if o is None else "NO_PRIOR_CLOSE")
            continue
        if is_roll(sessions[d - 1], bars):
            rec["skipped"].append("ROLL_OPEN_ANCHOR")      # recorded, not skipped: anchors use the open only
            prior = o
        top, bottom = max(o, prior), min(o, prior)
        for c in CHECKS:
            if variant == "T2" and c == T2_FLAT_CHECK:
                rec["intents"].append(Intent(c, 0, tag="T2_FLAT"))
                continue
            past = [history[k][c] for k in range(d - 1, max(-1, d - 1 - MAX_LOOKBACK_SESSIONS), -1) if c in history[k]]
            j = decision_bar(bars, c)
            if j is None or len(past) < LOOKBACK:
                rec["skipped"].append(f"{c}:NO_DATA")
                continue
            sigma = mean(past[:LOOKBACK])
            upper, lower = top * (1 + sigma), bottom * (1 - sigma)
            px, vw = bars.close[j], vwap_through(bars, j)
            if px > max(upper, vw):
                rec["intents"].append(Intent(c, 1, px, max(upper, vw), tag=f"{c}"))
            elif px < min(lower, vw):
                rec["intents"].append(Intent(c, -1, px, min(lower, vw), tag=f"{c}"))
            else:
                rec["intents"].append(Intent(c, 0, tag=f"{c}"))
    return out


def run_window(sessions: Sequence[SessionBars], variant: str = "T1", contract: Contract = MNQ, slip_ticks: int = 1) -> Dict:
    trades, unfilled, skipped = [], [], {}
    for rec, bars in zip(intents_for_window(sessions, variant), sessions):
        for s in rec["skipped"]:
            key = s.split(":")[-1]
            skipped[key] = skipped.get(key, 0) + 1
        res = execute(bars, rec["intents"], contract, slip_ticks)
        trades += res["trades"]
        unfilled += res["unfilled"]
    return {"study": STUDY_ID, "variant": variant, "slip_ticks": slip_ticks, "contract": contract.symbol,
            "sessions": len(sessions), "trades": trades, "unfilled": unfilled, "skipped": skipped}


# ---------- benchmark and statistics ----------

def twin_net_R(trade: Dict, side: int, contract: Contract = MNQ, slip_ticks: int = 1) -> float:
    """Same entry and exit bars and R as a real trade, with the given side (random-direction benchmark)."""
    slip = slip_ticks * contract.tick
    entry = trade["entry_open"] + side * slip
    exit_ = trade["exit_raw"] - side * slip
    pnl = (exit_ - entry) * side * contract.point_value - contract.round_turn_fee
    return pnl / (trade["risk_points"] * contract.point_value)


def random_direction_benchmark(trades: Sequence[Dict], draws: int = 1000, seed: int = 20261125,
                               contract: Contract = MNQ, slip_ticks: int = 1) -> Dict:
    if not trades:
        return {"draws": draws, "means": [], "p_value": None}
    actual = mean(t["net_R"] for t in trades)
    rng = random.Random(seed)
    means = []
    for _ in range(draws):
        means.append(mean(twin_net_R(t, rng.choice((-1, 1)), contract, slip_ticks) for t in trades))
    ge = sum(1 for m in means if m >= actual)
    return {"draws": draws, "seed": seed, "actual_mean_net_R": actual, "p_value": (1 + ge) / (1 + draws),
            "percentile": 100.0 * sum(1 for m in means if m < actual) / draws,
            "random_mean_p5": sorted(means)[int(0.05 * draws)], "random_mean_p95": sorted(means)[int(0.95 * draws) - 1]}


def clustered_bootstrap_ci(trades: Sequence[Dict], key: str = "net_R", draws: int = 2000, seed: int = 20261125) -> Optional[List[float]]:
    """95% interval for the mean per trade, resampling whole sessions."""
    by: Dict[str, List[float]] = {}
    for t in trades:
        by.setdefault(t["session"], []).append(t[key])
    groups = list(by.values())
    if len(groups) < 2:
        return None
    rng = random.Random(seed)
    stats = []
    for _ in range(draws):
        pick = [groups[rng.randrange(len(groups))] for _ in groups]
        flat = [x for g in pick for x in g]
        stats.append(sum(flat) / len(flat))
    stats.sort()
    return [stats[int(0.025 * draws)], stats[int(0.975 * draws) - 1]]


def summarize(result: Dict) -> Dict:
    tr = result["trades"]
    out = {"variant": result["variant"], "slip_ticks": result["slip_ticks"], "sessions": result["sessions"],
           "trades": len(tr), "unfilled_entries": len(result["unfilled"]), "skipped": result["skipped"]}
    if len(tr) < 2:
        return out
    net = [t["net_R"] for t in tr]
    sd = stdev(net)
    years: Dict[str, List[float]] = {}
    for t in tr:
        years.setdefault(t["session"][:4], []).append(t["net_R"])
    srt = sorted(net, reverse=True)
    top = srt[: max(1, len(srt) // 20)]
    out.update({
        "mean_frictionless_R": mean(t["frictionless_R"] for t in tr),
        "mean_slippage_R": mean(t["slippage_R"] for t in tr),
        "mean_fee_R": mean(t["fee_R"] for t in tr),
        "mean_net_R": mean(net), "sd_net_R": sd, "t_net": mean(net) / (sd / math.sqrt(len(net))) if sd > 0 else None,
        "hit_rate": sum(1 for x in net if x > 0) / len(net),
        "share_losses_beyond_1R": sum(1 for x in net if x < -1) / len(net),
        "best_5pct_share_of_net": (sum(top) / sum(net)) if sum(net) > 0 else None,
        "long_trades": sum(1 for t in tr if t["side"] == 1), "short_trades": sum(1 for t in tr if t["side"] == -1),
        "by_year_mean_net_R": {y: {"n": len(v), "mean": mean(v)} for y, v in sorted(years.items())},
        "bootstrap_ci95_mean_net_R": clustered_bootstrap_ci(tr),
    })
    return out


def holm(pvalues: Dict[str, float]) -> Dict[str, float]:
    items = sorted(pvalues.items(), key=lambda kv: kv[1])
    m, adj, running = len(items), {}, 0.0
    for i, (k, p) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        adj[k] = running
    return adj


# ---------- condition map C1 (descriptive; features use only data before the session) ----------

def _rsi(closes: Sequence[float], n: int = 5) -> Optional[float]:
    if len(closes) < n + 1:
        return None
    gains = losses = 0.0
    deltas = [b - a for a, b in zip(closes[:-1], closes[1:])]
    gains = sum(max(x, 0) for x in deltas[:n]) / n
    losses = sum(max(-x, 0) for x in deltas[:n]) / n
    for x in deltas[n:]:  # Wilder smoothing
        gains = (gains * (n - 1) + max(x, 0)) / n
        losses = (losses * (n - 1) + max(-x, 0)) / n
    return 100.0 if losses == 0 else 100 - 100 / (1 + gains / losses)


def session_features(sessions: Sequence[SessionBars]) -> Dict[str, Dict]:
    """Prior-day state for each session, from earlier sessions only (plus the session's own 09:30 open for the gap)."""
    ranges = [max(s.high) - min(s.low) if s.minutes else None for s in sessions]
    closes = [session_close(s) for s in sessions]
    out = {}
    for d in range(1, len(sessions)):
        s, p = sessions[d], sessions[d - 1]
        f: Dict[str, Optional[float]] = {}
        last4 = ranges[max(0, d - 4): d]
        f["prior_nr4"] = (len(last4) == 4 and None not in last4 and ranges[d - 1] == min(last4))
        hist = [c for c in closes[max(0, d - 30): d] if c is not None]
        f["prior_rsi5"] = _rsi(hist)
        rets = [math.log(b / a) for a, b in zip(p.close[:-1], p.close[1:]) if a > 0 and b > 0]
        f["prior_realized_vol"] = math.sqrt(sum(r * r for r in rets)) if rets else None
        o, pc = session_open(s), closes[d - 1]
        f["gap"] = (o / pc - 1) if (o is not None and pc) else None
        out[s.session] = f
    return out


def entry_bucket(check: int) -> str:
    return "10:00-11:30" if check <= 690 else ("12:00-13:30" if check <= 810 else "14:00-15:30")


def tercile_cuts(values: Sequence[float]) -> Optional[List[float]]:
    v = sorted(x for x in values if x is not None)
    if len(v) < 3:
        return None
    return [v[len(v) // 3], v[2 * len(v) // 3]]


def condition_map(trades: Sequence[Dict], features: Dict[str, Dict]) -> Dict[str, Dict]:
    """Mean net R by each pre-declared split. Tercile cut points come from the window's own session distribution
    (descriptive only; never used to select on the same data)."""
    sess = list(features.values())
    cuts = {k: tercile_cuts([f[k] for f in sess]) for k in ("prior_rsi5", "prior_realized_vol", "gap")}

    def label(t, split):
        f = features.get(t["session"], {})
        if split == "prior_nr4":
            return str(bool(f.get("prior_nr4")))
        if split == "side":
            return "long" if t["side"] == 1 else "short"
        if split == "entry_time":
            return entry_bucket(t["entry_check"])
        x, c = f.get(split), cuts.get(split)
        if x is None or c is None:
            return "n/a"
        return "low" if x < c[0] else ("mid" if x < c[1] else "high")

    out = {}
    for split in ("prior_nr4", "prior_rsi5", "prior_realized_vol", "gap", "side", "entry_time"):
        groups: Dict[str, List[float]] = {}
        for t in trades:
            groups.setdefault(label(t, split), []).append(t["net_R"])
        out[split] = {g: {"n": len(v), "mean_net_R": mean(v), "sd": pstdev(v)} for g, v in sorted(groups.items())}
    out["_tercile_cuts"] = cuts
    return out
