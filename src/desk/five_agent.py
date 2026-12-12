"""Arca 5-Agent Trading Desk v1 (configs/arca_desk_v1.json): deterministic agents over the owner's own inputs.

Sleeve A only. Offline: nothing is fetched, no network library is imported, no broker is touched. Every figure comes
from the owner's input file, the existing CYBORG-LEADER-v1 watchlist report, or the configs. The desk is a checklist
and a journal (evidence label DISCRETIONARY_PROCESS_UNTESTED), not a strategy and not evidence of an edge.

Agents
  1 Catalyst      day: grade overnight catalysts A+..C-; swing: earnings-window hard flag, revisions, catalysts
  2 Regime/Trend  day: SPY/QQQ tone, gap vs ATR, RVOL, levels, Trade Day / No-Trade Day gate;
                  swing: 50/60-DMA > 200-DMA, RS vs SPY, pullback in ATR and %, range contraction vs ATR14
  3 Execution     day: shares = floor(min(fixed $, 1% account) / (0.25 x ATR14)), capped only by the IML cushion;
                  swing: 30-60+ DTE ~70-delta ITM call checklist, bought at the ask, R = full premium + fees;
                  v1.1: a share-sized alternative on the same budget (size_shares_swing)
  4 Red team      exactly three reasons to skip, plus the sector-overlap check on open swings
  5 Auditor       append-only, hash-chained journal of taken AND skipped setups; rule-following kept apart from P&L
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from src.desk.risk import max_loss

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "configs/arca_desk_v1.json"
WATCHLIST = ROOT / "configs/desk_watchlist.json"
RISK_CONFIG = ROOT / "configs/desk_risk_v1.json"
CYBORG_REPORTS = ROOT / "reports/cyborg/leader_v1"
SCHEMA = "arca.desk.journal.v1"
GRADES = ["A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-"]


def load(path: Path) -> Dict[str, Any]:
    return json.loads(Path(path).read_text())


def grade_at_least(g: str, floor: str) -> bool:
    return g in GRADES and GRADES.index(g) <= GRADES.index(floor)


# ---------------------------------------------------------------- Agent 1: catalysts
CATALYST_BASE = {"earnings_beat_raise": 6, "guidance_raise": 5, "ma_target": 6, "fda_approval": 6, "earnings_beat": 4,
                 "contract_win": 3, "upgrade": 3, "product_launch": 2, "sector_sympathy": 1, "macro": 1, "none": 0,
                 "earnings_miss": 0, "guidance_cut": 0, "downgrade": 0, "offering": 0}


def grade_catalyst(c: Dict[str, Any]) -> Dict[str, Any]:
    """Score 0..8 -> A+..C-. Base by type, +1 confirmed primary source (8-K / press release / FDA letter), +1 fresh
    (released since the prior close), +1 large surprise, -2 rumour or unconfirmed, -1 already priced (gap > 3 ATR)."""
    kind = c.get("type", "none")
    if kind not in CATALYST_BASE:
        raise ValueError(f"unknown catalyst type: {kind}")
    s = CATALYST_BASE[kind]
    s += 1 if c.get("confirmed_source") else -2
    s += 1 if c.get("fresh", True) else 0
    s += 1 if c.get("large_surprise") else 0
    s -= 1 if c.get("already_priced") else 0
    s = max(0, min(8, s))
    return {"type": kind, "score": s, "grade": GRADES[8 - s], "bearish_type": kind in ("earnings_miss", "guidance_cut",
                                                                                       "downgrade", "offering")}


# ---------------------------------------------------------------- Agent 2 (day): regime and structure
def tone(last: float, open_: float, prev_close: float) -> int:
    """-2..+2: sign(last - prior close) + sign(last - 09:30 open)."""
    return int(math.copysign(1, last - prev_close) if last != prev_close else 0) + \
        int(math.copysign(1, last - open_) if last != open_ else 0)


def day_stock_checks(s: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    atr = float(s["atr14"])
    gap_atr = (s["open"] - s["prev_close"]) / atr
    rvol = s["vol_5m"] / s["avg_vol_5m_14d"] if s.get("avg_vol_5m_14d") else None
    entry = float(s.get("entry", s["or5_high"] + 0.01))
    levels = [x for x in s.get("resistance_levels", []) if x > entry]
    room_atr = (min(levels) - entry) / atr if levels else None
    fails = []
    if s["open"] <= cfg["min_price_usd"]:
        fails.append("price at or below the minimum")
    if gap_atr < cfg["min_gap_atr"]:
        fails.append(f"gap {gap_atr:.2f} ATR below {cfg['min_gap_atr']} (not in play on the long side)")
    if rvol is None or rvol < cfg["min_rvol_5m"]:
        fails.append(f"5-minute RVOL {rvol if rvol is None else round(rvol, 2)} below {cfg['min_rvol_5m']}")
    if not s["or5_close"] > s["open"]:
        fails.append("09:30-09:35 bar did not close above the open")
    if room_atr is not None and room_atr < cfg["min_room_to_level_atr"]:
        fails.append(f"resistance {room_atr:.2f} ATR above entry")
    flags = [f"extended gap {gap_atr:.2f} ATR"] if gap_atr > cfg["extended_gap_atr"] else []
    return {"gap_atr": round(gap_atr, 3), "rvol_5m": None if rvol is None else round(rvol, 2), "entry": round(entry, 2),
            "room_to_level_atr": None if room_atr is None else round(room_atr, 2), "fails": fails, "flags": flags,
            "pass": not fails}


def market_gate(mkt: Dict[str, Any], cfg: Dict[str, Any], n_candidates: int) -> Dict[str, Any]:
    reasons = []
    for e in mkt.get("macro", []):
        if e.get("blocking"):
            reasons.append(f"blocking macro event: {e.get('name')} {e.get('time_et', '')}".strip())
    ready = [k for k in ("SPY", "QQQ") if k in mkt and all(mkt[k].get(f) is not None for f in ("last", "open", "prev_close"))]
    pending = [k for k in ("SPY", "QQQ") if k in mkt and k not in ready]
    tones = {k: tone(mkt[k]["last"], mkt[k]["open"], mkt[k]["prev_close"]) for k in ready}
    if len(tones) == 2 and all(v <= -2 for v in tones.values()):
        reasons.append("SPY and QQQ both below the prior close and the open (risk-off for long-only)")
    spy = mkt.get("SPY", {})
    if spy.get("atr14") and "SPY" in ready:
        g = abs(spy["open"] - spy["prev_close"]) / spy["atr14"]
        if g > cfg["index_max_gap_atr"]:
            reasons.append(f"SPY gap {g:.2f} ATR above {cfg['index_max_gap_atr']} (dislocated open)")
    if not pending and n_candidates == 0:
        reasons.append("no stock passed agents 1-2")
    if reasons:
        verdict = "NO_TRADE_DAY"
    elif pending:      # v1.1: before 09:30 the open is unknown, so the gate cannot pass yet
        verdict = "PENDING_OPEN"
        reasons.append(f"{' and '.join(pending)} open not available yet: rerun after 09:35")
    else:
        verdict = "TRADE_DAY"
    return {"verdict": verdict, "reasons": reasons, "tone": tones}


# ---------------------------------------------------------------- Agent 3 (day): Sosnoff sizer and IML cushion
def size_day(entry: float, atr14: float, cfg: Dict[str, Any], account: float, *, open_notional: float = 0.0) -> Dict[str, Any]:
    """shares = floor(risk / stop), risk = min(fixed $, risk_pct_max x account), stop = stop_atr_mult x ATR14.
    No caller can pass a size. The only reduction is the deterministic Intraday Margin Level cushion cap."""
    if not (entry > 0 and atr14 > 0 and account > 0):
        raise ValueError("entry, atr14 and account must be positive")
    risk = min(cfg["fixed_dollar_risk_usd"], cfg["risk_pct_max"] * account)
    stop = cfg["stop_atr_mult"] * atr14
    shares = math.floor(risk / stop + 1e-9)
    lev, cush = cfg["intraday_leverage"], cfg["iml_min_cushion_pct"] / 100

    def cushion(q: int) -> float:
        return 1 - ((open_notional + q * entry) / lev) / account
    capped = False
    if shares > 0 and cushion(shares) < cush:
        shares = max(0, math.floor(((1 - cush) * account * lev - open_notional) / entry))
        capped = True
    return {"risk_usd": round(risk, 2), "risk_pct_of_account": round(risk / account * 100, 3),
            "below_min_risk_pct": risk < cfg["risk_pct_min"] * account, "stop_distance": round(stop, 4),
            "stop_price": round(entry - stop, 2), "stop_bps": round(stop / entry * 1e4, 1), "shares": shares,
            "position_risk_usd": round(shares * stop, 2), "notional_usd": round(shares * entry, 2),
            "iml_cushion_pct": round(cushion(shares) * 100, 2), "size_capped_by_iml": capped,
            "verdict": "SIZED" if shares > 0 else "REJECTED_ZERO_SHARES"}


# ---------------------------------------------------------------- Agent 2 (swing): CTA trend and pullback filter
def sma(x: Sequence[float], n: int) -> Optional[float]:
    return sum(x[-n:]) / n if len(x) >= n else None


def pct_change(x: Sequence[float], n: int) -> Optional[float]:
    """Plain n-session return in percent (relative strength only; not used as an oscillator)."""
    return (x[-1] / x[-1 - n] - 1) * 100 if len(x) > n and x[-1 - n] > 0 else None


def atr(bars: Sequence[Dict[str, float]], n: int) -> Optional[float]:
    """Simple mean of the last n true ranges (needs n + 1 bars). Bars: {'h', 'l', 'c'} oldest -> newest."""
    if len(bars) < n + 1:
        return None
    tr = [max(b["h"], p["c"]) - min(b["l"], p["c"]) for p, b in zip(bars[-n - 1:-1], bars[-n:])]
    return sum(tr) / n


def trend_filter(bars: Sequence[Dict[str, float]], spy: Optional[Sequence[float]], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """CTA trend plus a pullback measured in ATR and percent; no RSI, MACD or ROC (owner, 2026-12-10).
    Bars oldest -> newest from the owner's own export; every value uses only the last bar and before.
      trend:       SMA50 > SMA200 and SMA60 > SMA200; close > SMA200; close > SMA50 (v1.1, owner 2026-12-11: a close
                   below the 50-DMA already meets the swing exit rule, so it cannot be an entry)
      strength:    63-session return minus SPY's > 0
      pullback:    (20-session high - close) / ATR14 inside pullback_atr_band, and <= pullback_pct_max % off that high
      contraction: ATR5 / ATR14 <= contraction_atr_ratio_max (5-session range also reported in ATR14)"""
    need = cfg["slow_sma"] + 1
    if len(bars) < need:
        return {"status": "NEEDS_INPUT", "reason": f"needs {need} daily bars (h, l, c), got {len(bars)}"}
    closes = [b["c"] for b in bars]
    f50, f60 = (sma(closes, n) for n in cfg["fast_sma"])
    s200 = sma(closes, cfg["slow_sma"])
    lb = cfg["rs_lookback"]
    rs = None
    if spy is not None and len(spy) > lb:
        rs = pct_change(closes, lb) - pct_change(spy, lb)
    a14 = atr(bars, cfg["atr_window"])
    w = cfg["contraction_window"]
    a5 = atr(bars, w)
    hi = max(b["h"] for b in bars[-cfg["high_lookback"]:])
    pull_atr = (hi - closes[-1]) / a14
    pull_pct = (1 - closes[-1] / hi) * 100
    rng_atr = (max(b["h"] for b in bars[-w:]) - min(b["l"] for b in bars[-w:])) / a14
    lo, up = cfg["pullback_atr_band"]
    checks = {"sma50_over_sma200": f50 > s200, "sma60_over_sma200": f60 > s200, "close_above_sma200": closes[-1] > s200,
              "close_above_sma50": closes[-1] > f50,      # owner 2026-12-11: the swing exit fires on a close below the 50-DMA
              "rs_vs_spy_positive": rs is not None and rs > 0,
              "pullback_in_atr_band": lo <= pull_atr <= up and pull_pct <= cfg["pullback_pct_max"],
              "range_contracting": a5 / a14 <= cfg["contraction_atr_ratio_max"]}
    return {"status": "PASS" if all(checks.values()) else "FAIL", "checks": checks,
            "values": {"sma50": round(f50, 4), "sma60": round(f60, 4), "sma200": round(s200, 4),
                       "rs_vs_spy_pct": None if rs is None else round(rs, 2), "atr14": round(a14, 4),
                       "pullback_atr": round(pull_atr, 2), "pullback_pct": round(pull_pct, 2),
                       "atr5_to_atr14": round(a5 / a14, 3), "range5_atr": round(rng_atr, 2), "high20": hi,
                       "close": closes[-1]}}


# ---------------------------------------------------------------- Agent 1 (swing): earnings and calendar
def earnings_flag(next_earnings: Optional[str], planned_exit: date, today: date) -> Dict[str, Any]:
    if not next_earnings:
        return {"status": "BLOCK", "reason": "next earnings date unknown: enter it before any entry"}
    d = date.fromisoformat(next_earnings)
    if today <= d <= planned_exit:
        return {"status": "BLOCK", "reason": f"earnings {d} fall inside the hold (to {planned_exit}): IV-crush risk"}
    return {"status": "OK", "next_earnings": str(d)}


# ---------------------------------------------------------------- Agent 3 (swing): options structurer
def pick_contract(chain: List[Dict[str, Any]], today: date, cfg: Dict[str, Any], hv20: Optional[float],
                  fees: Dict[str, Any], account: float, spot: Optional[float] = None) -> Dict[str, Any]:
    """Calls only. Keeps DTE in [dte_min, dte_hard_max], delta in band, spread and OI gates, IV/HV sanity; picks the
    smallest |delta - target|, preferring DTE <= dte_target_max. Bought at the ask; R = full premium + fees."""
    budget = cfg["sleeve_risk_pct_max"] * account
    kept, rejected = [], []
    for c in chain:
        why = []
        if c.get("right", "C") != "C":
            why.append("not a call")
        dte = (date.fromisoformat(c["expiry"]) - today).days
        if not cfg["dte_min"] <= dte <= cfg["dte_hard_max"]:
            why.append(f"DTE {dte}")
        lo, hi = cfg["delta_band"]
        if not lo <= c["delta"] <= hi:
            why.append(f"delta {c['delta']}")
        mid = (c["bid"] + c["ask"]) / 2
        spr = (c["ask"] - c["bid"]) / mid * 100 if mid > 0 and c["bid"] > 0 else float("inf")
        if spr > cfg["max_spread_pct_of_mid"]:
            why.append(f"spread {spr:.1f}% of mid")
        if c.get("open_interest", 0) < cfg["min_open_interest"]:
            why.append(f"OI {c.get('open_interest', 0)}")
        if hv20 and c.get("iv") and c["iv"] / hv20 > cfg["max_iv_to_hv"]:
            why.append(f"IV/HV {c['iv'] / hv20:.2f}")
        if not c.get("quote_time"):
            why.append("no quote time")
        if spot is not None and c["strike"] >= spot:
            why.append("not in the money")
        if spot is not None and c["ask"] < spot - c["strike"] - 1e-9:
            why.append("ask below intrinsic: stale or wrong quote")
        (rejected if why else kept).append({**c, "dte": dte, "spread_pct": round(spr, 2), "why": why})
    if not kept:
        return {"status": "NO_CONTRACT", "rejected": [(r.get("expiry"), r.get("strike"), r["why"]) for r in rejected]}
    kept.sort(key=lambda c: (c["dte"] > cfg["dte_target_max"], abs(c["delta"] - cfg["delta_target"]), c["dte"]))
    best = kept[0]
    one = max_loss("long_call", 1, premium=best["ask"], fees=fees)["max_loss_usd"]
    q = 0
    while max_loss("long_call", q + 1, premium=best["ask"], fees=fees)["max_loss_usd"] <= budget:
        q += 1
    return {"status": "SIZED" if q else "REJECTED_OVER_BUDGET", "contract": {k: best[k] for k in
            ("expiry", "strike", "bid", "ask", "delta", "dte", "spread_pct", "quote_time") if k in best},
            "fill_assumption": "bought at the ask, sold at the bid; mid is reference only",
            "r_per_contract_usd": one, "budget_usd": round(budget, 2), "contracts": q,
            "premium_stop": round(best["ask"] * (1 - cfg["premium_stop_pct"] / 100), 2),
            "stop_rule": f"exit on a daily close below the 50-DMA or premium -{cfg['premium_stop_pct']:.0f}%",
            "time_exit": f"exit at {cfg['time_exit_dte']} DTE or after {cfg['max_hold_sessions']} sessions, whichever first"}


def size_shares_swing(close: float, sma50: float, atr14: float, cfg: Dict[str, Any], fb: Dict[str, Any],
                      account: float) -> Dict[str, Any]:
    """v1.1 share-sized alternative beside the call check (configs/arca_desk_fetch_v1_1.json share_fallback).
    Same risk budget as the option leg (sleeve_risk_pct_max x account). Stop at the 50-DMA, the swing exit line, but
    never closer than min_stop_atr x ATR14; shares = floor(budget / stop distance), capped by max notional."""
    if not (close > 0 and atr14 > 0 and account > 0):
        raise ValueError("close, atr14 and account must be positive")
    budget = cfg["sleeve_risk_pct_max"] * account
    base = {"budget_usd": round(budget, 2), "fill_assumption": "bought at the ask; the close is a reference only"}
    if close <= sma50:
        return {**base, "status": "REJECTED_BELOW_50DMA", "shares": 0,
                "reason": "close at or below the 50-DMA: the swing exit rule is already met"}
    stop_dist = max(close - sma50, fb["min_stop_atr"] * atr14)
    by_risk = math.floor(budget / stop_dist + 1e-9)
    by_notional = math.floor(fb["max_notional_pct_of_account"] / 100 * account / close + 1e-9)
    shares = min(by_risk, by_notional)
    return {**base, "status": "SIZED" if shares > 0 else "REJECTED_ZERO_SHARES", "shares": shares,
            "stop_price": round(close - stop_dist, 2), "stop_distance": round(stop_dist, 4),
            "stop_basis": "50-DMA" if close - sma50 >= fb["min_stop_atr"] * atr14 else f"{fb['min_stop_atr']} x ATR14 floor",
            "position_risk_usd": round(shares * stop_dist, 2), "notional_usd": round(shares * close, 2),
            "capped_by_notional": by_notional < by_risk,
            "stop_rule": "exit on a daily close below the stop price (50-DMA basis)",
            "time_exit": f"exit after {cfg['max_hold_sessions']} sessions"}


# ---------------------------------------------------------------- Agent 4: red team
def red_team(concerns: List[str], generic: Sequence[str]) -> List[str]:
    """Exactly three bullets: the setup's own concerns first, then generic ones."""
    out = list(dict.fromkeys(concerns))[:3]
    for g in generic:
        if len(out) == 3:
            break
        if g not in out:
            out.append(g)
    return out


