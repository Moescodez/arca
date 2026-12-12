"""Paper ledger: a pure reducer from journal events to account state (M2).

Integer ticks and cents throughout. Positions are FIFO lots, so realised P&L is exact. `apply` never mutates its
input and raises `LedgerError` for any invalid transition, which the journal uses to refuse the write.
Halts latch: there is no resume event, and a halted account may only submit reduce-only orders.
"""
from __future__ import annotations

import copy

EVENT_TYPES = ("ACCOUNT_OPENED", "ORDER_SUBMITTED", "ORDER_ACKED", "ORDER_REJECTED", "ORDER_CANCELLED", "FILL", "HALTED",
               "RISK_EVENT", "END_OF_DAY", "RUN_STARTED", "SIGNAL", "DECISION", "SESSION")
SESSION_ROLES = ("WARMUP", "EVALUATION")         # warm-up sessions feed indicators only; they are never traded
# Run modes. A journal holds exactly one, so historical and forward results can never share a file or a report.
# Forward modes must name the registration the run was declared under before its data existed.
# HISTORICAL_REPLAY is a development backtest; HISTORICAL_REPRODUCTION re-runs a saved result to prove equivalence;
# FORWARD_OBSERVATION is forward data with no registration (never evidence); FORWARD_EOD/LIVE are registered.
RUN_MODES = ("SYNTHETIC", "HISTORICAL_REPLAY", "HISTORICAL_REPRODUCTION", "FORWARD_OBSERVATION", "FORWARD_EOD",
             "FORWARD_LIVE")
FORWARD_MODES = ("FORWARD_EOD", "FORWARD_LIVE")
ORDER_KINDS = ("MARKET", "LIMIT", "STOP")
OPEN = ("SUBMITTED", "ACKED", "PARTIAL")


class LedgerError(ValueError):
    """The event is not a valid transition from the current state."""


def empty() -> dict:
    return {"accounts": {}, "orders": {}, "fills": {}}


def _int(event: dict, name: str, minimum: int) -> int:
    value = event.get(name)
    if type(value) is not int or value < minimum:
        raise LedgerError(f"{name} must be an integer >= {minimum}")
    return value


def _text(event: dict, name: str) -> str:
    value = event.get(name)
    if not isinstance(value, str) or not value:
        raise LedgerError(f"{name} required")
    return value


def _account(state: dict, name: str) -> dict:
    acct = state["accounts"].get(name)
    if acct is None:
        raise LedgerError(f"unknown account {name}")
    return acct


def _order(state: dict, order_id: str) -> dict:
    order = state["orders"].get(order_id)
    if order is None:
        raise LedgerError(f"unknown order {order_id}")
    return order


def position(state: dict, account: str, symbol: str) -> int:
    pos = state["accounts"][account]["positions"].get(symbol)
    return 0 if not pos else pos["side"] * sum(q for q, _ in pos["lots"])


def cash_cents(state: dict, account: str) -> int:
    acct = state["accounts"][account]
    return acct["starting_balance_cents"] + acct["realized_cents"] - acct["fees_cents"]


def open_orders(state: dict, account: str) -> list[str]:
    return sorted(oid for oid, o in state["orders"].items() if o["account"] == account and o["status"] in OPEN)


def _opened(state, e):
    name = _text(e, "account")
    if name in state["accounts"]:
        raise LedgerError(f"account {name} already opened")
    state["accounts"][name] = {"starting_balance_cents": _int(e, "starting_balance_cents", 0),
                               "realized_cents": 0, "fees_cents": 0, "halted": False, "halt_reason": None,
                               "positions": {}}


