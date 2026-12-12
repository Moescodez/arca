"""Step 5: the daily guard check, the settlement of closed trades and the discipline scorecard.

The guard reads the journal and the stored daily bars as of the last completed session and says, for every open trade,
what the rules require on the next session. It cannot see option prices: the premium stop is checked only against the
marks the owner records, and a session without a mark is reported as unchecked. A breach left open is written to the
journal as a VIOLATION, also when it is found only after the owner has closed the trade. Nothing here places or
cancels an order.

The passive baseline (the other leg of the owner's manual-versus-1.5 x ATR exit comparison) lives in
src/cyborg/exit_trial.py. It is computed only for trades the owner has already closed, and it is never shown for an
open trade, so it cannot steer the owner's own exit. Computing it is a use of the screening bars beyond screening, so
it happens only when the caller says the owner has granted that use (`settle=True`); the guard checks themselves are
screening and always run. The comparison is a personal discipline metric (owner, 2026-12-06): no trial is registered
for it, no test is run on it and nothing can be claimed from it.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Mapping, Optional

import numpy as np

from src.cyborg import exit_trial, rules, screen

ET = rules.ET


def _session(stamp: str) -> date:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(ET).date()


def _held_to(tr: Mapping[str, Any], as_of: date) -> date:
    """The last session at whose close the trade was still held: as_of while open, the day before the last exit after."""
    return as_of if tr["status"] == "OPEN" else min(as_of, date.fromisoformat(tr["closed_session"]) - timedelta(days=1))


def check(trades: Mapping[str, Mapping[str, Any]], panel: screen.Panel, splits: Iterable[Mapping[str, Any]], cfg: Mapping[str, Any],
          *, settle: bool = False) -> dict[str, Any]:
    """Open-trade actions for the next session, plus the journal events the check calls for.

    Returns {"as_of_session", "for_session", "open": [...], "events": [(kind, kwargs), ...]}. The caller appends the
    events (journal.violation / journal.baseline_exit); both are idempotent. A closed trade is checked for breaches it
    was held through until it is settled; its settlement event comes after its violations. With `settle` false (the
    owner has not granted the forward trial the use of the bars) no baseline is computed and no trade is settled."""
    splits = list(splits)
    t = len(panel.days) - 1
    as_of = panel.days[t]
    nxt = rules.next_session(as_of, cfg)
    floor = cfg["guardrails"]["forced_exit_dte"]
    out: dict[str, Any] = {"as_of_session": as_of.isoformat(), "for_session": nxt.isoformat(), "open": [], "events": []}
    for tid, tr in trades.items():
        is_open = tr["status"] == "OPEN"
        if not is_open and (tr["status"] != "CLOSED" or tr["baseline_exit"]):
            continue
        sym, e, g = tr["plan"]["underlying"], tr["entry"], tr["plan"]["guardrails"]
        expiry, exit_by = date.fromisoformat(tr["plan"]["contract"]["expiry"]), date.fromisoformat(e["exit_by"])
        start, end = date.fromisoformat(e["entry_session"]), _held_to(tr, as_of)
        when = (as_of if is_open else date.fromisoformat(tr["closed_session"])).isoformat()
        left = "still open" if is_open else "closed only"

        def held(day: date) -> bool:                    # was the trade held at the close of this session?
            return start <= day <= end

        def violation(kind: str, detail: str) -> None:
            out["events"].append(("violation", {"trade_id": tid, "kind": kind, "session": when, "detail": detail}))

        item: dict[str, Any] = {"trade_id": tid, "mode": tr["mode"], "underlying": sym, "contract": tr["plan"]["contract"]["occ_symbol"],
                                "open_contracts": tr["open_quantity"], "r_usd": e["r_usd"], "days_to_expiry": (expiry - nxt).days,
                                "exit_by": exit_by.isoformat(), "invalidation_level": g["invalidation_level"],
                                "premium_stop": e["premium_stop"], "actions": [], "reminders": []}
        closes = {}
        if start <= as_of and screen.split_factor(splits, sym, start, as_of) != 1.0:
            item["reminders"].append(f"{sym} split after the entry: the invalidation level and the contract need a manual check")
        elif sym in panel.tickers and start <= as_of:
            k = panel.column(sym)
            closes = {d: float(panel.c[i, k]) for i, d in enumerate(panel.days) if start <= d and np.isfinite(panel.c[i, k])}
        if as_of in closes:
            item["last_close"] = round(closes[as_of], 4)
            item["close_above_invalidation_in_atr"] = round((closes[as_of] - g["invalidation_level"]) / e["baseline"]["atr20"], 2)
        elif start <= as_of and not item["reminders"]:
            item["reminders"].append(f"no stored bar for {sym} on {as_of}: the invalidation level was not checked")
        # 1. expiry and the exit-by date
        if is_open and as_of >= expiry:
            item["actions"].append(f"EXPIRED on {expiry} while still on the journal as open: record the exit with reason expired and "
                                   f"price 0 (the journal dates it {expiry})")
            violation("EXPIRED_OPEN", f"open through the expiry {expiry}")
        if held(exit_by):
            item["actions"].append(f"EXIT NOW: the exit-by date {exit_by} has passed ({floor}-DTE floor)")
            violation("EXIT_BY_DATE_PASSED", f"{left} after the close of {exit_by}, the last session with {floor} days to expiry")
        elif is_open and nxt >= exit_by:
            item["actions"].append(f"EXIT TODAY: {exit_by} is the exit-by date ({floor}-DTE floor)")
        # 2. the underlying invalidation level, on daily closes
        broke = sorted(d for d, c in closes.items() if c < g["invalidation_level"] and held(d))
        if broke:
            first = broke[0]
            if held(rules.next_session(first, cfg)):
                item["actions"].append(f"EXIT NOW: {sym} closed below the invalidation level {g['invalidation_level']} on {first}")
                violation("INVALIDATION_UNACTIONED", f"{sym} closed below {g['invalidation_level']} on {first}; {left} after the next session")
            else:
                item["actions"].append(f"EXIT TODAY: {sym} closed below the invalidation level {g['invalidation_level']} on {first}")
        # 3. the premium stop, on the owner's own marks
        hits = sorted(_session(m["mark_time"]) for m in tr["marks"] if m["stop_breached"])
        if hits:
            item["actions"].append(f"EXIT NOW: the bid was at or below the premium stop {e['premium_stop']} on {hits[0]}")
            if held(hits[0]):
                violation("PREMIUM_STOP_UNACTIONED", f"bid at or below {e['premium_stop']} on {hits[0]}; {left} after the close of {hits[0]}")
        if not is_open:                                 # closed: freeze both legs of the forward trial once they are final
            payload = exit_trial.settle(tr, panel, splits, cfg) if settle else None
            if payload:
                out["events"].append(("baseline_exit", {"trade_id": tid, "payload": payload}))
            continue
        marked = {_session(m["mark_time"]) for m in tr["marks"]}
        if start <= as_of and as_of not in marked:
            item["reminders"].append(f"no mark recorded on {as_of}: the premium stop {e['premium_stop']} was not checked that day")
        if tr["marks"]:
            item["last_mark_bid"] = tr["marks"][-1]["bid"]
        if tr["plan"]["earnings"].get("warning"):
            item["reminders"].append("pre-earnings warning on this contract: " + str(tr["plan"]["earnings"].get("reason")))
        out["open"].append(item)
    return out


METRIC_LABEL = "PERSONAL_DISCIPLINE_METRIC_NOT_EVIDENCE"
PAPER_METRIC_LABEL = "PAPER_" + METRIC_LABEL


def comparison(trades: Mapping[str, Mapping[str, Any]], cfg: Mapping[str, Any], mode: str = "LIVE") -> dict[str, Any]:
    """The owner's exits against the passive 1.5 x ATR trail, on closed and settled live trades (`mode` "PAPER": on the
    paper journal's trades, under a label of its own).

    A personal discipline metric (owner, 2026-12-06). No trial is registered, no test is run, and nothing can be
    promoted or claimed from it: a handful of trades says nothing about which exit is better. Each trade enters only
    from its frozen BASELINE_EXIT line, written after the owner's own exit and the baseline's, so the figure cannot
    steer an open trade. Units: ATR20 of the underlying, not option dollars. It reads the first 50 live trades
    (exit_trial.population)."""
    rows, dropped = exit_trial.pairs(trades, float(cfg["baseline"]["slippage_bps"]), mode=mode)
    out: dict[str, Any] = {"label": METRIC_LABEL if mode == "LIVE" else PAPER_METRIC_LABEL, "unit": "ATR20 of the underlying",
                           "settled_trades_used": len(rows), "not_usable": dict(dropped)}
    if rows:
        mean = lambda key: round(float(np.mean([r[key] for r in rows])), 4)
        out.update({"mean_manual_atr": mean("manual_atr"), "mean_baseline_atr": mean("baseline_atr"), "mean_difference_atr": mean("d"),
                    "manual_exit_better_in": sum(r["d"] > 0 for r in rows),
                    "trades": [{"trade_id": r["trade_id"], "underlying": r["underlying"], "manual_atr": round(r["manual_atr"], 4),
                                "baseline_atr": round(r["baseline_atr"], 4), "difference_atr": round(r["d"], 4),
                                "baseline_exit": r["baseline_kind"]} for r in rows]})
    return out


def _sold_at(t: Mapping[str, Any]) -> float:
    """The contract-weighted average exit price of a closed trade."""
    return sum(x["avg_price"] * x["quantity"] for x in t["exits"]) / sum(x["quantity"] for x in t["exits"])


def outcomes(closed: list[Mapping[str, Any]], entered: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Option results of the closed trades, on the prices in the journal: entry price to exit price, per contract.
    A paper trade's prices are the ask at the entry and the bid at the exit. A handful of trades is a record, not a rate."""
    rets = [100 * (_sold_at(t) / t["entry"]["avg_price"] - 1) for t in closed]
    flags = lambda t: sorted(set(t["entry"]["flags"]) | {f for x in t["exits"] for f in x["flags"]})  # noqa: E731
    return {"closed": len(closed), "wins": sum(t["pnl_usd"] > 0 for t in closed),
            "win_rate_pct": round(100 * sum(t["pnl_usd"] > 0 for t in closed) / len(closed), 1) if closed else None,
            "mean_premium_return_pct": round(float(np.mean(rets)), 2) if rets else None,
            "median_premium_return_pct": round(float(np.median(rets)), 2) if rets else None,
            "mean_r": round(float(np.mean([t["r_multiple"] for t in closed])), 4) if closed else None,
            "fill_prices_corrected": sum("PAPER_FILL_PRICE_CORRECTED" in flags(t) for t in entered),
            "trades": [{"trade_id": t["trade_id"], "contract": t["plan"]["contract"]["occ_symbol"], "status": t["status"],
                        "contracts": t["entry"]["quantity"], "entry_session": t["entry"]["entry_session"], "entry_price": t["entry"]["avg_price"],
                        "filled_at": (t["entry"].get("quote") or {}).get("filled_at", "typed price"),
                        "exit_price": round(_sold_at(t), 4) if t["status"] == "CLOSED" else None,
                        "exit_session": t.get("closed_session"), "exit_reasons": sorted({x["reason"] for x in t["exits"]}),
                        "premium_return_pct": round(100 * (_sold_at(t) / t["entry"]["avg_price"] - 1), 2) if t["status"] == "CLOSED" else None,
                        "pnl_usd": t["pnl_usd"] if t["status"] == "CLOSED" else None, "r_multiple": t.get("r_multiple"),
                        "violations": sorted(v["kind"] for v in t["violations"]), "flags": flags(t)} for t in entered]}


