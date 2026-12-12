"""Deterministic fake execution venue and journalling client for the offline paper engine (M3).

No network, broker or account. The venue fills bracket orders on synthetic minute bars with the
`replay_resting_limit_v2` semantics (docs/REPLAY_RESTING_LIMIT_MODEL.md), written here independently of
`tests/reference/fill_reference.py`, which the tests use as the oracle:

- entry LIMIT: marketable at the open -> min(open + s, limit) ("AT_OPEN"); otherwise the limit, only on a trade one
  tick through it ("THROUGH"); a touch alone does not fill. MARKET: the open + s;
- fill minute: after an AT_OPEN fill the whole range follows the fill; after a THROUGH fill a stop in range is
  assumed hit, and the target counts only if the close is through it;
- later minutes: open through the target -> target; open at/through the stop -> exit at open - s; both in range ->
  stop assumed (worst case); stop in range -> stop - s; target traded through -> target;
- one bracket = entry + OCO stop/target children; at most one child ever fills, the other is cancelled;
- forced flat exits at the open - s before anything else in that minute.

`entry_kind="IOC"` reproduces the frozen trade_first IOC policy instead (`reports/futures/trade_first/v1/engine.py`
`execute`): one attempt at the first eligible open, at open + s; cancelled as `GAP_INVALIDATED_STOP` if that price is
at or through the stop, or `IOC_PRICE_LIMIT_NOT_FILLED` if it is beyond the limit. Its exits use the frozen order:
gap stop, then stop, then target (the frozen engine has no open-through-target rule).

Fault `partial_fill_next(q)`: the next entry fills q of its contracts and the remainder is cancelled; the stop,
target and any flatten then trade q.

Faults for drills: submission latency (bars), disconnects (submit, cancel and poll raise `Disconnected` while the
venue keeps trading), and a lost acknowledgement (the order is accepted but the client sees `Disconnected`; a retry
with the same client id returns the same order, never a duplicate). Venue events are already ledger events, and
`JournalingClient` writes each through the M2 journal under the id `venue-<n>`, so redelivery is a no-op.
"""
from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass
from fractions import Fraction

from src.paper_execution import ledger
from src.paper_execution.journal import Journal


class Disconnected(RuntimeError):
    """The client cannot know the outcome of this call. Reconcile by identity; never blind-retry with a new id."""


@dataclass(frozen=True)
class Bar:
    open_ms: int
    open: int
    high: int
    low: int
    close: int

    def __post_init__(self):
        if min(self.open, self.high, self.low, self.close) < 1 or self.high < max(self.open, self.close) \
                or self.low > min(self.open, self.close):
            raise ValueError(f"inconsistent bar {self}")


@dataclass(frozen=True)
class Bracket:
    client_id: str
    account: str
    symbol: str
    side: int                       # +1 long, -1 short
    quantity: int
    stop_ticks: int
    tick_value_cents: int
    round_trip_fee_cents: int       # charged half on each fill
    entry_kind: str = "LIMIT"       # LIMIT, MARKET, or IOC (one attempt at the first eligible open)
    limit_ticks: int | None = None
    target_ticks: int | None = None  # absolute target, or ...
    reward_r: int | Fraction | None = None   # ... target = fill + side * floor(R x risk), R may be 3/2, 5/2, ...
    eligible_bars: int = 1

    def validate(self) -> None:
        if self.side not in (-1, 1) or self.quantity < 1 or self.eligible_bars < 1:
            raise ValueError("invalid side, quantity or eligibility")
        if self.round_trip_fee_cents % 2:
            raise ValueError("round-trip fee must split evenly between entry and exit")
        if self.entry_kind not in ("LIMIT", "MARKET", "IOC") or \
                (self.entry_kind in ("LIMIT", "IOC")) != (self.limit_ticks is not None):
            raise ValueError("LIMIT and IOC entries need limit_ticks; MARKET entries take none")
        if self.entry_kind == "IOC" and self.eligible_bars != 1:
            raise ValueError("an IOC entry has exactly one eligible bar")
        if (self.target_ticks is None) == (self.reward_r is None):
            raise ValueError("give exactly one of target_ticks and reward_r")
        if self.reward_r is not None and (isinstance(self.reward_r, bool) or not isinstance(self.reward_r, (int, Fraction))
                                          or self.reward_r <= 0):
            raise ValueError("reward_r must be a positive int or Fraction")
        if self.limit_ticks is not None and self.side * (self.limit_ticks - self.stop_ticks) <= 0:
            raise ValueError("stop must be beyond the limit on the losing side")