def _submitted(state, e):
    acct_name, oid, symbol = _text(e, "account"), _text(e, "order_id"), _text(e, "symbol")
    acct = _account(state, acct_name)
    if oid in state["orders"]:
        raise LedgerError(f"order {oid} already exists")
    side, qty = e.get("side"), _int(e, "quantity", 1)
    if type(side) is not int or side not in (-1, 1):
        raise LedgerError("side must be -1 or 1")
    kind = e.get("kind")
    if kind not in ORDER_KINDS:
        raise LedgerError(f"kind must be one of {ORDER_KINDS}")
    price = e.get("price_ticks")
    if kind == "MARKET" and price is not None:
        raise LedgerError("a market order has no price")
    if kind != "MARKET":
        _int(e, "price_ticks", 1)
    reduce_only = e.get("reduce_only")
    if type(reduce_only) is not bool:
        raise LedgerError("reduce_only must be true or false")
    tick_value = _int(e, "tick_value_cents", 1)
    if acct["halted"] and not reduce_only:
        raise LedgerError(f"account {acct_name} is halted: only reduce-only orders")
    if reduce_only:
        held = position(state, acct_name, symbol)
        if held == 0 or side * held > 0 or qty > abs(held):
            raise LedgerError("reduce-only order would open or enlarge a position")
    state["orders"][oid] = {"account": acct_name, "symbol": symbol, "side": side, "quantity": qty, "kind": kind,
                            "price_ticks": price, "reduce_only": reduce_only, "tick_value_cents": tick_value,
                            "filled": 0, "status": "SUBMITTED"}


def _acked(state, e):
    order = _order(state, _text(e, "order_id"))
    if order["status"] != "SUBMITTED":
        raise LedgerError(f"cannot acknowledge an order in state {order['status']}")
    order["status"] = "ACKED"


def _rejected(state, e):
    order = _order(state, _text(e, "order_id"))
    _text(e, "reason")
    if order["status"] != "SUBMITTED":
        raise LedgerError(f"cannot reject an order in state {order['status']}")
    order["status"] = "REJECTED"


def _cancelled(state, e):
    order = _order(state, _text(e, "order_id"))
    if order["status"] not in OPEN:
        raise LedgerError(f"cannot cancel an order in state {order['status']}")
    order["status"] = "CANCELLED"


def _fill(state, e):
    order = _order(state, _text(e, "order_id"))
    fill_id = _text(e, "fill_id")
    if fill_id in state["fills"]:
        raise LedgerError(f"duplicate fill {fill_id}")
    if order["status"] not in OPEN:
        raise LedgerError(f"cannot fill an order in state {order['status']}")
    qty, price, fee = _int(e, "quantity", 1), _int(e, "price_ticks", 1), _int(e, "fee_cents", 0)
    if qty > order["quantity"] - order["filled"]:
        raise LedgerError("fill exceeds the order's remaining quantity")
    acct = state["accounts"][order["account"]]
    held = position(state, order["account"], order["symbol"])
    if order["reduce_only"] and (held == 0 or order["side"] * held > 0 or qty > abs(held)):
        raise LedgerError("reduce-only fill would open or enlarge a position")
    pos = acct["positions"].setdefault(order["symbol"], {"side": 0, "lots": []})
    remaining, pnl_ticks = qty, 0
    if pos["side"] == -order["side"]:                      # reduce or flip: close FIFO lots first
        while remaining and pos["lots"]:
            lot = pos["lots"][0]
            closed = min(remaining, lot[0])
            pnl_ticks += pos["side"] * (price - lot[1]) * closed
            lot[0] -= closed
            remaining -= closed
            if lot[0] == 0:
                pos["lots"].pop(0)
        if not pos["lots"]:
            pos["side"] = 0
    if remaining:
        pos["side"] = order["side"]
        pos["lots"].append([remaining, price])
    acct["realized_cents"] += pnl_ticks * order["tick_value_cents"]
    acct["fees_cents"] += fee
    order["filled"] += qty
    order["status"] = "FILLED" if order["filled"] == order["quantity"] else "PARTIAL"
    state["fills"][fill_id] = {"order_id": e["order_id"], "quantity": qty, "price_ticks": price, "fee_cents": fee}


def _halted(state, e):
    acct = _account(state, _text(e, "account"))
    reason = _text(e, "reason")
    if not acct["halted"]:
        acct["halted"], acct["halt_reason"] = True, reason


def _risk_event(state, e):
    acct = _account(state, _text(e, "account"))
    acct.setdefault("risk_events", []).append({"rule": _text(e, "rule"), "trade_date": e.get("trade_date"),
                                               "detail": e.get("detail", "")})


def _end_of_day(state, e):
    name, day = _text(e, "account"), _text(e, "trade_date")
    acct = _account(state, name)
    balance = _int(e, "balance_cents", -10**15)
    if any(position(state, name, symbol) for symbol in acct["positions"]) or open_orders(state, name):
        raise LedgerError("end of day requires a flat account with no open orders")
    if balance != cash_cents(state, name):
        raise LedgerError("end-of-day balance must equal the ledger's cash")
    days = acct.setdefault("end_of_day", [])
    if days and day <= days[-1][0]:
        raise LedgerError("end-of-day trade dates must increase")
    days.append([day, balance])


