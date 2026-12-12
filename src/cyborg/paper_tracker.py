"""The registered forward paper trial CYBORG-PAPER-TRACKER-v1 (Sleeve A, one trial): the whole rule, in one file.

Question: do the clear Top-10 names of the CYBORG-LEADER-v1 list, bought when they break the prior-day high, earn a
positive mean R after costs, and more than the same rule earns on the other liquid uptrend names of the same lists?
No edge is claimed. A paper result is development-level at most: nothing can be promoted or traded from the answer.

Every figure is a pure function of two things: the lists recorded in the tracker ledger before their session's daily
bar existed (src/cyborg/paper_ledger.py), and the stored daily bars from the list's own session on. The levels (prior
high, prior low, ATR20) are the ones on the recorded list; they are never recomputed from later data.

One candidate, on the list's own session (configs/cyborg_paper_tracker_v1.json, frozen):
- entry: the session's high is above the prior-day high. Fill = the prior-day high, or the open if it opens above.
- risk unit: entry fill minus the prior-day low, floored at 0.25 x ATR20.
- entry session's low at or below the prior-day low: the bar cannot say which came first, so the trade is a full
  loss, R = min(-1, the priced result), flagged BOTH_LEVELS_ENTRY_DAY.
- later sessions, in this order: a trail exit pending from the previous close fills at the open; a low at or below the
  prior-day low fills there, or at the open if lower; the last session of the entry's calendar week exits at its close;
  a close below (highest of the entry fill and every earlier close since entry) - 1.5 x ATR20 exits at the next open.
- slippage: 5 bps on each side, and every result again at 10.
- one open trade per ticker in each book. A missing bar or a split ends the trade as unusable; it is counted, never
  filled in.

Benchmarks: the same rule on every other uptrend name of the list (the pool book), and each Top-10 name held from the
session's open to the close of the week's last session (the direction-only baseline).

Sample: the first 100 entries on clear names from timely lists ranked by the interim rule, by session then rank.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

import numpy as np

from src.cyborg import rules, screen

TRIAL = "CYBORG-PAPER-TRACKER-v1"
CONFIG = rules.ROOT / "configs/cyborg_paper_tracker_v1.json"
ENTERED = ("CLOSED", "OPEN", "NO_DATA_AFTER_ENTRY", "SPLIT_AFTER_ENTRY")        # the breakout happened
UNSEEN = ("NO_ENTRY_BAR", "INVALID_LEVELS", "SPLIT_AT_ENTRY", "NO_DATA_AFTER_ENTRY", "SPLIT_AFTER_ENTRY")
LABELS = ("PAPER_SUPPORTED_DEVELOPMENT_ONLY", "RULE_POSITIVE_RANK_NOT_SHOWN", "NOT_SUPPORTED", "INSUFFICIENT_SAMPLE",
          "INTEGRITY_LIMITED", "RUNNING_INTERIM_DESCRIPTIVE_NO_VERDICT")


def load(path: Path = CONFIG) -> dict[str, Any]:
    return json.loads(Path(path).read_text())


def sha(path: Path = CONFIG) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------------ the list

def group(pre_earnings_note: Any) -> str:
    """clear: the list's earnings note says no warning inside the 21-45 day window. Anything else is a warning name,
    an unread filing included."""
    return "clear" if str(pre_earnings_note or "").startswith("no warning inside") else "warning"


def week_end(session: date, cfg: Mapping[str, Any]) -> date:
    """The last session of the calendar week (Monday to Friday) that holds `session`."""
    monday = session - timedelta(days=session.weekday())
    return rules.sessions(monday, monday + timedelta(days=4), cfg)[-1]


def timely(for_session: date, recorded_at: datetime, store_last_session: Optional[date], p: Mapping[str, Any]) -> bool:
    """Was the list recorded while its session's bar could not be known to the store? The store held no bar for the
    session, and the clock was before the hour at which that session's bars become final."""
    hh, mm = (int(x) for x in p["timely"]["eod_ready_et"].split(":"))
    cutoff = datetime.combine(for_session, time(hh, mm), tzinfo=rules.ET)
    return store_last_session is not None and store_last_session < for_session and recorded_at.astimezone(rules.ET) < cutoff


