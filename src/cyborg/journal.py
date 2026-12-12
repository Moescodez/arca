"""Step 4: the CYBORG-LEADER-v1 discipline journal. Append-only, hash-chained JSONL; long calls on single stocks only.

    data/journal/cyborg_leader_v1.jsonl   (one line per event: schema, seq, event_id, recorded_at, mode, trade_id,
                                           event_type, payload, config_sha256, prev_hash, hash)

What the journal enforces (configs/cyborg_leader_v1.json):
- PLAN: the underlying must be an allowed single stock; the contract a call with 21-45 days to expiry that expires
  on a trading session; the quote a manual broker-ticket observation that passes the fail-closed gate (timed, in
  session, at most 20 minutes old, spread at most 10% of mid, open interest >= 100, volume >= 25, delta >= 0.45). An
  invalidation level below the current price, the opening-range high and low and a thesis are required. A
  pre-earnings warning must be acknowledged.
  A plan that fails a rule is stored as PLAN_REJECTED and can never take an entry.
- ENTRY: fixes R as the premium actually paid (fill x 100 x contracts + fees; no cap: owner decision 2, 2026-12-05),
  the premium stop at 40% below the fill and the exit-by date (the last session with 7 days to expiry). These two are
  computed here, never typed. One contract holds one open trade at a time: a scale-in is a correction of that entry.
- EXIT: records the reason and the underlying price, and flags an exit after the exit-by date or an expiry. An expiry
  (reason expired, price 0, every open contract) is dated on the contract's expiry date here, never typed.
- A fill time (entry, exit or a correction of either) must fall on a trading session and cannot lie in the future.
- BASELINE_EXIT: written once, after the owner's own exit, by the morning run. It freezes both legs of the forward
  trial for that trade (src/cyborg/exit_trial.settle); a later CORRECTION does not reach the trial. Every correction
  is listed as made before or after that line, and the evaluation re-derives the line from the lines before it. The
  line is not written if a fill or a correction of the trade arrived after the state it was computed from.
- Paper trades (owner, 2026-12-07) are kept in a journal file of their own, data/journal/cyborg_leader_v1_paper.jsonl.
  One file holds one kind: the live journal refuses a paper trade and the paper journal a live one. The same rules
  apply to a paper plan. A paper ENTRY is filled at the ask the owner types and a paper EXIT at the bid, never at a
  typed price or the mid; both carry the journal's own clock and need a regular session, so a paper trade cannot
  be placed with hindsight. A paper fill time cannot be corrected, and a corrected paper price is flagged.
Nothing here places, changes or cancels an order. Lines are only appended; a typo is fixed with a CORRECTION event.
"""
from __future__ import annotations

import math
import os
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

from src.cyborg import rules, universe
from src.desk.journal import JournalError, _canon, _iso, _locked, _sha, _text
from src.research.arca_options_brief import check_quote

ROOT = rules.ROOT
PATH = ROOT / "data/journal/cyborg_leader_v1.jsonl"
PAPER_SUFFIX = "_paper.jsonl"
PAPER_PATH = ROOT / ("data/journal/cyborg_leader_v1" + PAPER_SUFFIX)
PAPER_CLOCK_MINUTES = 5          # a paper fill's time may differ from the journal's clock by no more than this
OPTIONS_OPEN = time(9, 30)
SCHEMA = "cyborg.journal.v1"
ET = rules.ET
MODES = {"LIVE": "L", "PAPER": "P"}
EVENT_TYPES = {"PLAN", "PLAN_REJECTED", "ENTRY", "MARK", "EXIT", "VIOLATION", "BASELINE_EXIT", "NOTE", "CORRECTION"}
EXIT_REASONS = ("reversal_sign", "premium_stop", "invalidation", "time_floor", "target", "expired", "other")
VIOLATIONS = ("PREMIUM_STOP_UNACTIONED", "INVALIDATION_UNACTIONED", "EXIT_BY_DATE_PASSED", "EXPIRED_OPEN")
CORRECTABLE = {"ENTRY": {"quantity", "avg_price", "fill_time", "fees_usd", "underlying_at_entry"},
               "EXIT": {"quantity", "avg_price", "fill_time", "fees_usd", "underlying_at_exit", "reason"}}


def book(path: Path) -> str:
    """The kind of trade a journal file holds: PAPER when its name ends with _paper.jsonl, LIVE otherwise."""
    return "PAPER" if Path(path).name.endswith(PAPER_SUFFIX) else "LIVE"


def path_for(mode: str) -> Path:
    return PAPER_PATH if mode == "PAPER" else PATH


def _num(value: Any, field: str, *, integer: bool = False, zero_ok: bool = False) -> Any:
    ok = isinstance(value, int) if integer else isinstance(value, (int, float))
    if not ok or isinstance(value, bool) or not math.isfinite(value) or value < 0 or (value == 0 and not zero_ok):
        raise JournalError(f"{field} must be a {'whole ' if integer else ''}number {'>= 0' if zero_ok else 'above 0'}")
    return value