def scorecard(trades: Mapping[str, Mapping[str, Any]], cfg: Optional[Mapping[str, Any]] = None, as_of: Optional[date] = None,
              mode: str = "LIVE") -> dict[str, Any]:
    """Process figures, and the owner's running manual-versus-baseline figure for settled trades (comparison()).
    With `cfg` and `as_of` it also counts the sessions a trade was held without a recorded mark.
    `mode` picks the book: LIVE (the default) or PAPER, the trades of the paper journal."""
    live = [t for t in trades.values() if t["mode"] == mode]
    entered = [t for t in live if t["entry"]]
    closed = [t for t in live if t["status"] == "CLOSED"]
    reasons = Counter(x["reason"] for t in closed for x in t["exits"])
    rejected = Counter()
    for t in live:
        if t["status"] == "REJECTED":
            for r in t["plan"].get("reasons") or t["plan"]["gate"]["reasons"]:
                rejected[r.split(":")[0][:60]] += 1
    r_total = sum(t["entry"]["r_usd"] for t in closed)
    room = sorted((t["entry"]["underlying_at_entry"] - t["plan"]["guardrails"]["invalidation_level"]) / t["entry"]["baseline"]["atr20"]
                  for t in entered if t["entry"]["baseline"].get("atr20"))
    unmarked = held_sessions = None
    if cfg is not None and as_of is not None:
        unmarked = held_sessions = 0
        for t in entered:
            start, end = date.fromisoformat(t["entry"]["entry_session"]), _held_to(t, as_of)
            if end < start:
                continue
            days = set(rules.sessions(start, end, cfg))
            held_sessions += len(days)
            unmarked += len(days - {_session(m["mark_time"]) for m in t["marks"]})
    counts = {"plans": len(live), "rejected_plans": sum(t["status"] == "REJECTED" for t in live),
              "open": sum(t["status"] == "OPEN" for t in live), "closed": len(closed)}
    return {"book": mode, "counts": counts, **({"live": counts} if mode == "LIVE" else {}), "outcomes": outcomes(closed, entered),
            "paper_trades": sum(t["mode"] == "PAPER" and t["status"] in ("OPEN", "CLOSED") for t in trades.values()),
            "expired_worthless": sum(any("EXPIRED" in x["flags"] for x in t["exits"]) for t in closed),
            "closed_after_exit_by_date": sum(any("EXIT_AFTER_EXIT_BY_DATE" in x["flags"] for x in t["exits"]) for t in closed),
            "violations": dict(Counter(v["kind"] for t in live for v in t["violations"])),
            "entry_flags": dict(Counter(f for t in entered for f in t["entry"]["flags"])),
            "exits_below_the_premium_stop": sum(any(x["avg_price"] < t["entry"]["premium_stop"] for x in t["exits"]) for t in closed),
            "sessions_held": held_sessions, "sessions_held_without_a_mark": unmarked,
            "invalidation_room_in_atr": {"median": round(room[len(room) // 2], 2), "max": round(room[-1], 2)} if room else None,
            "exit_reasons": dict(reasons), "rejected_plan_reasons": dict(rejected.most_common(8)),
            "realised_pnl_usd": round(sum(t["pnl_usd"] for t in closed), 2), "premium_at_risk_closed_usd": round(r_total, 2),
            "realised_r": round(sum(t["pnl_usd"] for t in closed) / r_total, 4) if r_total else None,
            "baseline_settled": sum(bool(t["baseline_exit"]) for t in closed),
            "comparison": comparison(trades, cfg, mode) if cfg is not None else {
                "label": METRIC_LABEL if mode == "LIVE" else PAPER_METRIC_LABEL, "settled_trades_used": None, "not_usable": "needs the rule set"}}