def in_rule(lst: Mapping[str, Any], p: Mapping[str, Any]) -> bool:
    """Is this list one the trial judges: ranked by the registered rule, under the registered rule set, inside the dates?"""
    s, d = p["screen"], p["lists"]
    return (lst.get("rules_sha256") == s["rules_sha256"] and lst.get("ranking_mode") == s["ranking_mode"]
            and d["first_session"] <= str(lst.get("for_session")) <= d["last_session"])


# ------------------------------------------------------------------------------------------------ one trade

def _bar(panel: screen.Panel, i: int, k: int) -> Optional[tuple[float, float, float, float]]:
    vals = tuple(float(a[i, k]) for a in (panel.o, panel.h, panel.l, panel.c))
    return vals if all(np.isfinite(v) and v > 0 for v in vals) else None


def _closed(raw: float, exit_raw: float, unit: float, kind: str, exit_session: date, flags: list[str], p: Mapping[str, Any],
            full_loss: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"status": "CLOSED", "kind": kind, "exit_session": exit_session.isoformat(), "exit_price": round(exit_raw, 4),
                           "flags": flags}
    for name, pct, bps in (("r", "pct", p["costs"]["slippage_bps"]), ("r_stress", "pct_stress", p["costs"]["slippage_bps_stress"])):
        s = float(bps) / 1e4
        buy, sell = raw * (1 + s), exit_raw * (1 - s)
        r = (sell - buy) / unit
        out[name] = round(min(r, -1.0) if full_loss else r, 4)
        out[pct] = round(100 * (sell / buy - 1), 4)
    return out


def trade(row: Mapping[str, Any], session: date, panel: Optional[screen.Panel], splits: Iterable[Mapping[str, Any]], t: int,
          p: Mapping[str, Any], cfg: Mapping[str, Any]) -> dict[str, Any]:
    """One name of the list for `session`, followed on the stored bars up to row t. Rows after t are never read."""
    sym = str(row["ticker"]).upper()
    try:
        high, low, atr = float(row["prior_day_high"]), float(row["prior_day_low"]), float(row["atr20"])
    except (KeyError, TypeError, ValueError):
        return {"status": "INVALID_LEVELS"}
    if not (np.isfinite([high, low, atr]).all() and low > 0 and high > low and atr > 0):
        return {"status": "INVALID_LEVELS"}
    if panel is None or session not in panel.days or panel.index(session) > t:
        return {"status": "PENDING"}
    if sym not in panel.tickers:
        return {"status": "NO_ENTRY_BAR"}
    k, i0 = panel.column(sym), panel.index(session)
    known = rules.session_on_or_before(session - timedelta(days=1), cfg)            # the session the levels are from
    if screen.split_factor(splits, sym, known, session) != 1.0:
        return {"status": "SPLIT_AT_ENTRY"}
    bar = _bar(panel, i0, k)
    if bar is None:
        return {"status": "NO_ENTRY_BAR"}
    o, h, l, c = bar
    if not h > high:
        return {"status": "NO_BREAKOUT"}
    raw = max(o, high)
    unit = max(raw - low, float(p["risk_unit"]["floor_atr_fraction"]) * atr)
    flags = (["R_FLOORED"] if unit > raw - low else []) + (["GAP_ENTRY_AT_OPEN"] if o > high else [])
    end = week_end(session, cfg)
    base = {"entry_session": session.isoformat(), "entry_price": round(raw, 4), "risk_unit": round(unit, 4), "week_end": end.isoformat()}
    if l <= low:
        return {**base, **_closed(raw, low, unit, "INVALIDATION", session, flags + ["BOTH_LEVELS_ENTRY_DAY"], p, full_loss=True)}
    if session >= end:
        return {**base, **_closed(raw, c, unit, "TIME_EXIT", session, flags, p)}
    ref, dist = raw, float(p["trail"]["atr_multiple"]) * atr
    pending = c < ref - dist
    ref = max(ref, c)
    for i in range(i0 + 1, t + 1):
        d = panel.days[i]
        if screen.split_factor(splits, sym, known, d) != 1.0:
            return {**base, "status": "SPLIT_AFTER_ENTRY", "flags": flags}
        bar = _bar(panel, i, k)
        if bar is None:
            return {**base, "status": "NO_DATA_AFTER_ENTRY", "missing_session": d.isoformat(), "flags": flags}
        o, h, l, c = bar
        if pending:
            return {**base, **_closed(raw, o, unit, "TRAIL_STOP", d, flags, p)}
        if l <= low:
            return {**base, **_closed(raw, min(o, low), unit, "INVALIDATION", d, flags, p)}
        if d >= end:
            return {**base, **_closed(raw, c, unit, "TIME_EXIT", d, flags, p)}
        pending = c < ref - dist
        ref = max(ref, c)
    return {**base, "status": "OPEN", "flags": flags}