def _day(value: Any, field: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise JournalError(f"{field} must be a date such as 2027-01-15")


def _fill_session(stamp: str, field: str, cfg: Mapping[str, Any], now: Optional[datetime]) -> date:
    """The session of a typed fill time. It must be a trading session and cannot lie in the future."""
    fill = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    session = fill.astimezone(ET).date()
    try:
        ok = rules.is_session(session, cfg)
    except ValueError:                                  # outside the calendar this rule set covers
        ok = False
    if not ok:
        raise JournalError(f"{field} falls on {session}, which is not a trading session")
    if fill > (now or datetime.now(timezone.utc)) + timedelta(minutes=5):
        raise JournalError(f"{field} is in the future: record a fill after it happens")
    return session


# ------------------------------------------------------------------------------------------------ chain

def read(path: Path = PATH) -> list[dict[str, Any]]:
    """Every event, after checking the schema, the sequence and the hash chain. Raises at the first bad line."""
    path = Path(path)
    if not path.exists():
        return []
    rows, prev = [], "0" * 64
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            row = __import__("json").loads(line)
        except ValueError:
            raise JournalError(f"line {n}: not valid JSON")
        if row.get("schema") != SCHEMA:
            raise JournalError(f"line {n}: unknown schema {row.get('schema')!r}")
        if row.get("seq") != n or row.get("prev_hash") != prev:
            raise JournalError(f"line {n}: sequence or chain broken")
        if _sha(_canon({k: v for k, v in row.items() if k != "hash"})) != row.get("hash"):
            raise JournalError(f"line {n}: hash mismatch (edited or corrupt)")
        rows.append(row)
        prev = row["hash"]
    return rows


def verify(path: Path = PATH) -> dict[str, Any]:
    try:
        rows = read(path)
    except JournalError as exc:
        return {"status": "BROKEN", "error": str(exc), "path": str(path)}
    return {"status": "VERIFIED", "events": len(rows), "tip": rows[-1]["hash"] if rows else None, "path": str(path)}


def _append(path: Path, mode: str, trade_id: Any, event_type: str, payload: dict[str, Any], now: Optional[datetime],
            unless: Optional[Callable[[list[dict[str, Any]]], bool]] = None) -> Optional[dict[str, Any]]:
    """Append one line. `unless` is asked under the same lock, on the lines as they then stand: if it says yes, nothing
    is written and None is returned."""
    if event_type not in EVENT_TYPES or mode not in MODES:
        raise JournalError("invalid mode or event type")
    if mode != book(path):
        raise JournalError("a paper trade is kept in the paper journal (add --paper): the live journal takes live trades only"
                           if mode == "PAPER" else "the paper journal takes paper trades only: drop --paper for a live trade")
    with _locked(Path(path)):
        rows = read(path)                               # refuses to append to a broken journal
        if unless is not None and unless(rows):
            return None
        if callable(trade_id):
            trade_id = trade_id(rows)                   # assigned under the same lock as the append
        body = {"schema": SCHEMA, "seq": len(rows) + 1, "recorded_at": _iso((now or datetime.now(timezone.utc)).isoformat(), "recorded_at"),
                "mode": mode, "trade_id": trade_id, "event_type": event_type, "payload": payload,
                "config_sha256": rules.sha(), "prev_hash": rows[-1]["hash"] if rows else "0" * 64}
        body["event_id"] = _sha(_canon({k: v for k, v in body.items() if k not in ("seq", "prev_hash")}))
        row = {**body, "hash": _sha(_canon(body))}
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, (_canon(row) + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
    return row


def _next_id(mode: str) -> Callable[[list[dict[str, Any]]], str]:
    def assign(rows: list[dict[str, Any]]) -> str:
        prefix = MODES[mode] + "-"
        used = [int(r["trade_id"][2:]) for r in rows if r["event_type"] in ("PLAN", "PLAN_REJECTED") and str(r["trade_id"]).startswith(prefix)]
        return f"{prefix}{max(used, default=0) + 1:04d}"
    return assign


# ------------------------------------------------------------------------------------------------ derived values

def derive_entry(plan: Mapping[str, Any], plan_recorded_at: str, raw: Mapping[str, Any], cfg: Mapping[str, Any]) -> dict[str, Any]:
    """Everything fixed at the fill: R, the premium stop, the exit-by date and the baseline's inputs."""
    q, px = raw["quantity"], raw["avg_price"]
    fill = datetime.fromisoformat(raw["fill_time"].replace("Z", "+00:00"))
    session = fill.astimezone(ET).date()
    expiry = date.fromisoformat(plan["contract"]["expiry"])
    dte = (expiry - session).days
    premium = round(px * 100 * q, 2)
    flags = []
    if fill < datetime.fromisoformat(plan_recorded_at.replace("Z", "+00:00")):
        flags.append("FILL_BEFORE_PLAN")
    if not int(cfg["options"]["dte_min"]) <= dte <= int(cfg["options"]["dte_max"]):
        flags.append("DTE_OUTSIDE_RULE_AT_FILL")
    if plan["guardrails"]["invalidation_level"] >= raw["underlying_at_entry"]:
        flags.append("INVALIDATION_NOT_BELOW_ENTRY")
    if str(plan["levels"].get("as_of_session") or "") >= session.isoformat():
        flags.append("PLAN_LEVELS_NOT_BEFORE_ENTRY")      # the plan's ATR saw the entry day; the trial recomputes its own
    if raw.get("fill_basis") == "PAPER_AT_ASK" and px != raw["quote"]["ask"]:
        flags.append("PAPER_FILL_PRICE_CORRECTED")        # no longer the ask typed at the entry
    return {**raw, "premium_paid_usd": premium, "r_usd": round(premium + raw["fees_usd"], 2), "dte_at_fill": dte,
            "premium_stop": round(px * (1 - float(cfg["guardrails"]["premium_stop_pct"]) / 100), 2),
            "exit_by": plan["guardrails"]["exit_by"], "entry_session": session.isoformat(), "flags": flags,
            "baseline": {"entry_price": raw["underlying_at_entry"], "atr20": plan["levels"]["atr20"],
                         "atr_as_of_session": plan["levels"]["as_of_session"], "atr_multiple": float(cfg["baseline"]["atr_multiple"])}}


def derive_exit(entry: Mapping[str, Any], raw: Mapping[str, Any]) -> dict[str, Any]:
    q = raw["quantity"]
    session = datetime.fromisoformat(raw["fill_time"].replace("Z", "+00:00")).astimezone(ET).date()
    share = q / entry["quantity"]
    cost = entry["avg_price"] * 100 * q + entry["fees_usd"] * share
    pnl = raw["avg_price"] * 100 * q - raw["fees_usd"] - cost
    flags = []
    if session > date.fromisoformat(entry["exit_by"]):
        flags.append("EXIT_AFTER_EXIT_BY_DATE")
    if raw["reason"] == "expired":
        flags.append("EXPIRED")
    if raw.get("fill_basis") == "PAPER_AT_BID" and raw["avg_price"] != raw["quote"]["bid"]:
        flags.append("PAPER_FILL_PRICE_CORRECTED")        # no longer the bid typed at the exit
    return {**raw, "exit_session": session.isoformat(), "pnl_usd": round(pnl, 2), "r_multiple": round(pnl / cost, 4),
            "premium_return_pct": round(100 * (raw["avg_price"] / entry["avg_price"] - 1), 2), "flags": flags}


def state(rows: Iterable[Mapping[str, Any]], cfg: Mapping[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Each trade as it stands, with corrections applied and derived values recomputed.

    The forward trial does not read these values: it reads the snapshot frozen in the trade's BASELINE_EXIT line.
    A correction recorded before that line is inside the snapshot and is listed in `early_corrections`; one recorded
    after it updates the owner's own figures here only and is listed in `late_corrections`."""
    cfg = cfg or rules.load()
    rows = list(rows)
    owner = {r["event_id"]: r["trade_id"] for r in rows if r["event_type"] in CORRECTABLE}
    settled = {r["trade_id"]: r["seq"] for r in reversed(rows) if r["event_type"] == "BASELINE_EXIT"}
    fixes: dict[str, dict[str, Any]] = {}
    early: dict[str, list[dict[str, Any]]] = {}
    late: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        if r["event_type"] == "CORRECTION":
            p = r["payload"]
            fixes.setdefault(p["corrects_event_id"], {}).update(p["fields"])
            tid = owner.get(p["corrects_event_id"])
            after = tid in settled and r["seq"] > settled[tid]
            (late if after else early).setdefault(tid, []).append({"seq": r["seq"], "recorded_at": r["recorded_at"],
                                                                   "fields": sorted(p["fields"]),
                                                                   "corrects_event_id": p["corrects_event_id"]})
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        tid, kind, p = r["trade_id"], r["event_type"], r["payload"]
        if kind in ("PLAN", "PLAN_REJECTED"):
            out[tid] = {"trade_id": tid, "mode": r["mode"], "status": "PLANNED" if kind == "PLAN" else "REJECTED", "plan": p,
                        "plan_recorded_at": r["recorded_at"], "config_sha256": r["config_sha256"], "entry": None, "exits": [],
                        "marks": [], "violations": [], "baseline_exit": None, "baseline_seq": None,
                        "early_corrections": early.get(tid, []), "late_corrections": late.get(tid, []),
                        "open_quantity": 0, "pnl_usd": 0.0, "notes": []}
            continue
        t = out.get(tid)
        if t is None:
            continue
        raw = {**p.get("raw", {}), **fixes.get(r["event_id"], {})}
        if kind == "ENTRY":
            t["entry"] = {**derive_entry(t["plan"], t["plan_recorded_at"], raw, cfg), "event_id": r["event_id"], "seq": r["seq"],
                          "recorded_at": r["recorded_at"]}
        elif kind == "EXIT" and t["entry"]:
            t["exits"].append({**derive_exit(t["entry"], raw), "event_id": r["event_id"], "seq": r["seq"], "recorded_at": r["recorded_at"]})
        elif kind == "MARK":
            t["marks"].append(p)
        elif kind == "VIOLATION":
            t["violations"].append(p)
        elif kind == "BASELINE_EXIT" and t["baseline_exit"] is None:
            t["baseline_exit"], t["baseline_seq"] = p, r["seq"]
        elif kind == "NOTE":
            t["notes"].append(p)
    for t in out.values():
        if t["entry"]:
            t["open_quantity"] = t["entry"]["quantity"] - sum(x["quantity"] for x in t["exits"])
            t["status"] = "OPEN" if t["open_quantity"] > 0 else "CLOSED"
            t["pnl_usd"] = round(sum(x["pnl_usd"] for x in t["exits"]), 2)
            if t["status"] == "CLOSED":
                t["r_multiple"] = round(t["pnl_usd"] / t["entry"]["r_usd"], 4)
                t["closed_session"] = max(x["exit_session"] for x in t["exits"])
    return out


# ------------------------------------------------------------------------------------------------ events

def plan(*, mode: str, underlying: str, expiry: str, strike: float, quote: Mapping[str, Any], underlying_price: float,
         invalidation_level: float, opening_range: Mapping[str, Any], thesis: str, levels: Optional[Mapping[str, Any]],
         reference: Mapping[str, Mapping[str, Any]], earnings: Optional[Mapping[str, Any]] = None, ack_earnings: bool = False,
         watchlist_rank: Optional[int] = None, watchlist_ranking: Optional[str] = None, tags: Iterable[str] = (),
         now: Optional[datetime] = None, path: Path = PATH, cfg: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """Record a PLAN, or a PLAN_REJECTED with every rule it failed. Malformed input raises and writes nothing.
    `watchlist_ranking` names the rule that produced the rank (the full rule or the interim warm-up one)."""
    cfg = cfg or rules.load()
    o = cfg["options"]
    if mode not in MODES:
        raise JournalError("mode must be LIVE or PAPER")
    now = now or datetime.now(timezone.utc)
    sym = str(underlying or "").strip().upper()
    banned = universe.exclusion_reason(sym, reference, cfg)
    if banned:
        return _append(path, mode, _next_id(mode), "PLAN_REJECTED",
                       {"underlying": sym[:12], "stage": "universe", "reasons": [f"{sym[:12]} is not a permitted single stock: {banned}"]}, now)
    exp = _day(expiry, "expiry")
    try:
        listed = rules.is_session(exp, cfg)
    except ValueError:                                  # outside the calendar this rule set covers
        listed = False
    if not listed:
        raise JournalError(f"expiry {exp} is not a trading session in the CYBORG calendar: a listed contract expires on one "
                           "(when the Friday is a holiday, on the Thursday)")
    _num(strike, "strike")
    _num(underlying_price, "underlying_price")
    _num(invalidation_level, "invalidation_level")
    if invalidation_level >= underlying_price:
        raise JournalError("invalidation_level must be below the current price: it is where a long-call idea is wrong")
    if not isinstance(opening_range, Mapping):
        raise JournalError("opening_range needs high, low and minutes")
    hi, lo = _num(opening_range.get("high"), "opening_range.high"), _num(opening_range.get("low"), "opening_range.low")
    if hi <= lo or opening_range.get("minutes") not in o["opening_range_minutes"]:
        raise JournalError(f"opening_range.high must be above .low, and .minutes one of {o['opening_range_minutes']}")
    idea = _text(thesis, "thesis")
    if len(idea) < 10:
        raise JournalError("thesis is required: one sentence on why this trade, now")
    if not isinstance(quote, Mapping) or quote.get("source") != o["quote_source"]:
        raise JournalError(f"quote.source must be {o['quote_source']}: read the bid and ask off your broker's order ticket")
    q = {"source": o["quote_source"], "quote_time": _iso(quote.get("quote_time"), "quote.quote_time"),
         "bid": _num(quote.get("bid"), "quote.bid", zero_ok=True), "ask": _num(quote.get("ask"), "quote.ask", zero_ok=True),
         "open_interest": _num(quote.get("open_interest"), "quote.open_interest", integer=True, zero_ok=True),
         "volume": _num(quote.get("volume"), "quote.volume", integer=True, zero_ok=True),
         "delta": _num(quote.get("delta"), "quote.delta")}
    if q["delta"] > 1:
        raise JournalError("quote.delta must be between 0 and 1 (a call's delta as a fraction, such as 0.52)")
    if quote.get("iv") is not None:
        q["iv"] = _num(quote["iv"], "quote.iv")
    occ = universe.occ_call(sym, exp.isoformat(), strike)
    dte = (exp - now.astimezone(ET).date()).days
    observed = datetime.fromisoformat(q["quote_time"].replace("Z", "+00:00"))
    gate = check_quote({"contract": occ, "source": q["source"], "fetched_at": now.isoformat(), "quote_time": q["quote_time"],
                        "bid": q["bid"], "ask": q["ask"], "open_interest": q["open_interest"], "feed_delay_seconds": 0},
                       now=now, gate={k: o[k] for k in ("max_spread_pct_of_mid", "min_open_interest", "max_quote_age_minutes")})
    reasons = [] if gate["status"] == "VERIFIED_LIVE" else [f"quote {gate['status']}: {x}" for x in gate["reasons"]]
    if observed > now + timedelta(minutes=2):
        reasons.append("quote_time is in the future")
    seen = observed.astimezone(ET)
    try:                                                # the shared gate models neither holidays nor the 16:00 stock-option close
        in_session = rules.is_session(seen.date(), cfg) and seen.time() < rules.close_time(seen.date(), cfg)
    except ValueError:
        in_session = False
    if not in_session and gate["status"] == "VERIFIED_LIVE":
        reasons.append("quote was observed outside a regular session for single-stock options (09:30 to the close, holidays excluded)")
    if q["volume"] < int(o["min_volume_today"]):
        reasons.append(f"option volume {q['volume']} below {o['min_volume_today']}")
    if q["delta"] < float(o["min_delta"]):
        reasons.append(f"delta {q['delta']} below {o['min_delta']}")
    if not int(o["dte_min"]) <= dte <= int(o["dte_max"]):
        reasons.append(f"{dte} days to expiry: outside {o['dte_min']}-{o['dte_max']}")
    lv = None
    if not levels or not all(isinstance(levels.get(k), (int, float)) and levels.get(k) > 0 for k in ("atr20", "prior_day_high", "prior_day_low")):
        reasons.append("no ATR and prior-day levels for this stock in the screen store (not collected, or its history is incomplete)")
    else:
        lv = {k: levels[k] for k in ("as_of_session", "close", "prior_day_high", "prior_day_low", "atr20")}
    warn = dict(earnings) if earnings else {"warning": True, "reason": "earnings dates were not loaded: treat as inside the option's life"}
    if warn.get("warning") and not ack_earnings:
        reasons.append("pre-earnings warning not acknowledged: " + str(warn.get("reason")))
    mid = (q["bid"] + q["ask"]) / 2
    payload = {"underlying": sym, "structure": "long_call", "contract": {"occ_symbol": occ, "expiry": exp.isoformat(), "strike": float(strike), "right": "call"},
               "quote": {**q, "mid": round(mid, 4), "spread_pct_of_mid": round(100 * (q["ask"] - q["bid"]) / mid, 2) if mid > 0 else None,
                         "basis": "the owner's broker order ticket, read by the owner; treated as real-time on the owner's statement"},
               "gate": {"status": "PASSED" if not reasons else "REJECTED", "quote_status": gate["status"], "dte": dte, "reasons": reasons},
               "underlying_price": underlying_price,
               "levels": {**(lv or {}), "opening_range_high": hi, "opening_range_low": lo, "opening_range_minutes": opening_range["minutes"]},
               "guardrails": {"invalidation_level": invalidation_level, "premium_stop_pct": float(cfg["guardrails"]["premium_stop_pct"]),
                              "forced_exit_dte": int(cfg["guardrails"]["forced_exit_dte"]), "exit_by": rules.exit_by(exp, cfg).isoformat()},
               "earnings": {**warn, "acknowledged": bool(ack_earnings)},
               "watchlist_rank": watchlist_rank, "watchlist_ranking": str(watchlist_ranking)[:40] if watchlist_ranking else None,
               "tags": sorted({_text(x, "tag", limit=40) for x in tags}), "thesis": idea,
               "risk": {"premium_cap_usd": None, "r_definition": cfg["risk"]["r_definition"]}, "evidence_label": cfg["evidence_label"]}
    return _append(path, mode, _next_id(mode), "PLAN" if not reasons else "PLAN_REJECTED", payload, now)


def _open_twin(trades: Mapping[str, Mapping[str, Any]], t: Mapping[str, Any]) -> Optional[str]:
    """Another open trade of the same mode on the same contract, if there is one. The broker shows one position per
    contract, so the journal keeps one trade per contract at a time."""
    occ = t["plan"]["contract"]["occ_symbol"]
    return next((o["trade_id"] for o in trades.values() if o["trade_id"] != t["trade_id"] and o["mode"] == t["mode"]
                 and o["status"] == "OPEN" and (o["plan"].get("contract") or {}).get("occ_symbol") == occ), None)


def _missing(path: Path, trade_id: str) -> JournalError:
    kind = "PAPER" if str(trade_id).startswith(MODES["PAPER"] + "-") else "LIVE"
    hint = "" if kind == book(path) else (" P- trades are in the paper journal: add --paper" if kind == "PAPER"
                                          else " L- trades are in the live journal: drop --paper")
    return JournalError(f"no trade {trade_id} in the journal.{hint}".rstrip("."))


def _trade(path: Path, trade_id: str, cfg: Mapping[str, Any]) -> dict[str, Any]:
    t = state(read(path), cfg).get(trade_id)
    if t is None:
        raise _missing(path, trade_id)
    return t


def _paper_fill(quote: Any, side: str, fill_time: str, now: Optional[datetime], cfg: Mapping[str, Any]) -> tuple[float, dict[str, Any]]:
    """A paper fill, taken from the quote the owner types at that moment: a buy at the ask, a sale at the bid, never
    the mid. It carries the journal's own clock and needs a regular session."""
    if not isinstance(quote, Mapping):
        raise JournalError("a paper fill needs the bid and the ask on the order ticket (--bid and --ask): a buy is filled at the ask "
                           "and a sale at the bid, never at a typed price")
    bid, ask = _num(quote.get("bid"), "bid", zero_ok=side == "buy"), _num(quote.get("ask"), "ask")
    if ask < bid:
        raise JournalError("ask is below bid: read the quote again")
    fill = datetime.fromisoformat(fill_time.replace("Z", "+00:00"))
    if abs(((now or datetime.now(timezone.utc)) - fill).total_seconds()) > PAPER_CLOCK_MINUTES * 60:
        raise JournalError("a paper fill is recorded when it is taken: it carries the journal's clock, not a typed time")
    local = fill.astimezone(ET)
    try:
        live = rules.is_session(local.date(), cfg) and OPTIONS_OPEN <= local.time() < rules.close_time(local.date(), cfg)
    except ValueError:
        live = False
    if not live:
        raise JournalError("a paper fill needs a live quote: single-stock options trade from 09:30 to the close on a trading session")
    mid = (bid + ask) / 2
    return (ask if side == "buy" else bid), {"bid": bid, "ask": ask, "mid": round(mid, 4), "spread_pct_of_mid": round(100 * (ask - bid) / mid, 2),
                                             "quote_time": fill_time, "source": cfg["options"]["quote_source"],
                                             "filled_at": "ask" if side == "buy" else "bid"}


def enter(*, trade_id: str, quantity: int, avg_price: Optional[float] = None, fill_time: str, underlying_at_entry: float,
          fees_usd: float = 0.0, quote: Optional[Mapping[str, Any]] = None, now: Optional[datetime] = None, path: Path = PATH,
          cfg: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """Record the fill the owner made at the broker. R is the premium actually paid; there is no cap.
    A paper trade takes `quote` (bid and ask) in place of a price and is filled at the ask."""
    cfg = cfg or rules.load()
    trades = state(read(path), cfg)
    t = trades.get(trade_id)
    if t is None:
        raise _missing(path, trade_id)
    if t["status"] == "REJECTED":
        raise JournalError(f"{trade_id} was rejected at the plan ({'; '.join(t['plan'].get('reasons') or t['plan']['gate']['reasons'])}): no entry can be recorded on it")
    if t["entry"]:
        raise JournalError(f"{trade_id} already has an entry; fix a typo with a correction")
    twin = _open_twin(trades, t)
    if twin:
        raise JournalError(f"{twin} is already open on {t['plan']['contract']['occ_symbol']}: a scale-in is one trade. Correct that "
                           "entry's contracts and average price instead; nothing was written")
    stamp, basis = _iso(fill_time, "fill_time"), {}
    if t["mode"] == "PAPER":
        if avg_price is not None:
            raise JournalError("a paper entry is filled at the ask you type (--bid and --ask), never at a typed price")
        avg_price, q = _paper_fill(quote, "buy", stamp, now, cfg)
        basis = {"fill_basis": "PAPER_AT_ASK", "quote": q}
    elif quote is not None or avg_price is None:
        raise JournalError("a live entry records the fill you made at the broker (--price); --bid and --ask are for paper trades")
    raw = {"quantity": _num(quantity, "quantity", integer=True), "avg_price": _num(avg_price, "avg_price"),
           "fill_time": stamp, "underlying_at_entry": _num(underlying_at_entry, "underlying_at_entry"),
           "fees_usd": _num(fees_usd, "fees_usd", zero_ok=True), **basis}
    _fill_session(raw["fill_time"], "fill_time", cfg, now)
    derived = derive_entry(t["plan"], t["plan_recorded_at"], raw, cfg)
    return _append(path, t["mode"], trade_id, "ENTRY", {"raw": raw, "derived": {k: v for k, v in derived.items() if k not in raw}}, now)


def mark(*, trade_id: str, bid: float, mark_time: str, underlying: Optional[float] = None, now: Optional[datetime] = None,
         path: Path = PATH, cfg: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """Record the option's bid as the owner sees it. A bid at or below the premium stop is a breach to act on."""
    cfg = cfg or rules.load()
    t = _trade(path, trade_id, cfg)
    if t["status"] != "OPEN":
        raise JournalError(f"{trade_id} is {t['status']}: only an open trade takes a mark")
    payload = {"bid": _num(bid, "bid", zero_ok=True), "mark_time": _iso(mark_time, "mark_time"), "premium_stop": t["entry"]["premium_stop"]}
    payload["stop_breached"] = payload["bid"] <= payload["premium_stop"]
    if underlying is not None:
        payload["underlying"] = _num(underlying, "underlying")
    return _append(path, t["mode"], trade_id, "MARK", payload, now)


def exit(*, trade_id: str, quantity: int, avg_price: Optional[float] = None, fill_time: str, underlying_at_exit: float, reason: str,
         fees_usd: float = 0.0, note: str = "", quote: Optional[Mapping[str, Any]] = None, now: Optional[datetime] = None,
         path: Path = PATH, cfg: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """Record the owner's exit. A paper trade takes `quote` (bid and ask) in place of a price and is filled at the bid."""
    cfg = cfg or rules.load()
    t = _trade(path, trade_id, cfg)
    if t["status"] != "OPEN":
        raise JournalError(f"{trade_id} is {t['status']}: nothing open to exit")
    if reason not in EXIT_REASONS:
        raise JournalError(f"reason must be one of {EXIT_REASONS}")
    basis: dict[str, Any] = {}
    if reason == "expired":                             # dated by the contract, never typed
        expiry = date.fromisoformat(t["plan"]["contract"]["expiry"])
        closes = datetime.combine(expiry, rules.close_time(expiry, cfg), tzinfo=ET)
        if (now or datetime.now(timezone.utc)) < closes:
            raise JournalError(f"{trade_id} expires on {expiry}: an expiry is recorded after it has happened")
        avg_price = 0 if avg_price is None else avg_price
        if avg_price != 0 or quantity != t["open_quantity"]:
            raise JournalError(f"an expiry is every open contract ({t['open_quantity']}) at price 0. A call exercised at expiry is an "
                               "exit at its value on the expiry date, with another reason")
        fill_time = closes.isoformat()
    elif t["mode"] == "PAPER":
        if avg_price is not None:
            raise JournalError("a paper exit is filled at the bid you type (--bid and --ask), never at a typed price")
        avg_price, q = _paper_fill(quote, "sell", _iso(fill_time, "fill_time"), now, cfg)
        basis = {"fill_basis": "PAPER_AT_BID", "quote": q}
    elif quote is not None or avg_price is None:
        raise JournalError("a live exit records the fill you made at the broker (--price); --bid and --ask are for paper trades")
    raw = {"quantity": _num(quantity, "quantity", integer=True), "avg_price": _num(avg_price, "avg_price", zero_ok=reason == "expired"),
           "fill_time": _iso(fill_time, "fill_time"), "underlying_at_exit": _num(underlying_at_exit, "underlying_at_exit"),
           "fees_usd": _num(fees_usd, "fees_usd", zero_ok=True), "reason": reason, **basis}
    if raw["quantity"] > t["open_quantity"]:
        raise JournalError(f"{trade_id} has {t['open_quantity']} contract(s) open; cannot exit {raw['quantity']}")
    if raw["fill_time"] < t["entry"]["fill_time"]:
        raise JournalError("exit fill_time is before the entry fill")
    _fill_session(raw["fill_time"], "fill_time", cfg, now)
    derived = derive_exit(t["entry"], raw)
    payload = {"raw": raw, "derived": {k: v for k, v in derived.items() if k not in raw}}
    if note:
        payload["note"] = _text(note, "note")
    return _append(path, t["mode"], trade_id, "EXIT", payload, now)


def violation(*, trade_id: str, kind: str, detail: str, session: str, now: Optional[datetime] = None, path: Path = PATH,
              cfg: Optional[Mapping[str, Any]] = None) -> Optional[dict[str, Any]]:
    """Record one rule violation. Each kind is written once per trade; a repeat returns None."""
    cfg = cfg or rules.load()
    if kind not in VIOLATIONS:
        raise JournalError(f"violation kind must be one of {VIOLATIONS}")
    t = _trade(path, trade_id, cfg)
    if any(v["kind"] == kind for v in t["violations"]):
        return None
    return _append(path, t["mode"], trade_id, "VIOLATION", {"kind": kind, "detail": _text(detail, "detail"), "session": _day(session, "session").isoformat()}, now)


def baseline_exit(*, trade_id: str, payload: Mapping[str, Any], seen: Optional[int] = None, now: Optional[datetime] = None,
                  path: Path = PATH, cfg: Optional[Mapping[str, Any]] = None) -> Optional[dict[str, Any]]:
    """Freeze the passive baseline's exit for a trade the owner has already closed. Written once.

    `seen` is the number of journal lines the payload was computed from. If a fill or a correction of this trade has
    arrived since, nothing is written and None is returned: the next run settles the trade from the lines as they
    stand, so the frozen line can always be derived again from the lines before it."""
    cfg = cfg or rules.load()

    def moved(rows: list[dict[str, Any]]) -> bool:
        return seen is not None and any(r["seq"] > seen and r["trade_id"] == trade_id and r["event_type"] in ("ENTRY", "EXIT", "CORRECTION")
                                        for r in rows)

    rows = read(path)
    if moved(rows):
        return None
    t = state(rows, cfg).get(trade_id)
    if t is None:
        raise JournalError(f"no trade {trade_id} in the journal")
    if t["status"] != "CLOSED":
        raise JournalError("the baseline's exit is recorded only after the owner's own exit, so it cannot steer it")
    if t["baseline_exit"]:
        return None
    return _append(path, t["mode"], trade_id, "BASELINE_EXIT", dict(payload), now, unless=moved)


def note(*, trade_id: str, text: str, now: Optional[datetime] = None, path: Path = PATH,
         cfg: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    t = _trade(path, trade_id, cfg or rules.load())
    body = _text(text, "text")
    if not body:
        raise JournalError("note text is empty")
    return _append(path, t["mode"], trade_id, "NOTE", {"text": body}, now)


def correct(*, trade_id: str, event_id: str, fields: Mapping[str, Any], why: str, now: Optional[datetime] = None,
            path: Path = PATH, cfg: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """Correct typed values of an ENTRY or EXIT. The original line stays; the state uses the corrected values."""
    cfg = cfg or rules.load()
    rows = read(path)
    target = next((r for r in rows if r["event_id"] == event_id and r["trade_id"] == trade_id), None)
    if target is None or target["event_type"] not in CORRECTABLE:
        raise JournalError("only an ENTRY or EXIT of this trade can be corrected")
    if not fields or set(fields) - CORRECTABLE[target["event_type"]]:
        raise JournalError(f"correctable fields: {sorted(CORRECTABLE[target['event_type']])}")
    if target["mode"] == "PAPER" and "fill_time" in fields:
        raise JournalError("a paper fill keeps the time the journal recorded: fill_time cannot be corrected")
    clean = {}
    for k, v in fields.items():
        clean[k] = (_iso(v, k) if k == "fill_time" else v if k == "reason" and v in EXIT_REASONS else
                    _num(v, k, integer=k == "quantity", zero_ok=k in ("fees_usd", "avg_price")) if k != "reason" else None)
        if clean[k] is None:
            raise JournalError(f"reason must be one of {EXIT_REASONS}")
    reason = _text(why, "why")
    if len(reason) < 5:
        raise JournalError("say why the correction is needed")
    payload = {"corrects_event_id": event_id, "fields": clean, "why": reason}
    if "fill_time" in clean:
        _fill_session(clean["fill_time"], "fill_time", cfg, now)
    trial = {"seq": len(rows) + 1, "event_id": "", "trade_id": trade_id, "event_type": "CORRECTION", "payload": payload,
             "recorded_at": _iso((now or datetime.now(timezone.utc)).isoformat(), "recorded_at")}
    after = state(rows + [trial], cfg)                   # the corrected trade must still be coherent; nothing is written if not
    t = after[trade_id]
    if t["open_quantity"] < 0:
        raise JournalError("the correction would leave more contracts exited than entered; nothing was written")
    if any(x["fill_time"] < t["entry"]["fill_time"] for x in t["exits"]):
        raise JournalError("the correction would put an exit before the entry fill; nothing was written")
    if any(x["reason"] == "expired" and (x["exit_session"] != t["plan"]["contract"]["expiry"] or x["avg_price"] != 0) for x in t["exits"]):
        raise JournalError("an exit with reason expired is dated on the contract's expiry date, at price 0; nothing was written")
    if t["status"] == "OPEN" and _open_twin(after, t):
        raise JournalError(f"the correction would reopen {trade_id} while {_open_twin(after, t)} is open on the same contract; nothing was written")
    return _append(path, target["mode"], trade_id, "CORRECTION", payload, now)