def reward_target(entry: int, stop: int, side: int, reward) -> int:
    """Target `reward` x risk from the actual fill, rounded toward the entry: never more favourable than exact R."""
    risk = side * (entry - stop)
    return entry + side * max(1, math.floor(Fraction(reward) * risk))


class FakeVenue:
    def __init__(self, *, slip_ticks: int = 1, latency_bars: int = 0):
        self.slip, self.latency = slip_ticks, latency_bars
        self.brackets: dict[str, dict] = {}
        self.events: list[tuple[int, dict]] = []      # (at_ms, ledger event), venue-numbered by position
        self.delivered = 0
        self.connected = True
        self._lose_next_ack = False
        self._partial_next = None
        self.bars_seen = 0
        self.clock_ms = 0                                   # the venue clock never runs backwards
        self._book, self._book_n, self._snap = ledger.empty(), 0, None   # incremental snapshot of `events`

    def _tick(self, at_ms: int) -> None:
        if type(at_ms) is not int or at_ms < self.clock_ms:
            raise ValueError(f"venue clock cannot go back from {self.clock_ms} to {at_ms}")
        self.clock_ms = at_ms

    # ---- fault injection -----------------------------------------------------------------------------------
    def disconnect(self) -> None:
        self.connected = False

    def reconnect(self) -> None:
        self.connected = True

    def lose_next_ack(self) -> None:
        self._lose_next_ack = True

    def partial_fill_next(self, quantity: int) -> None:
        """The next entry fill is for `quantity` contracts only; the rest of that entry is cancelled."""
        if type(quantity) is not int or quantity < 1:
            raise ValueError("a partial fill is at least one contract")
        self._partial_next = quantity

    # ---- client API ----------------------------------------------------------------------------------------
    def _emit(self, at_ms: int, event: dict) -> None:
        self.events.append((at_ms, event))

    def submit(self, req: Bracket, *, at_ms: int) -> str:
        if not self.connected:
            raise Disconnected("venue unreachable: order not sent")
        self._tick(at_ms)
        known = self.brackets.get(req.client_id)
        if known is not None:
            if known["request"] != req:
                raise ValueError(f"client id {req.client_id} reused for a different order")
            return req.client_id                          # idempotent retry after a lost acknowledgement
        req.validate()
        for other in self.brackets.values():              # positions net per account and symbol, so one at a time
            o = other["request"]
            if (o.account, o.symbol) == (req.account, req.symbol) and other["state"] in ("PENDING", "OPEN"):
                raise ValueError(f"bracket {o.client_id} is still active on {req.account}/{req.symbol}")
        self.brackets[req.client_id] = {"request": req, "state": "PENDING", "eligible_from": self.bars_seen + self.latency,
                                        "expires_at": self.bars_seen + self.latency + req.eligible_bars,
                                        "entry": None, "stop": None, "target": None, "flatten": False,
                                        "qty": req.quantity}
        self._emit(at_ms, {"type": "ORDER_SUBMITTED", "account": req.account, "order_id": req.client_id,
                           "symbol": req.symbol, "side": req.side, "quantity": req.quantity,
                           "kind": "LIMIT" if req.entry_kind == "IOC" else req.entry_kind,
                           "time_in_force": "IOC" if req.entry_kind == "IOC" else f"BARS:{req.eligible_bars}",
                           "price_ticks": req.limit_ticks, "reduce_only": False, "tick_value_cents": req.tick_value_cents})
        self._emit(at_ms, {"type": "ORDER_ACKED", "order_id": req.client_id})
        if self._lose_next_ack:
            self._lose_next_ack = False
            raise Disconnected("order accepted but the acknowledgement was lost")
        return req.client_id

    def cancel(self, client_id: str, *, at_ms: int) -> None:
        if not self.connected:
            raise Disconnected("venue unreachable: cancel not sent")
        self._tick(at_ms)
        b = self.brackets[client_id]
        if b["state"] != "PENDING":
            raise ValueError(f"cannot cancel a bracket in state {b['state']}; request a flatten instead")
        b["state"] = "CANCELLED"
        self._emit(at_ms, {"type": "ORDER_CANCELLED", "order_id": client_id, "reason": "CLIENT_CANCEL"})

    def expire_due(self, *, at_ms: int) -> list[str]:
        """Expire, now, every pending entry whose last eligible bar has been processed. It would expire at the next
        bar's open, which is this same instant; doing it first lets a signal at the expiry close replace it, as
        `replay_resting_limit_v2` specifies ("recorded as expired first")."""
        if not self.connected:
            raise Disconnected("venue unreachable")
        self._tick(at_ms)
        due = [cid for cid in sorted(self.brackets) if self.brackets[cid]["state"] == "PENDING"
               and self.bars_seen >= self.brackets[cid]["expires_at"]]
        for cid in due:
            self.brackets[cid]["state"] = "EXPIRED"
            self._emit(at_ms, {"type": "ORDER_CANCELLED", "order_id": cid, "reason": "LIMIT_EXPIRED"})
        return due

    def request_flatten(self, client_id: str) -> None:
        if not self.connected:
            raise Disconnected("venue unreachable: flatten not sent")
        if self.brackets[client_id]["state"] != "OPEN":
            raise ValueError("only an open position can be flattened; cancel a pending entry instead")
        self.brackets[client_id]["flatten"] = True

    def poll(self, after: int | None = None) -> list[tuple[str, int, dict]]:
        """Events numbered after `after`. Clients pass the cursor from their own durable journal, so a crash between
        poll and journalling re-fetches events instead of losing them. `after=None` uses the venue's own pointer."""
        if not self.connected:
            raise Disconnected("venue unreachable")
        start = self.delivered if after is None else after
        out = [(f"venue-{n}", at, ev) for n, (at, ev) in enumerate(self.events[start:], start=start + 1)]
        self.delivered = max(self.delivered, len(self.events))
        return out

    def snapshot(self) -> dict:
        """Positions and open orders by account, from the venue's own event log. Maintained incrementally (the
        log only grows), so the result equals a full replay of `events` without its quadratic cost."""
        if not self.connected:
            raise Disconnected("venue unreachable")
        accounts = sorted({b["request"].account for b in self.brackets.values()})
        key = (len(self.events), tuple(accounts))
        if self._snap is None or self._snap[0] != key:
            for name in accounts:
                if name not in self._book["accounts"]:
                    self._book = ledger.apply(self._book, {"type": "ACCOUNT_OPENED", "account": name,
                                                           "starting_balance_cents": 0})
            for _, ev in self.events[self._book_n:]:
                self._book = ledger.apply(self._book, ev)   # raises on an invalid event, as a full replay would
                self._book_n += 1
            state = self._book
            self._snap = (key, {"positions": {a: {s: ledger.position(state, a, s) for s in state["accounts"][a]["positions"]}
                                              for a in accounts},
                                "open_orders": {a: ledger.open_orders(state, a) for a in accounts}})
        return copy.deepcopy(self._snap[1])

    # ---- venue clock ---------------------------------------------------------------------------------------
    def on_bar(self, bar: Bar) -> None:
        self._tick(bar.open_ms)
        for client_id in sorted(self.brackets):
            self._step(self.brackets[client_id], bar)
        self.bars_seen += 1

    def _child(self, b: dict, role: str, kind: str, price: int, at_ms: int) -> None:
        r = b["request"]
        oid = f"{r.client_id}:{role}"
        b[role] = price
        self._emit(at_ms, {"type": "ORDER_SUBMITTED", "account": r.account, "order_id": oid, "symbol": r.symbol,
                           "side": -r.side, "quantity": b["qty"], "kind": kind, "price_ticks": price,
                           "reduce_only": True, "tick_value_cents": r.tick_value_cents})
        self._emit(at_ms, {"type": "ORDER_ACKED", "order_id": oid})

    def _fill(self, r: Bracket, order_id: str, price: int, at_ms: int, tag: str, quantity: int) -> None:
        self._emit(at_ms, {"type": "FILL", "order_id": order_id, "fill_id": f"{order_id}#fill", "quantity": quantity,
                           "price_ticks": price, "fee_cents": r.round_trip_fee_cents // 2 * quantity, "tag": tag})

    def _exit(self, b: dict, role: str, price: int, at_ms: int, tag: str) -> None:
        r = b["request"]
        self._fill(r, f"{r.client_id}:{role}", price, at_ms, tag, b["qty"])
        sibling = "target" if role == "stop" else "stop"
        self._emit(at_ms, {"type": "ORDER_CANCELLED", "order_id": f"{r.client_id}:{sibling}", "reason": "OCO"})
        b["state"] = "CLOSED"

    def _step(self, b: dict, bar: Bar) -> None:
        r, d, s, at = b["request"], b["request"].side, self.slip, bar.open_ms
        if b["state"] == "PENDING":
            if self.bars_seen < b["eligible_from"]:
                return
            if self.bars_seen >= b["expires_at"]:
                b["state"] = "EXPIRED"
                self._emit(at, {"type": "ORDER_CANCELLED", "order_id": r.client_id, "reason": "LIMIT_EXPIRED"})
                return
            if r.entry_kind == "IOC":                               # frozen trade_first execute(), one attempt
                price, how = bar.open + d * s, "AT_OPEN"
                refusal = ("GAP_INVALIDATED_STOP" if d * (price - r.stop_ticks) <= 0
                           else "IOC_PRICE_LIMIT_NOT_FILLED" if d * (price - r.limit_ticks) > 0 else None)
                if refusal:
                    b["state"] = "CANCELLED"
                    self._emit(at, {"type": "ORDER_CANCELLED", "order_id": r.client_id, "reason": refusal})
                    return
            elif r.entry_kind == "MARKET":
                price, how = bar.open + d * s, "AT_OPEN"
            elif d * (bar.open - r.limit_ticks) <= 0:
                price, how = bar.open + d * s, "AT_OPEN"
                if d * (price - r.limit_ticks) > 0:
                    price = r.limit_ticks
            elif (bar.low <= r.limit_ticks - 1) if d == 1 else (bar.high >= r.limit_ticks + 1):
                price, how = r.limit_ticks, "THROUGH"
            else:
                return                                              # a touch alone does not fill
            if self._partial_next is not None and self._partial_next < r.quantity:
                b["qty"] = self._partial_next                       # fault: only part of the entry trades
            self._partial_next = None
            self._fill(r, r.client_id, price, at, how, b["qty"])
            if b["qty"] < r.quantity:
                self._emit(at, {"type": "ORDER_CANCELLED", "order_id": r.client_id,
                                "reason": "PARTIAL_REMAINDER_CANCELLED"})
            b["entry"], b["state"] = price, "OPEN"
            target = r.target_ticks if r.target_ticks is not None else reward_target(price, r.stop_ticks, d, r.reward_r)
            self._child(b, "stop", "STOP", r.stop_ticks, at)
            self._child(b, "target", "LIMIT", target, at)
            self._evaluate(b, bar, fill_minute=how)
            return
        if b["state"] == "OPEN":
            if b["flatten"]:                                        # forced flat comes before anything else
                self._emit(at, {"type": "ORDER_CANCELLED", "order_id": f"{r.client_id}:stop", "reason": "FLATTEN"})
                self._emit(at, {"type": "ORDER_CANCELLED", "order_id": f"{r.client_id}:target", "reason": "FLATTEN"})
                oid = f"{r.client_id}:flat"
                self._emit(at, {"type": "ORDER_SUBMITTED", "account": r.account, "order_id": oid, "symbol": r.symbol,
                                "side": -d, "quantity": b["qty"], "kind": "MARKET", "price_ticks": None,
                                "reduce_only": True, "tick_value_cents": r.tick_value_cents})
                self._fill(r, oid, bar.open - d * s, at, "FORCED_FLAT", b["qty"])
                b["state"] = "CLOSED"
                return
            self._evaluate(b, bar, fill_minute=None)

    def _evaluate(self, b: dict, bar: Bar, fill_minute: str | None) -> None:
        r, d, s, at = b["request"], b["request"].side, self.slip, bar.open_ms
        stop, target = b["stop"], b["target"]
        stop_hit = (bar.low <= stop) if d == 1 else (bar.high >= stop)
        target_through = (bar.high >= target + 1) if d == 1 else (bar.low <= target - 1)
        open_through_stop = d * (bar.open - stop) <= 0
        if fill_minute == "THROUGH":                                # the position exists only after the limit trades
            if stop_hit:
                self._exit(b, "stop", stop - d * s, at, "EXIT_IN_FILL_MINUTE")
            elif d * (bar.close - target) >= 1:
                self._exit(b, "target", target, at, "TARGET_CLOSE_THROUGH")
            return
        if fill_minute is None and r.entry_kind != "IOC" and d * (bar.open - target) >= 1:
            self._exit(b, "target", target, at, "OPEN_THROUGH_TARGET")
        elif open_through_stop:
            self._exit(b, "stop", bar.open - d * s, at, "GAP_STOP")
        elif stop_hit:
            self._exit(b, "stop", stop - d * s, at, "STOP_ASSUMED_FIRST" if target_through else "STOP")
        elif target_through:
            self._exit(b, "target", target, at, "TARGET")


class JournalingClient:
    """Sends brackets to a venue and writes every venue event through the M2 journal (idempotent by venue id)."""

    def __init__(self, venue: FakeVenue, journal: Journal):
        self.venue, self.journal = venue, journal
        self._reconciled = None                            # (journal tip, venue events, result): both are append-only

    def submit(self, req: Bracket, *, at_ms: int) -> str:
        return self.venue.submit(req, at_ms=at_ms)

    def sync(self) -> int:
        """Journal every venue event after the journal's own cursor (at-least-once delivery, idempotent writes).
        Raises Disconnected while the venue is unreachable."""
        written = 0
        for event_id, at_ms, event in self.venue.poll(after=self.journal.last_external_seq("venue-")):
            self.journal.append(event_id, event, at_ms=at_ms)
            written += 1
        return written

    def reconcile(self) -> tuple[bool, dict]:
        """Compare journal state with the venue's complete snapshot. A mismatch must halt the account (M4)."""
        snap = self.venue.snapshot()                        # raises Disconnected while unreachable
        key = (self.journal.tip(), len(getattr(self.venue, "events", ())), json.dumps(snap, sort_keys=True))
        if self._reconciled is not None and self._reconciled[0] == key:
            return self._reconciled[1]                      # same journal and venue log: same answer
        state = self.journal.view()
        accounts = sorted(set(state["accounts"]) | set(snap["positions"]))   # both sides: a journal-only order counts

        def held(positions: dict) -> dict:
            return {s: q for s, q in positions.items() if q}

        mine = {"positions": {a: held({s: ledger.position(state, a, s) for s in state["accounts"][a]["positions"]})
                              if a in state["accounts"] else {} for a in accounts},
                "open_orders": {a: ledger.open_orders(state, a) if a in state["accounts"] else [] for a in accounts}}
        venue = {"positions": {a: held(snap["positions"].get(a, {})) for a in accounts},
                 "open_orders": {a: snap["open_orders"].get(a, []) for a in accounts}}
        result = (mine == venue, {"journal": mine, "venue": venue})
        self._reconciled = (key, result)
        return result


__all__ = ["Bar", "Bracket", "Disconnected", "FakeVenue", "JournalingClient"]