def plain(row: Mapping[str, Any], session: date, panel: Optional[screen.Panel], splits: Iterable[Mapping[str, Any]], t: int,
          p: Mapping[str, Any], cfg: Mapping[str, Any]) -> dict[str, Any]:
    """The direction-only baseline for one name: bought at the session's open, sold at the close of the week's last session."""
    sym = str(row["ticker"]).upper()
    if panel is None or session not in panel.days or panel.index(session) > t:
        return {"status": "PENDING"}
    end = week_end(session, cfg)
    if sym not in panel.tickers:
        return {"status": "NO_ENTRY_BAR"}
    k, i0 = panel.column(sym), panel.index(session)
    first = _bar(panel, i0, k)
    if first is None:
        return {"status": "NO_ENTRY_BAR"}
    if end not in panel.days or panel.index(end) > t:
        return {"status": "OPEN", "week_end": end.isoformat()}
    known = rules.session_on_or_before(session - timedelta(days=1), cfg)
    if screen.split_factor(splits, sym, known, end) != 1.0:
        return {"status": "SPLIT_AFTER_ENTRY"}
    last = _bar(panel, panel.index(end), k)
    if last is None:
        return {"status": "NO_DATA_AFTER_ENTRY"}
    s = float(p["costs"]["slippage_bps"]) / 1e4
    buy, sell = first[0] * (1 + s), last[3] * (1 - s)
    return {"status": "CLOSED", "week_end": end.isoformat(), "pct": round(100 * (sell / buy - 1), 4)}


# ------------------------------------------------------------------------------------------------ every list

