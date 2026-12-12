"""The registered forward trial CYBORG-LEADER-v1-EXIT-VS-ATR-TRAIL (Sleeve A, one trial): the whole rule, in one file.

Question: on the owner's own long-call entries, do the owner's manual exits capture more or less of the underlying's
move than a passive 1.5 x ATR trailing stop? No edge is claimed and nothing can be promoted from the answer.

Unit: ATR20 of the underlying as of the session before the entry session, recomputed from the stored bars when the
trade is settled (never the figure shown on the plan). For each population trade
    manual   = (contract-weighted underlying price at the owner's exits - underlying price at entry) / ATR20
    baseline = (baseline exit price, less slippage - underlying price at entry) / ATR20
    d        = manual - baseline.
Both legs are frozen in the trade's BASELINE_EXIT journal line, written once after the owner's own exit. The trial
reads only that line: a correction recorded later changes nothing here. At the evaluation every line is settled again
from the journal lines before it and the stored bars (scripts/cyborg/exit_trial_run.py); a line that is not
reproduced exactly is not used.

Population: LIVE trades whose ENTRY line comes after the journal's length at registration and was recorded on or
before ENTRY_CUTOFF, in the order of those lines; the first 50. Membership never depends on a typed time.

Coverage: usable trades / (usable + unseen). Unseen are:
- every population trade the comparison cannot use, whatever the reason: no exit, not settled, no bar, a split, a
  frozen line that is not reproduced, an entry or exit the broker shows differently, an entry journaled later than
  the session after its day, or a contract outside 21-45 days to expiry on its entry day;
- every 21-45 day broker round trip with no LIVE trade;
- every such round trip whose trade was journaled too late to be in the population.
Below MIN_COVERAGE the label is INTEGRITY_LIMITED.

Test: two-sided sign-flip test on the mean of d, flipping whole entry weeks (trades entered in one week share market
days), at 0.10. At least 30 usable trades in at least 15 entry weeks, otherwise INSUFFICIENT_SAMPLE.

Unseen trades and the label: the owner's exits are called better only when no unseen trade was in the owner's control
(a missing bar and a split are the two reasons that are not) and the result is still reached with those filled in as
the worst trade seen, all in one extra week. The baseline is called better only when that is still reached with
every unseen trade filled in as the best trade seen for the owner. Otherwise the label is UNRESOLVED. Filling in the
worst trade seen is not a worst case, because a hidden trade can be worse than any trade shown; that is why the
label in the owner's favour allows no gap the owner could have made.

Evaluated once: when 50 population trades are settled, or after DEADLINE with whatever is settled then.
No run is allowed after ABANDON_AFTER: the outcome is then ABANDONED.

This file and scripts/cyborg/exit_trial_run.py cannot be amended after registration.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

from src.cyborg import rules, screen, universe

TRIAL = "CYBORG-LEADER-v1-EXIT-VS-ATR-TRAIL"
MAX_TRADES, MIN_TRADES, MIN_CLUSTERS = 50, 30, 15
ENTRY_CUTOFF = date(2027, 11, 12)         # a 45-day call entered by then has left the calendar by 2027-12-27
DEADLINE = date(2027, 12, 31)
ABANDON_AFTER = date(2028, 1, 31)
ALPHA = 0.10
MIN_COVERAGE = 0.90                       # usable trades / (usable + trades the comparison cannot see)
NOT_IN_OWNER_CONTROL = ("NO_DATA", "SPLIT_DURING_TRADE")       # every other reason a trade is unseen is the owner's to avoid
DRAWS, SEED = 20000, 20261205
LABELS = ("MANUAL_EXITS_BETTER_UNDERLYING_ATR", "BASELINE_BETTER_UNDERLYING_ATR", "UNRESOLVED", "INSUFFICIENT_SAMPLE",
          "INTEGRITY_LIMITED", "ABANDONED")
ET = rules.ET
# Config values the trial depends on, copied into the spec. They cannot change after registration; the calendar may
# only gain a closure (an unscheduled market holiday or early close), through a recorded amendment.
FROZEN_CONFIG = ("baseline", "guardrails", "options", "screen", "calendar", "universe.extra_banned")
CALENDAR_MAY_GROW = ("nyse_full_holidays", "early_close_13_00_et")


def frozen_config(cfg: Mapping[str, Any]) -> dict[str, Any]:
    out = {}
    for path in FROZEN_CONFIG:
        value: Any = cfg
        for key in path.split("."):
            value = value[key]
        out[path] = value
    return out


def config_drift(cfg: Mapping[str, Any], frozen: Mapping[str, Any]) -> tuple[list[str], dict[str, list[str]]]:
    """(frozen values that differ from the spec's copy, closures added to the calendar since the freeze).
    A calendar that only gained closures is not drift; the closures are returned so that the result can list them."""
    now, moved, added = frozen_config(cfg), [], {}
    for path, was in frozen.items():
        if now.get(path) == was:
            continue
        if path == "calendar" and isinstance(now.get(path), Mapping) and set(now[path]) == set(was):
            cal = now[path]
            fixed = all(cal[k] == was[k] for k in was if k not in CALENDAR_MAY_GROW and k != "source")
            if fixed and all(set(was[k]) <= set(cal[k]) for k in CALENDAR_MAY_GROW):
                added = {k: sorted(set(cal[k]) - set(was[k])) for k in CALENDAR_MAY_GROW if set(cal[k]) - set(was[k])}
                continue
        moved.append(path)
    return moved, added


# ------------------------------------------------------------------------------------------------ the passive leg

def atr_before(panel: screen.Panel, splits: Iterable[Mapping[str, Any]], ticker: str, i0: int, n: int) -> float | None:
    """ATR(n) of `ticker` as of the session before row i0, adjusted for the splits known on that session.
    None when the window is incomplete. Equal to screen.features(...)["atr"] for that session."""
    j = i0 - 1
    if j - n < 0 or ticker.upper() not in panel.tickers:
        return None
    k, as_of = panel.column(ticker), panel.days[j]
    f = np.array([screen.split_factor(splits, ticker, panel.days[i], as_of) for i in range(j - n, j + 1)])
    h, l, c = (a[j - n:j + 1, k] * f for a in (panel.h, panel.l, panel.c))
    if not (np.isfinite(h[1:]).all() and np.isfinite(l[1:]).all() and np.isfinite(c).all()):
        return None
    tr = np.maximum(h[1:] - l[1:], np.maximum(np.abs(h[1:] - c[:-1]), np.abs(l[1:] - c[:-1])))
    return float(tr.mean())


def baseline(ticker: str, entry_price: float, atr: float, multiple: float, start: date, cap: date, panel: screen.Panel,
             splits: Iterable[Mapping[str, Any]], t: int) -> dict[str, Any]:
    """The passive leg for one entry, using sessions up to t (configs/cyborg_leader_v1.json, "baseline").

    Stop = highest of the entry price and every close since entry, through the previous session, minus multiple x ATR.
    A close below the stop exits at the next session's open. Still open at the close of `cap`: exits at that close.
    A split executed after the ATR session ends the comparison for the trade: its prices are no longer comparable."""
    if ticker.upper() not in panel.tickers or start not in panel.days:
        return {"status": "NO_DATA", "detail": "no stored bar for the entry session", "missing_session": start.isoformat()}
    k, i0 = panel.column(ticker), panel.index(start)
    known = panel.days[i0 - 1] if i0 > 0 else start - timedelta(days=1)
    ref, dist = float(entry_price), float(multiple) * float(atr)
    for i in range(i0, t + 1):
        d = panel.days[i]
        if screen.split_factor(splits, ticker, known, d) != 1.0:
            return {"status": "SPLIT_DURING_TRADE", "detail": f"a split was executed by {d}"}
        close = panel.c[i, k]
        if not np.isfinite(close):
            return {"status": "NO_DATA", "detail": f"no stored bar on {d}", "missing_session": d.isoformat()}
        stop = ref - dist
        if d >= cap:
            return {"status": "EXITED", "kind": "TIME_CAP", "trigger_session": d.isoformat(), "exit_session": d.isoformat(),
                    "exit_price": round(float(close), 4), "stop": round(stop, 4)}
        if close < stop:
            if i + 1 > t:
                return {"status": "PENDING_NEXT_OPEN", "trigger_session": d.isoformat(), "stop": round(stop, 4)}
            nxt = panel.days[i + 1]
            if screen.split_factor(splits, ticker, known, nxt) != 1.0:
                return {"status": "SPLIT_DURING_TRADE", "detail": f"a split was executed by {nxt}"}
            op = panel.o[i + 1, k]
            if not np.isfinite(op):
                return {"status": "NO_DATA", "detail": f"no stored bar on {nxt}", "missing_session": nxt.isoformat()}
            return {"status": "EXITED", "kind": "TRAIL_STOP", "trigger_session": d.isoformat(), "exit_session": nxt.isoformat(),
                    "exit_price": round(float(op), 4), "stop": round(stop, 4)}
        ref = max(ref, float(close))
    return {"status": "ACTIVE"}


def settle(trade: Mapping[str, Any], panel: screen.Panel, splits: Iterable[Mapping[str, Any]], cfg: Mapping[str, Any]) -> dict[str, Any] | None:
    """The BASELINE_EXIT payload for one closed trade, or None while it cannot be final yet.

    It freezes everything the trial reads for this trade: the ATR, the entry price, the baseline's exit, and the
    owner's exits as typed, each beside that session's stored close. It is final only when the bars reach the owner's
    last exit, and a missing bar is given a few sessions to arrive before the trade is written off as NO_DATA."""
    splits = list(splits)
    t = len(panel.days) - 1
    as_of, e, sym = panel.days[t], trade["entry"], str(trade["plan"]["underlying"]).upper()
    start, cap, closed = (date.fromisoformat(x) for x in (e["entry_session"], e["exit_by"], trade["closed_session"]))
    if as_of < closed:
        return None
    b, grace = cfg["baseline"], int(cfg["baseline"]["no_data_grace_sessions"])
    col = panel.column(sym) if sym in panel.tickers else None

    def stored(day: str) -> float | None:
        d = date.fromisoformat(day)
        if col is None or d not in panel.days or not np.isfinite(panel.c[panel.index(d), col]):
            return None
        return round(float(panel.c[panel.index(d), col]), 4)

    lv = trade["plan"].get("levels") or {}
    out = {"computed_as_of_session": as_of.isoformat(), "entry_session": start.isoformat(), "exit_by": cap.isoformat(),
           "entry_price": float(e["underlying_at_entry"]), "atr_multiple": float(b["atr_multiple"]),
           "plan_atr20": lv.get("atr20"), "plan_atr_as_of_session": lv.get("as_of_session"),
           "manual": [{"event_id": x["event_id"], "session": x["exit_session"], "quantity": x["quantity"], "reason": x["reason"],
                       "underlying_typed": float(x["underlying_at_exit"]), "stored_close": stored(x["exit_session"])}
                      for x in trade["exits"]]}

    def waited(day: date) -> bool:                     # has a missing bar had `grace` sessions to arrive?
        return sum(d > day for d in panel.days) >= grace

    if col is None or start not in panel.days:
        return {**out, "status": "NO_DATA", "detail": "no stored bar for the entry session"} if start < panel.days[0] or waited(start) else None
    i0 = panel.index(start)
    atr = atr_before(panel, splits, sym, i0, int(cfg["screen"]["atr_window"]))
    if atr is None or atr <= 0:
        return {**out, "status": "NO_DATA", "detail": "the ATR window before the entry session is incomplete"}
    out.update({"atr20": round(atr, 6), "atr_as_of_session": panel.days[i0 - 1].isoformat()})
    leg = baseline(sym, out["entry_price"], out["atr20"], out["atr_multiple"], start, cap, panel, splits, t)
    if leg["status"] in ("ACTIVE", "PENDING_NEXT_OPEN"):
        return None
    if leg["status"] == "NO_DATA":
        return {**out, **leg} if waited(date.fromisoformat(leg["missing_session"])) else None
    if leg["status"] == "EXITED":
        later = max(closed, date.fromisoformat(leg["exit_session"]))
        if screen.split_factor(splits, sym, panel.days[i0 - 1], later) != 1.0:
            leg = {"status": "SPLIT_DURING_TRADE", "detail": f"a split was executed between the ATR session and {later}"}
    return {**out, **leg}


# ------------------------------------------------------------------------------------------------ the sample

def _day(stamp: str) -> date:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(ET).date()


def live_entries(trades: Mapping[str, Mapping[str, Any]], after_seq: int = 0, mode: str = "LIVE") -> list[Mapping[str, Any]]:
    """Every LIVE trade whose ENTRY line comes after `after_seq`, in the order of those lines.
    `mode` "PAPER" reads the paper journal's trades instead, for the owner's paper scorecard only."""
    return sorted((t for t in trades.values() if t["mode"] == mode and t["entry"] and t["entry"]["seq"] > after_seq),
                  key=lambda t: t["entry"]["seq"])


def population(trades: Mapping[str, Mapping[str, Any]], after_seq: int = 0, mode: str = "LIVE") -> list[Mapping[str, Any]]:
    """The first 50 LIVE trades entered after the registration and journaled on or before the entry cutoff.
    Order and membership come from the journal's own line numbers and clock, never from a typed time. An open trade
    holds its place, so a slow loser cannot be skipped."""
    return [t for t in live_entries(trades, after_seq, mode) if _day(t["entry"]["recorded_at"]) <= ENTRY_CUTOFF][:MAX_TRADES]


def ready(trades: Mapping[str, Mapping[str, Any]], today: date, after_seq: int = 0) -> tuple[bool, str]:
    pop = population(trades, after_seq)
    unsettled = [t["trade_id"] for t in pop if not t["baseline_exit"]]
    if today > ABANDON_AFTER:
        return False, f"ABANDONED: no evaluation was run by {ABANDON_AFTER}; none is allowed now"
    if len(pop) >= MAX_TRADES and not unsettled:
        return True, f"{MAX_TRADES} closed live trades, every baseline settled"
    if today > DEADLINE:
        return True, (f"deadline {DEADLINE} passed with {len(pop)} population trades; {len(unsettled)} still open or unsettled "
                      "are dropped and counted against coverage")
    return False, f"{len(pop) - len(unsettled)} of {MAX_TRADES} trades closed and settled; deadline {DEADLINE}"


def pairs(trades: Mapping[str, Mapping[str, Any]], slippage_bps: float, after_seq: int = 0, *, manual_slippage_bps: float = 0.0,
          leg: str = "underlying_typed", exclude: Mapping[str, str] | None = None,
          source: Mapping[str, Any] | None = None, mode: str = "LIVE") -> tuple[list[dict[str, Any]], Counter]:
    """One row per usable trade, from its frozen BASELINE_EXIT line: the two legs and their difference in ATR units.

    `leg` picks the owner's exit price: the typed one (the verdict) or that session's stored close (the cross-check).
    `exclude` maps a trade to the reason the comparison cannot use it (the broker match, a line not reproduced).
    `source` replaces the frozen lines trade by trade (the cross-check on the values as first typed).
    A settled trade is read from its frozen line whatever a later correction did to its status."""
    skip = dict(exclude or {})
    rows, dropped = [], Counter()
    for t in population(trades, after_seq, mode):
        b = t["baseline_exit"] if source is None else source.get(t["trade_id"])
        if not t["baseline_exit"]:
            dropped["EXIT_NOT_RECORDED" if t["status"] != "CLOSED" else "BASELINE_NOT_SETTLED"] += 1
        elif t["trade_id"] in skip:
            dropped[skip[t["trade_id"]]] += 1
        elif not b:
            dropped["NOT_COMPUTABLE_AS_FIRST_TYPED"] += 1
        elif b["status"] != "EXITED":
            dropped[b["status"]] += 1
        elif any(m.get(leg) is None for m in b["manual"]):
            dropped["NO_STORED_CLOSE_AT_OWNER_EXIT"] += 1
        else:
            atr, px = float(b["atr20"]), float(b["entry_price"])
            qty = sum(m["quantity"] for m in b["manual"])
            out_px = sum(m["quantity"] * float(m[leg]) for m in b["manual"]) / qty
            manual = (out_px * (1 - manual_slippage_bps / 1e4) - px) / atr
            base = (float(b["exit_price"]) * (1 - slippage_bps / 1e4) - px) / atr
            start = date.fromisoformat(b["entry_session"])
            last = max(date.fromisoformat(m["session"]) for m in b["manual"])
            iso = start.isocalendar()
            reasons = sorted({m["reason"] for m in b["manual"]})
            rows.append({"trade_id": t["trade_id"], "underlying": t["plan"]["underlying"], "manual_atr": manual, "baseline_atr": base,
                         "d": manual - base, "entry_week": f"{iso[0]}-W{iso[1]:02d}", "entry_month": start.isoformat()[:7],
                         "exit_reason": reasons[0] if len(reasons) == 1 else "mixed", "manual_exit_session": last.isoformat(),
                         "baseline_exit_session": b["exit_session"], "baseline_kind": b["kind"],
                         "manual_hold_days": (last - start).days, "baseline_hold_days": (date.fromisoformat(b["exit_session"]) - start).days,
                         "r_multiple": t.get("r_multiple"), "violations": len(t["violations"]), "config_sha256": t["config_sha256"],
                         "entry_flags": list(t["entry"]["flags"])})
    return rows, dropped


def evaluate(d: Sequence[float], clusters: Sequence[Any], *, alpha: float = ALPHA, min_n: int = MIN_TRADES,
             min_clusters: int = MIN_CLUSTERS, draws: int = DRAWS, seed: int = SEED) -> dict[str, Any]:
    """The frozen decision rule on the paired differences. Signs are flipped, and trades resampled, by whole cluster."""
    x = np.asarray(d, float)
    n = len(x)
    names = sorted(set(clusters), key=str)
    g = len(names)
    if n < min_n or g < min_clusters:
        return {"label": "INSUFFICIENT_SAMPLE", "n": n, "min_n": min_n, "clusters": g, "min_clusters": min_clusters}
    idx = np.array([names.index(c) for c in clusters])
    sums, sizes = np.bincount(idx, weights=x, minlength=g), np.bincount(idx, minlength=g).astype(float)
    rng = np.random.default_rng(seed)
    mean, sd = float(x.mean()), float(x.std(ddof=1))
    flips = rng.choice((-1.0, 1.0), size=(draws, g))
    p = float((1 + np.sum(np.abs(flips @ sums) / n >= abs(mean) - 1e-15)) / (1 + draws))
    pick = rng.integers(0, g, size=(draws, g))
    boot = sums[pick].sum(axis=1) / sizes[pick].sum(axis=1)
    lo, hi = (float(v) for v in np.quantile(boot, [alpha / 2, 1 - alpha / 2]))
    label = "UNRESOLVED" if p > alpha or mean == 0 else LABELS[0] if mean > 0 else LABELS[1]
    return {"label": label, "n": n, "clusters": g, "mean_d_atr": round(mean, 4), "sd_d_atr": round(sd, 4),
            "mean_over_sd": round(mean / sd, 4) if sd > 0 else None, "p_two_sided_cluster_sign_flip": round(p, 5), "alpha": alpha,
            f"cluster_bootstrap_ci_{int(100 * (1 - alpha))}": [round(lo, 4), round(hi, 4)],
            "positive_share": round(float((x > 0).mean()), 4), "draws": draws, "seed": seed}


# ------------------------------------------------------------------------------------------------ coverage

def round_trips(rows: Iterable[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """(long-call round trips, flat to flat; contract symbols that could not be read) from normalized broker fills
    (scripts/research/owner_fills_normalize.py). Each trip carries its exits as {day: contracts}: a sale or an early
    exercise on its fill date; an expiry, or an exercise booked on or after the expiry date, on the contract's expiry
    date. Fills carry no time of day, so a sale and a new purchase of one contract on one day stay one round trip
    (coverage() lets the journal's trades add up to it). A symbol that is not a plain OCC call (an adjusted root,
    after a corporate action), or whose rows carry a date or a quantity that cannot be read, is listed, never guessed."""
    by: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for r in rows:
        if r.get("instrument_type") == "option" and r.get("put_call") == "C" and r.get("action") in ("BTO", "STC", "EXERCISE", "EXPIRE"):
            by[str(r["option_symbol"]).replace(" ", "").upper()].append(r)
    order, out, unparsed = {"BTO": 0, "STC": 1, "EXERCISE": 2, "EXPIRE": 3}, [], []
    for occ, fills in by.items():
        try:
            call = universe.parse_call(occ)
            read = sorted(((date.fromisoformat(str(r["fill_date"])[:10]).isoformat(), order[r["action"]], int(float(r["quantity"])), r["action"])
                           for r in fills))
        except (universe.UniverseError, KeyError, TypeError, ValueError):
            unparsed.append(occ)
            continue
        held, trip = 0, None
        for day, _, q, action in read:
            if action == "BTO":
                if held == 0:
                    trip = {"occ": occ, "underlying": call["root"], "expiry": call["expiry"], "first_buy": day, "contracts": 0,
                            "closed": None, "exits": {}}
                    out.append(trip)
                held += q
                trip["contracts"] += q
            elif trip is not None and held > 0:
                when = call["expiry"] if action == "EXPIRE" or (action == "EXERCISE" and day >= call["expiry"]) else day
                trip["exits"][when] = trip["exits"].get(when, 0) + min(q, held)
                held = max(0, held - q)
                if held == 0:
                    trip["closed"] = when
    return sorted(out, key=lambda p: (p["first_buy"], p["occ"])), sorted(unparsed)


def frozen_fills(t: Mapping[str, Any]) -> tuple[str, dict[str, int]]:
    """(entry session, exits as {session: contracts}) of a trade: from its frozen line once settled, so that a later
    correction cannot move them; as the journal stands before that."""
    b = t["baseline_exit"]
    exits: Counter = Counter()
    try:                                                # a malformed line is read as the journal stands; it is not reproduced
        if b and b.get("entry_session") and b.get("manual") is not None:
            for m in b["manual"]:
                exits[str(m["session"])] += int(m["quantity"])
            return str(b["entry_session"]), dict(exits)
    except (AttributeError, KeyError, TypeError, ValueError):
        exits = Counter()
    for x in t["exits"]:
        exits[x["exit_session"]] += x["quantity"]
    return t["entry"]["entry_session"], dict(exits)


def journaled_late(t: Mapping[str, Any], entry_day: str, cfg: Mapping[str, Any]) -> bool:
    """Was the trade's ENTRY line written later than the session after its entry day? The journal's own clock decides,
    never a typed time. An entry day the calendar cannot place is read as late."""
    try:
        limit = rules.next_session(date.fromisoformat(entry_day), cfg)
    except (TypeError, ValueError):
        return True
    return _day(t["entry"]["recorded_at"]) > limit


def dte_in_band(t: Mapping[str, Any], entry_day: str, cfg: Mapping[str, Any]) -> bool:
    """Did the trade's contract have 21-45 days to expiry (config options.dte_min..dte_max) on its entry day?"""
    try:
        expiry = date.fromisoformat(universe.parse_call(t["plan"]["contract"]["occ_symbol"])["expiry"])
        return int(cfg["options"]["dte_min"]) <= (expiry - date.fromisoformat(entry_day)).days <= int(cfg["options"]["dte_max"])
    except (universe.UniverseError, KeyError, TypeError, ValueError):
        return False


def coverage(trades: Mapping[str, Mapping[str, Any]], trips: Iterable[Mapping[str, Any]], cfg: Mapping[str, Any], first_day: date,
             after_seq: int = 0, unparsed: Iterable[str] = ()) -> dict[str, Any]:
    """Match the broker's single-stock long-call round trips to LIVE journal trades, and apply the journaling rules.

    A round trip and a journal trade match when the contract and the entry day agree. When that trade holds fewer
    contracts than the round trip, later trades on the same contract inside the round trip are added to it (a sale and
    a new purchase on one day are one round trip at the broker). The matched trades must together show the broker's
    exits: the same sessions with the same number of contracts.

    Unseen, and counted against coverage:
    - a 21-45 DTE round trip with no LIVE trade (it may sit in the journal as PAPER, or under a rejected plan);
    - a 21-45 DTE round trip whose trade is outside the population because it was journaled too late: after the
      cutoff, or after the fiftieth trade and later than the session after its entry day;
    - a population trade the broker does not show, shows entered on another day, or shows exited differently;
    - a population trade journaled later than the session after its entry day, or on a contract outside 21-45 DTE on
      that day. Either would let the owner decide with hindsight whether a trade joins the sample.
    The entry day of a settled trade is the one in its frozen line. Unjournaled calls outside the band are counted and
    change nothing. A trade outside the population can only match its own round trip, so it cannot hide an earlier
    unjournaled one. Round trips on a banned or guarded symbol are skipped and listed: the ban list is frozen, the
    guarded list (src/data_acquisition/protected.py) is not."""
    lo, hi = int(cfg["options"]["dte_min"]), int(cfg["options"]["dte_max"])
    pop = population(trades, after_seq)
    members = {t["trade_id"] for t in pop}
    full = len(pop) >= MAX_TRADES
    last_day = _day(pop[-1]["entry"]["recorded_at"]) if full else ENTRY_CUTOFF
    queue: dict[str, list[tuple[str, Mapping[str, Any]]]] = defaultdict(list)
    for t in live_entries(trades, after_seq):
        queue[t["plan"]["contract"]["occ_symbol"]].append((frozen_fills(t)[0], t))
    paper = {t["plan"]["contract"]["occ_symbol"] for t in trades.values() if t["mode"] == "PAPER" and t["entry"]}
    rejected = {t["plan"]["contract"]["occ_symbol"] for t in trades.values() if t["status"] == "REJECTED" and "contract" in t["plan"]}
    exclude: dict[str, str] = {}
    in_band = outside = matched = 0
    loose, unjournaled, wrong_day, wrong_exit, too_late, skipped = [], [], [], [], [], []
    skipped_outside: Counter = Counter()
    for p in trips:
        bought = date.fromisoformat(p["first_buy"])
        if not first_day <= bought <= last_day:
            continue
        band = lo <= (date.fromisoformat(p["expiry"]) - bought).days <= hi
        why = universe.banned_reason(p["underlying"], cfg["universe"]["extra_banned"])
        if why:                                             # report only: what the ban and the guarded list left out
            if band:
                skipped.append({"occ": p["occ"], "first_buy": p["first_buy"], "why": why})
            else:
                skipped_outside[p["underlying"]] += 1
            continue
        in_band += band
        waiting = queue.get(p["occ"], [])
        hit = next((x for x in waiting if x[0] == p["first_buy"]), None)
        if hit is None:
            loose.append((p, band))
            continue
        group, have = [hit], _contracts(hit[1])
        for x in waiting:                                   # a sale and a new purchase on one day: the trades add up
            if have >= p["contracts"]:
                break
            if x is not hit and p["first_buy"] <= x[0] <= (p["closed"] or "9999-12-31"):
                group.append(x)
                have += _contracts(x[1])
        queue[p["occ"]] = [x for x in waiting if not any(x is g for g in group)]
        matched += 1
        exits: Counter = Counter()
        for _, t in group:
            exits.update(frozen_fills(t)[1])
        for day, t in group:
            tid = t["trade_id"]
            if tid in members:
                if t["baseline_exit"] and dict(exits) != p["exits"]:
                    wrong_exit.append({"trade_id": tid, "journal": dict(exits), "broker": p["exits"]})
                    exclude[tid] = "EXITS_DIFFER_FROM_BROKER"
            elif band and (not full or journaled_late(t, day, cfg)):
                too_late.append({"trade_id": tid, "occ": p["occ"], "first_buy": p["first_buy"],
                                 "journaled": _day(t["entry"]["recorded_at"]).isoformat()})
    for p, band in loose:                               # same contract, another day: one unseen trade, not two
        hit = next((i for i, (_, t) in enumerate(queue.get(p["occ"], [])) if t["trade_id"] in members), None)
        if hit is not None:
            day, t = queue[p["occ"]].pop(hit)
            wrong_day.append({"trade_id": t["trade_id"], "journal": day, "broker": p["first_buy"]})
            exclude[t["trade_id"]] = "ENTRY_DAY_DIFFERS_FROM_BROKER"
        elif band:
            unjournaled.append({"occ": p["occ"], "first_buy": p["first_buy"], "in_journal_as_paper": p["occ"] in paper,
                                "plan_was_rejected": p["occ"] in rejected})
        else:
            outside += 1
    absent = sorted(t["trade_id"] for q in queue.values() for _, t in q if t["trade_id"] in members)
    exclude.update({tid: "NOT_AT_BROKER" for tid in absent})
    late, off_band = [], []
    for t in pop:                                       # the journaling rules; a broker mismatch is named first
        tid, day = t["trade_id"], frozen_fills(t)[0]
        if not dte_in_band(t, day, cfg):
            off_band.append(tid)
            exclude.setdefault(tid, "DTE_OUTSIDE_BAND_AT_ENTRY")
        elif journaled_late(t, day, cfg):
            late.append(tid)
            exclude.setdefault(tid, "JOURNALED_LATE")
    return {"period": [first_day.isoformat(), last_day.isoformat()], "broker_round_trips_in_band": int(in_band), "matched": matched,
            "unjournaled": unjournaled, "journaled_too_late_for_the_population": too_late,
            "journal_trades_not_at_broker": absent, "entry_day_differs": wrong_day, "exits_differ": wrong_exit,
            "journaled_late": late, "dte_outside_band_at_entry": off_band,
            "unjournaled_calls_outside_band_report_only": outside,
            "round_trips_on_banned_or_guarded_symbols_report_only": {"in_band": skipped, "outside_band_by_symbol": dict(sorted(skipped_outside.items()))},
            "unparsed_symbols_report_only": sorted(unparsed), "exclude": dict(sorted(exclude.items()))}


def _contracts(t: Mapping[str, Any]) -> int:
    """The contracts a journal trade accounts for: the exits in its frozen line once settled, its entry before that."""
    return sum(frozen_fills(t)[1].values()) if t["baseline_exit"] else int(t["entry"]["quantity"])


# ------------------------------------------------------------------------------------------------ the evaluation

def _split(rows: list[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    out: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        out[str(r[key])].append(r["d"])
    return {k: {"n": len(v), "mean_d_atr": round(float(np.mean(v)), 4)} for k, v in sorted(out.items())}


def report(trades: Mapping[str, Mapping[str, Any]], slippage_bps: float, after_seq: int = 0, *,
           cover: Mapping[str, Any] | None = None, not_reproduced: Mapping[str, str] | None = None,
           first_typed: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The full evaluation. The registered run always supplies `cover` (the broker match, coverage()), `not_reproduced`
    (frozen lines that settling again does not reproduce) and `first_typed` (each trade's snapshot from the values as
    first typed, corrections ignored).

    Every population trade the comparison cannot use is unseen, and so is every broker round trip the journal does
    not show or shows too late for the population. Below MIN_COVERAGE the label is INTEGRITY_LIMITED. With any unseen
    trade a directional label must hold up against them (the module docstring has the rule): the owner's exits are not
    called better with a gap the owner could have made; otherwise the unseen trades are filled in against the result,
    all in one extra week, and the label must still be reached. A label that does not hold up becomes UNRESOLVED.
    The statistical label is always shown beside the final one."""
    skip = {**(cover["exclude"] if cover else {}), **(not_reproduced or {})}

    def run(**kw) -> tuple[list[dict[str, Any]], Counter, dict[str, Any]]:
        rows, dropped = pairs(trades, kw.pop("bps", slippage_bps), after_seq, exclude=skip, **kw)
        return rows, dropped, evaluate([r["d"] for r in rows], [r["entry_week"] for r in rows])

    one, dropped, a = run()
    _, _, doubled = run(bps=2 * slippage_bps)                       # one more slippage unit against the baseline
    _, _, charged = run(manual_slippage_bps=slippage_bps)           # one slippage unit against the owner's leg
    _, _, zero = run(bps=0.0)
    _, close_dropped, close = run(leg="stored_close")
    adverse = doubled if (a.get("mean_d_atr") or 0) < 0 else charged
    fragile = None
    if a.get("mean_over_sd") and adverse.get("mean_over_sd") is not None:    # the ratio in the direction of the result
        sign = 1.0 if a["mean_over_sd"] > 0 else -1.0
        fragile = bool(sign * adverse["mean_over_sd"] < 0.7 * sign * a["mean_over_sd"])
    pop = population(trades, after_seq)
    never = (len(cover["unjournaled"]) + len(cover["journaled_too_late_for_the_population"])) if cover else 0
    unseen = sum(dropped.values()) + never
    not_owner = sum(n for why, n in dropped.items() if why in NOT_IN_OWNER_CONTROL)
    in_control = unseen - not_owner
    share = round(len(one) / (len(one) + unseen), 4) if one or unseen else None
    directional = a["label"] in LABELS[:2]
    survives = None
    if unseen and directional:
        d = [r["d"] for r in one]
        against = min(d) if a["label"] == LABELS[0] else max(d)     # each unseen trade as the trade seen that is worst for the result
        filled = evaluate(d + [against] * unseen, [r["entry_week"] for r in one] + ["unseen"] * unseen)
        survives = filled["label"] == a["label"] and not (a["label"] == LABELS[0] and in_control)
    limited = share is not None and share < MIN_COVERAGE
    label = "INTEGRITY_LIMITED" if limited else "UNRESOLVED" if survives is False else a["label"]
    flags = []
    if close["label"] != a["label"]:
        flags.append("TYPED_PRICE_SENSITIVE")
    first = None
    if first_typed is not None:
        _, first_dropped, first = run(source=first_typed)
        first = {**first, "dropped": dict(first_dropped)}
        if first["label"] != a["label"]:
            flags.append("CORRECTION_SENSITIVE")
    if fragile:
        flags.append("COST_FRAGILE")
    if unseen:
        flags.append("COVERAGE_GAPS")
    if survives is False:
        flags.append("DIRECTION_NOT_ROBUST_TO_UNSEEN")
    months = evaluate([r["d"] for r in one], [r["entry_month"] for r in one], min_clusters=2)
    lag = sorted((_utc_minutes(t["entry"]["recorded_at"], t["entry"]["fill_time"])) for t in pop)
    mean = lambda key: round(float(np.mean([r[key] for r in one if r[key] is not None])), 4) if any(r[key] is not None for r in one) else None
    return {"trial": TRIAL, "label": label, "statistical_label": a["label"],
            "unit": "ATR20 of the underlying. Not option dollars: a later exit holds the option through more time decay.",
            "primary": a, "flags": flags, "cost_fragile": fragile,
            "at_double_baseline_slippage": doubled, "with_the_owner_leg_charged_slippage": charged, "at_zero_slippage_report_only": zero,
            "owner_exits_at_stored_close": {**close, "dropped": dict(close_dropped)},
            "on_first_typed_values": first if first is not None else "NOT_CHECKED",
            "coverage": {"usable": len(one), "unseen": unseen, "unseen_in_owner_control": in_control,
                         "unseen_not_in_owner_control": not_owner, "share": share, "minimum": MIN_COVERAGE,
                         "broker_match": dict(cover) if cover else "NOT_CHECKED",
                         "frozen_lines_not_reproduced": sorted(not_reproduced) if not_reproduced is not None else "NOT_CHECKED",
                         "label_survives_unseen_trades": survives},
            "slippage_bps": slippage_bps, "population": len(pop), "dropped": dict(dropped), "rows": one,
            "report_only": {"manual_mean_atr": mean("manual_atr"), "baseline_mean_atr": mean("baseline_atr"),
                            "manual_mean_hold_days": mean("manual_hold_days"), "baseline_mean_hold_days": mean("baseline_hold_days"),
                            "mean_option_r_multiple_manual": mean("r_multiple"),
                            "trades_with_a_violation": sum(r["violations"] > 0 for r in one),
                            "by_exit_reason": _split(one, "exit_reason"), "by_baseline_exit": _split(one, "baseline_kind"),
                            "by_rule_set_hash": _split(one, "config_sha256"), "by_entry_month_clusters": months,
                            "entry_flags_all_population_trades": dict(Counter(f for t in pop for f in t["entry"]["flags"])),
                            "corrections_before_settlement": sum(len(t["early_corrections"]) for t in pop),
                            "corrections_after_settlement_ignored": sum(len(t["late_corrections"]) for t in pop),
                            "population_trades_with_a_correction": sum(bool(t["early_corrections"] or t["late_corrections"]) for t in pop),
                            "entry_journaled_minutes_after_fill": {"median": lag[len(lag) // 2], "max": lag[-1],
                                                                   "over_60": sum(x > 60 for x in lag)} if lag else None}}


def _utc_minutes(later: str, earlier: str) -> float:
    a, b = (datetime.fromisoformat(x.replace("Z", "+00:00")) for x in (later, earlier))
    return round((a - b).total_seconds() / 60, 1)