def _run_started(state, e):
    run, mode = _text(e, "run_id"), e.get("mode")
    if mode not in RUN_MODES:
        raise LedgerError(f"mode must be one of {RUN_MODES}")
    runs = state.setdefault("runs", {})
    if run in runs:
        raise LedgerError(f"run {run} already started")
    if any(r["mode"] != mode for r in runs.values()):
        raise LedgerError("a journal holds one run mode: historical and forward results never share a journal")
    if mode in FORWARD_MODES and not e.get("registration"):
        raise LedgerError("a forward run must name its registration")
    if mode == "FORWARD_OBSERVATION" and e.get("registration"):
        raise LedgerError("an observation is unregistered by definition; a registered run is FORWARD_EOD")
    for name in ("strategy", "feed", "profile"):
        if not e.get(name):
            raise LedgerError(f"{name} required")
    arms = e.get("arms")
    if not isinstance(arms, list) or not arms or any(a.get("account") not in state["accounts"] for a in arms):
        raise LedgerError("arms must list opened accounts")
    runs[run] = {"mode": mode, "strategy": e["strategy"], "arms": [a["account"] for a in arms], "signals": {}}


def _signal(state, e):
    run = state.get("runs", {}).get(_text(e, "run_id"))
    if run is None:
        raise LedgerError("signal for an unknown run")
    sid = _text(e, "signal_id")
    if sid in run["signals"]:
        raise LedgerError(f"signal {sid} already recorded")
    if not isinstance(e.get("payload"), dict):
        raise LedgerError("payload required")
    run["signals"][sid] = []


def _decision(state, e):
    run = state.get("runs", {}).get(_text(e, "run_id"))
    sid, account = _text(e, "signal_id"), _text(e, "account")
    if run is None or sid not in run["signals"]:
        raise LedgerError("decision for an unknown run or signal")
    if account not in run["arms"]:
        raise LedgerError(f"account {account} is not an arm of this run")
    if account in run["signals"][sid]:
        raise LedgerError(f"decision already recorded for {account} on {sid}")
    if type(e.get("accepted")) is not bool or not isinstance(e.get("reasons"), list):
        raise LedgerError("accepted (bool) and reasons (list) required")
    run["signals"][sid].append(account)


def _session(state, e):
    run = state.get("runs", {}).get(_text(e, "run_id"))
    if run is None:
        raise LedgerError("session for an unknown run")
    day, role = _text(e, "session"), e.get("role")
    if role not in SESSION_ROLES:
        raise LedgerError(f"role must be one of {SESSION_ROLES}")
    sessions = run.setdefault("sessions", {})
    if day in sessions:
        raise LedgerError(f"session {day} already started")
    if sessions and day <= max(sessions):
        raise LedgerError("sessions must start in date order")
    if role == "WARMUP" and any(r == "EVALUATION" for r in sessions.values()):
        raise LedgerError("a warm-up session cannot follow an evaluation session")
    sessions[day] = role


HANDLERS = {"ACCOUNT_OPENED": _opened, "ORDER_SUBMITTED": _submitted, "ORDER_ACKED": _acked,
            "ORDER_REJECTED": _rejected, "ORDER_CANCELLED": _cancelled, "FILL": _fill, "HALTED": _halted,
            "RISK_EVENT": _risk_event, "END_OF_DAY": _end_of_day, "RUN_STARTED": _run_started, "SIGNAL": _signal,
            "DECISION": _decision, "SESSION": _session}


def apply(state: dict, event: dict) -> dict:
    """Return the state after `event`; the input state is never modified."""
    return apply_in_place(copy.deepcopy(state), event)


def apply_in_place(state: dict, event: dict) -> dict:
    """`apply` without the defensive copy, for replaying a whole verified log. On a LedgerError `state` may be
    partly changed, so callers must discard it (the journal's loader raises JournalCorrupt and keeps nothing)."""
    if not isinstance(event, dict) or event.get("type") not in HANDLERS:
        raise LedgerError(f"unknown event type {event.get('type') if isinstance(event, dict) else event!r}")
    HANDLERS[event["type"]](state, event)
    return state