def run(lists: Sequence[Mapping[str, Any]], panel: Optional[screen.Panel], splits: Iterable[Mapping[str, Any]], p: Mapping[str, Any],
        cfg: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Every recorded list in session order: the Top-10 book, the pool book and the plain baseline.
    Each list carries for_session, candidates, pool, timely and in_rule. One open trade per ticker in each book.
    Lists outside the sample (late, or ranked by another rule) keep books of their own: they never block a counted name."""
    by_ticker: dict[str, list[Mapping[str, Any]]] = {}
    for sp in splits:
        by_ticker.setdefault(str(sp.get("ticker", "")).upper(), []).append(sp)
    t = len(panel.days) - 1 if panel is not None else -1
    out: dict[str, list[dict[str, Any]]] = {"top10": [], "pool": [], "plain": []}
    busy: dict[tuple[str, bool], dict[str, date]] = {}
    for lst in sorted(lists, key=lambda x: str(x["for_session"])):
        session = date.fromisoformat(str(lst["for_session"]))
        common = {"for_session": session.isoformat(), "timely": bool(lst["timely"]), "in_rule": bool(lst["in_rule"])}
        stored = panel is not None and session in panel.days
        for book, rows in (("top10", lst["candidates"]), ("pool", lst["pool"])):
            for n, row in enumerate(rows, 1):
                sym = str(row["ticker"]).upper()
                rec = {**common, "book": book, "ticker": sym, "rank": int(row.get("rank", n))}
                if book == "top10":
                    rec.update(group=str(row["group"]), post_earnings=bool(row.get("post_earnings")))
                mine = busy.setdefault((book, common["timely"] and common["in_rule"]), {})
                held = mine.get(sym)
                if stored and held is not None and held >= session:
                    rec["status"] = "SKIPPED_OPEN_TRADE"
                else:
                    res = trade(row, session, panel, by_ticker.get(sym, ()), t, p, cfg)
                    rec.update(res)
                    if res["status"] in ENTERED:                # busy to its exit; while unknown, to the week's last session
                        mine[sym] = date.fromisoformat(res.get("exit_session") or res["week_end"])
                out[book].append(rec)
        for row in lst["candidates"]:
            sym = str(row["ticker"]).upper()
            out["plain"].append({**common, "book": "plain", "ticker": sym, "rank": int(row["rank"]), "group": str(row["group"]),
                                 **plain(row, session, panel, by_ticker.get(sym, ()), t, p, cfg)})
    return out


# ------------------------------------------------------------------------------------------------ figures

def summary(recs: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Counts and plain averages for one group of candidates. Descriptive: no test."""
    recs = list(recs)
    entered = [r for r in recs if r["status"] in ENTERED]
    closed = [r for r in entered if r["status"] == "CLOSED"]
    missed = sum(r["status"] == "NO_BREAKOUT" for r in recs)
    out: dict[str, Any] = {"candidates": len(recs), "pending": sum(r["status"] == "PENDING" for r in recs),
                           "skipped_open_trade": sum(r["status"] == "SKIPPED_OPEN_TRADE" for r in recs),
                           "unseen": sum(r["status"] in UNSEEN for r in recs), "entries": len(entered), "no_breakout": missed,
                           "breakout_rate_pct": round(100 * len(entered) / (len(entered) + missed), 1) if entered or missed else None,
                           "closed": len(closed), "open": sum(r["status"] == "OPEN" for r in entered),
                           "both_levels_entry_day": sum("BOTH_LEVELS_ENTRY_DAY" in r.get("flags", []) for r in closed),
                           "r_floored": sum("R_FLOORED" in r.get("flags", []) for r in closed)}
    if closed:
        r, rs = np.array([x["r"] for x in closed]), np.array([x["r_stress"] for x in closed])
        out.update(wins=int((r > 0).sum()), win_rate_pct=round(100 * float((r > 0).mean()), 1), mean_r=round(float(r.mean()), 4),
                   median_r=round(float(np.median(r)), 4), sd_r=round(float(r.std(ddof=1)), 4) if len(r) > 1 else None,
                   mean_r_stress=round(float(rs.mean()), 4), mean_pct=round(float(np.mean([x["pct"] for x in closed])), 4),
                   exits={k: sum(x["kind"] == k for x in closed) for k in ("INVALIDATION", "TRAIL_STOP", "TIME_EXIT")})
    return out


def plain_summary(recs: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    recs = list(recs)
    closed = [r["pct"] for r in recs if r["status"] == "CLOSED"]
    return {"candidates": len(recs), "closed": len(closed), "mean_pct": round(float(np.mean(closed)), 4) if closed else None,
            "up_share_pct": round(100 * float(np.mean(np.array(closed) > 0)), 1) if closed else None}


def max_concurrent(recs: Iterable[Mapping[str, Any]], through: Optional[str] = None) -> int:
    """The most trades open on one session. An open trade counts to `through` (the last stored session)."""
    spans = [(r["entry_session"], r.get("exit_session") or through or r["week_end"]) for r in recs if r["status"] in ENTERED]
    return max((sum(a <= d <= b for a, b in spans) for d, _ in spans), default=0)


def primary(top: Iterable[Mapping[str, Any]], p: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The sample: the first primary_entries entries on clear names from timely lists the trial judges, by session then rank."""
    s = p["sample"]
    hits = [r for r in top if r["timely"] and r["in_rule"] and r.get("group") == s["primary_group"] and r["status"] in ENTERED]
    return sorted(hits, key=lambda r: (r["for_session"], r["rank"]))[:int(s["primary_entries"])]


def _week(day: str) -> tuple[int, int]:
    return tuple(date.fromisoformat(day).isocalendar()[:2])


def _one_sided_p(sums: np.ndarray, n: int, draws: int, seed: int) -> float:
    """Share of whole-cluster sign flips whose mean is at least the one seen. Small when the mean is reliably above zero."""
    rng = np.random.default_rng(seed)
    flips = rng.choice((-1.0, 1.0), size=(draws, len(sums)))
    return float((1 + np.sum(flips @ sums / n >= sums.sum() / n - 1e-12)) / (1 + draws))


def evaluate(out: Mapping[str, list[dict[str, Any]]], p: Mapping[str, Any], today: date) -> dict[str, Any]:
    """The frozen decision rule. Before the sample is complete the label says so and carries no verdict."""
    s = p["sample"]
    sample = primary(out["top10"], p)
    target, deadline = int(s["primary_entries"]), date.fromisoformat(s["evaluation_deadline"])
    usable = [r for r in sample if r["status"] == "CLOSED"]
    still_open = sum(r["status"] == "OPEN" for r in sample)
    cut = sample[-1]["for_session"] if len(sample) >= target else None            # lists after the 100th entry's session are outside
    seen = [r for r in out["top10"] if r["timely"] and r["in_rule"] and r.get("group") == s["primary_group"]
            and (cut is None or r["for_session"] <= cut)]
    unseen = sum(r["status"] in UNSEEN for r in seen if r["status"] not in ENTERED) + sum(r["status"] in UNSEEN for r in sample)
    coverage = len(usable) / (len(usable) + unseen) if usable or unseen else None
    res: dict[str, Any] = {"trial": TRIAL, "primary_entries": len(sample), "target": target, "usable": len(usable), "open": still_open,
                           "unseen": unseen, "coverage": round(coverage, 4) if coverage is not None else None,
                           "evaluation_deadline": deadline.isoformat()}
    lists_done = today > date.fromisoformat(p["lists"]["last_session"]) + timedelta(days=4)
    if still_open or (len(sample) < target and not lists_done and today <= deadline):
        return {**res, "label": LABELS[5]}
    weeks = sorted({_week(r["entry_session"]) for r in usable})
    res["entry_weeks"] = len(weeks)
    if len(usable) < int(s["min_usable"]) or len(weeks) < int(s["min_entry_weeks"]):
        return {**res, "label": "INSUFFICIENT_SAMPLE", "min_usable": int(s["min_usable"]), "min_entry_weeks": int(s["min_entry_weeks"])}
    if coverage is not None and coverage < float(s["min_coverage"]):
        return {**res, "label": "INTEGRITY_LIMITED", "min_coverage": float(s["min_coverage"])}
    x, xs = np.array([r["r"] for r in usable]), np.array([r["r_stress"] for r in usable])
    idx = np.array([weeks.index(_week(r["entry_session"])) for r in usable])
    alpha, draws, seed = float(s["alpha_one_sided"]), int(s["draws"]), int(s["seed"])
    mean, sd = float(x.mean()), float(x.std(ddof=1))
    p_rule = _one_sided_p(np.bincount(idx, weights=x, minlength=len(weeks)), len(x), draws, seed)
    last = max(r["for_session"] for r in sample)
    pool = [r for r in out["pool"] if r["timely"] and r["in_rule"] and r["status"] == "CLOSED" and r["for_session"] <= last]
    diffs = []
    for w in weeks:
        mine = [r["r"] for r in usable if _week(r["entry_session"]) == w]
        theirs = [r["r"] for r in pool if _week(r["entry_session"]) == w]
        if mine and theirs:
            diffs.append(float(np.mean(mine) - np.mean(theirs)))
    d = np.array(diffs)
    p_rank = _one_sided_p(d, len(d), draws, seed + 1) if len(d) >= int(s["min_entry_weeks"]) else None
    sharpe, sharpe_stress = (mean / sd if sd > 0 else None), (float(xs.mean()) / float(xs.std(ddof=1)) if xs.std(ddof=1) > 0 else None)
    fragile = None if not sharpe or sharpe <= 0 or sharpe_stress is None else bool(sharpe_stress < 0.7 * sharpe)
    rule_ok = mean > 0 and p_rule <= alpha
    rank_ok = p_rank is not None and len(d) > 0 and float(d.mean()) > 0 and p_rank <= alpha
    label = LABELS[0] if rule_ok and rank_ok else LABELS[1] if rule_ok else LABELS[2]
    return {**res, "label": label, "mean_r": round(mean, 4), "sd_r": round(sd, 4), "win_rate_pct": round(100 * float((x > 0).mean()), 1),
            "mean_r_stress": round(float(xs.mean()), 4), "sharpe_per_trade": round(sharpe, 4) if sharpe is not None else None,
            "sharpe_per_trade_stress": round(sharpe_stress, 4) if sharpe_stress is not None else None, "cost_fragile": fragile,
            "p_one_sided_rule": round(p_rule, 5), "pool_trades": len(pool), "weeks_paired_with_pool": len(d),
            "mean_weekly_difference_vs_pool_r": round(float(d.mean()), 4) if len(d) else None,
            "p_one_sided_rank": round(p_rank, 5) if p_rank is not None else None, "alpha_one_sided": alpha,
            "g2_sd_below_5": bool(sd < 5), "max_concurrent_positions": max_concurrent(usable),
            "sleeve_a_max_positions": int(p["sleeve_a_max_positions"])}


def sensitivity(lists: Sequence[Mapping[str, Any]], panel: Optional[screen.Panel], splits: Iterable[Mapping[str, Any]],
                p: Mapping[str, Any], cfg: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Report only: the sample's mean R with half and double the trail multiple and the risk-unit floor. No verdict
    reads these, and a neighbour never replaces the frozen setting."""
    splits, rows = list(splits), []
    for key, section, field in (("trail_atr_multiple", "trail", "atr_multiple"), ("risk_unit_floor_atr_fraction", "risk_unit", "floor_atr_fraction")):
        for value in [p[section][field]] + list(p["sensitivity_report_only"][key]):
            q = {**p, section: {**p[section], field: value}}
            closed = [r for r in primary(run(lists, panel, splits, q, cfg)["top10"], q) if r["status"] == "CLOSED"]
            rows.append({"setting": f"{section}.{field}", "value": value, "frozen": value == p[section][field], "closed": len(closed),
                         "mean_r": round(float(np.mean([r["r"] for r in closed])), 4) if closed else None,
                         "mean_r_stress": round(float(np.mean([r["r_stress"] for r in closed])), 4) if closed else None})
    return rows


def report(out: Mapping[str, list[dict[str, Any]]], p: Mapping[str, Any], today: date, through: Optional[str] = None) -> dict[str, Any]:
    """The tracker table: the groups the owner asked for, the two benchmarks and the state of the sample.
    Only timely lists the trial judges are in the groups; the rest are counted apart."""
    top = [r for r in out["top10"] if r["timely"] and r["in_rule"]]
    pool = [r for r in out["pool"] if r["timely"] and r["in_rule"]]
    flat = [r for r in out["plain"] if r["timely"] and r["in_rule"]]
    groups = {"Top 10, all names": top,
              "Clear names (headline)": [r for r in top if r["group"] == "clear"],
              "Warning names": [r for r in top if r["group"] == "warning"],
              "Rank 1-5": [r for r in top if r["rank"] <= 5],
              "Rank 6-10": [r for r in top if r["rank"] > 5],
              "POST_EARNINGS": [r for r in top if r["post_earnings"]],
              "Not POST_EARNINGS": [r for r in top if not r["post_earnings"]],
              "Benchmark: other uptrend names, same rule": pool}
    outside = [r for r in out["top10"] if not (r["timely"] and r["in_rule"])]
    return {"groups": {k: summary(v) for k, v in groups.items()},
            "plain": {"Top 10, all names": plain_summary(flat), "Clear names": plain_summary([r for r in flat if r["group"] == "clear"])},
            "evaluation": evaluate(out, p, today),
            "max_concurrent_top10": max_concurrent(top, through), "max_concurrent_clear": max_concurrent([r for r in top if r["group"] == "clear"], through),
            "lists": {"counted": len({r["for_session"] for r in top}), "not_counted": sorted({r["for_session"] for r in outside})},
            "outside_the_sample": summary(outside) if outside else None}