DAY_GENERIC = ["Untested process: SIP-ORB5-SLIPCENSUS-v2 measured poor fills on opening-range stop-limit entries (2026-12-11)",
               "Opening-range breakouts fail often; a fill near the high can stop out within minutes",
               "Gap and RVOL can fade after 10:00 when the opening flow is done"]
SWING_GENERIC = ["Untested process: CYBORG ranking is RULE_SCREEN_UNTESTED; leaders can mean-revert",
                 "A 70-delta call still loses most of its premium on a fast 10% drawdown",
                 "Market-wide risk-off would hit every open long at once"]


def sector_overlap(ticker: str, open_swings: List[Dict[str, Any]], sectors: Dict[str, str], max_same: int) -> Dict[str, Any]:
    sec = sectors.get(ticker)
    same = [o["ticker"] for o in open_swings if sec and sectors.get(o["ticker"]) == sec]
    return {"sector": sec or "UNKNOWN", "open_in_sector": same, "breach": len(same) + 1 > max_same,
            "open_swings": len(open_swings)}


# ---------------------------------------------------------------- Agent 5: journal
def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def journal_read(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    prev = "0" * 64
    for i, r in enumerate(rows):
        body = {k: v for k, v in r.items() if k != "sha256"}
        if r.get("seq") != i + 1 or r.get("prev_sha256") != prev or _sha(body) != r.get("sha256"):
            raise ValueError(f"journal chain broken at line {i + 1}: the file was edited")
        prev = r["sha256"]
    return rows


DECISIONS = {"TAKEN", "SKIPPED", "CLOSED"}


def journal_log(path: Path, *, mode: str, ticker: str, decision: str, rules_followed: bool, broken_rules: Sequence[str] = (),
                bear_case: Sequence[str] = (), setup: str = "", grade: str = "", book: str = "PAPER",
                pnl_usd: Optional[float] = None, r_multiple: Optional[float] = None, note: str = "",
                now: Optional[datetime] = None) -> Dict[str, Any]:
    if mode not in ("day", "swing"):
        raise ValueError("mode must be day or swing")
    if decision not in DECISIONS:
        raise ValueError(f"decision must be one of {sorted(DECISIONS)}")
    if book not in ("LIVE", "PAPER"):
        raise ValueError("book must be LIVE or PAPER")
    if grade and grade not in GRADES:
        raise ValueError(f"grade must be one of {GRADES}")
    broken = [b for b in broken_rules if b.strip()]
    if not rules_followed and not broken:
        raise ValueError("a rule-breaking entry must name the broken rule(s)")
    if rules_followed and broken:
        raise ValueError("rules_followed and broken_rules contradict each other")
    bear = [b for b in bear_case if b.strip()]
    if decision == "TAKEN" and len(bear) != 3:
        raise ValueError("a TAKEN entry needs exactly three red-team bullets")
    if decision != "CLOSED" and (pnl_usd is not None or r_multiple is not None):
        raise ValueError("P&L belongs on the CLOSED entry only")
    rows = journal_read(path)
    body = {"schema": SCHEMA, "seq": len(rows) + 1, "prev_sha256": rows[-1]["sha256"] if rows else "0" * 64,
            "recorded_at": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"), "book": book, "mode": mode,
            "ticker": ticker.upper(), "decision": decision, "setup": setup, "grade": grade,
            "process": {"rules_followed": rules_followed, "broken_rules": broken},
            "outcome": {"pnl_usd": pnl_usd, "r_multiple": r_multiple}, "bear_case": bear, "note": note}
    row = {**body, "sha256": _sha(body)}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")
    return row


def journal_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Process score and P&L side by side, never blended."""
    dec = [r for r in rows if r["decision"] in ("TAKEN", "SKIPPED")]
    closed = [r for r in rows if r["decision"] == "CLOSED"]
    pnl = [r["outcome"]["pnl_usd"] for r in closed if r["outcome"]["pnl_usd"] is not None]
    broke = {}
    for r in rows:
        for b in r["process"]["broken_rules"]:
            broke[b] = broke.get(b, 0) + 1
    return {"entries": len(rows), "taken": sum(r["decision"] == "TAKEN" for r in rows),
            "skipped": sum(r["decision"] == "SKIPPED" for r in rows), "closed": len(closed),
            "rule_following_rate": round(sum(r["process"]["rules_followed"] for r in dec) / len(dec), 3) if dec else None,
            "broken_rules": broke, "pnl_usd_total": round(sum(pnl), 2) if pnl else None,
            "small_sample": len(closed) < 30}


def open_swings(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    held: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        if r["mode"] != "swing":
            continue
        if r["decision"] == "TAKEN":
            held[r["ticker"]] = r
        elif r["decision"] == "CLOSED":
            held.pop(r["ticker"], None)
    return list(held.values())


# ---------------------------------------------------------------- CYBORG input
def latest_cyborg(reports: Path = CYBORG_REPORTS) -> Optional[Dict[str, Any]]:
    files = sorted(reports.glob("watchlist_*.json"))
    return load(files[-1]) | {"_file": str(files[-1].relative_to(ROOT)) if files[-1].is_relative_to(ROOT) else str(files[-1])} \
        if files else None
