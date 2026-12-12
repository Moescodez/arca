"""Account risk controller and kill switches for the offline paper engine (M4).

One controller per account. The engine drives the venue clock (`venue.on_bar`), then calls `after_bar` on each
controller. Every latch is a journal event, so a restarted controller rebuilds it by replay:

| Switch                         | Trigger                                              | Effect                                   |
| GLOBAL_KILL                    | the kill file exists                                 | permanent HALTED, flatten                |
| MLL                            | worst equity in a minute touches the trailing floor  | permanent HALTED, flatten                |
| RECONCILIATION_MISMATCH        | journal state differs from the venue's snapshot      | permanent HALTED                         |
| JOURNAL_REJECTED_VENUE_EVENT   | the ledger refuses an event the venue reported       | permanent HALTED                         |
| DLL_BREACH                     | worst equity touches the daily loss limit            | locked for the trade date, flatten       |
| SOFT_DAILY_STOP                | session P&L at or below -soft stop (Arca's own)      | no new entries for the trade date        |
| FLATTEN_DEADLINE               | `flatten_lead` before the session close              | cancel pending entries, flatten          |
| VENUE_UNREACHABLE              | the venue cannot be reached                          | refuse new entries (no halt)             |

New entries also pass the M1 rules (session, opening cutoff, news windows, contract limits) and are sized with the
kernel's `sized_quantity` inside the binding loss limit, including the rule model's gap reserve.
Offline only: no network, broker or account.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from fractions import Fraction
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.backtest.funded_account_compliance_v3 import replay_account_risk_v3
from src.paper_execution import ledger
from src.paper_execution import topstep_rules as tr
from src.paper_execution.fake_adapter import Bar, Bracket, Disconnected, FakeVenue, JournalingClient, reward_target
from src.paper_execution.journal import Journal
from src.paper_execution.kernel import Intent, sized_quantity
from src.paper_execution.profiles import TopstepProfile

DAY_LOCKS = ("DLL_BREACH", "SOFT_DAILY_STOP")


@dataclass(frozen=True)
class Signal:
    signal_id: str
    symbol: str
    side: int
    limit_ticks: int
    stop_ticks: int
    reward_r: int | Fraction
    eligible_bars: int = 1
    entry_kind: str = "LIMIT"                     # LIMIT (resting v2), MARKET, or IOC (frozen trade_first policy)
    quantity: int | None = None                   # a strategy's own sizing; the controller then only enforces the
                                                  # account's hard loss limits (gap reserve included) and never sizes up


@dataclass(frozen=True)
class Verdict:
    accepted: bool
    reasons: tuple
    quantity: int = 0
    client_id: str | None = None


def utc(at_ms: int) -> datetime:
    return datetime.fromtimestamp(at_ms / 1000, tz=timezone.utc)


class AccountController:
    def __init__(self, name: str, acct: tr.Account, journal: Journal, venue: FakeVenue, calendar: tr.Calendar,
                 releases: list[datetime], *, kill_path: Path, budget_cents: int = 25_000, stop_slippage_ticks: int = 2,
                 soft_stop_cents: int | None = None, flatten_lead: timedelta = timedelta(minutes=3), profile=None):
        self.name, self.acct, self.journal, self.venue = name, acct, journal, venue
        self.calendar, self.releases, self.kill_path = calendar, releases, Path(kill_path)
        self.budget, self.slip, self.flatten_lead = budget_cents, stop_slippage_ticks, flatten_lead
        self.soft_stop = soft_stop_cents if soft_stop_cents is not None else (acct.dll_cents or acct.mll_cents) // 2
        self.profile = profile or TopstepProfile()               # rules come from a profile, not a broker
        self.client = JournalingClient(venue, journal)
        self.compliance_rows: list[dict] = []
        self.entries = 0
        state = journal.state()
        if name not in state["accounts"]:
            last = journal.rows()[-1]["at_ms"] if journal.rows() else 0
            journal.append(f"{name}:open", {"type": "ACCOUNT_OPENED", "account": name,
                                            "starting_balance_cents": acct.starting_balance_cents}, at_ms=last)
            state = journal.state()
        self.limits = tr.LossLimits(acct)                      # rebuilt from END_OF_DAY events: restart-safe
        for _, balance in state["accounts"][name].get("end_of_day", []):
            self.limits.end_of_day(balance)

    # ---- journal-backed latches --------------------------------------------------------------------------------
    def _account(self, state: dict) -> dict:
        return state["accounts"][self.name]

    def _note(self, rule: str, at_ms: int, day, detail: str = "") -> None:
        state = self.journal.state()
        n = len(self._account(state).get("risk_events", [])) + 1
        self.journal.append(f"{self.name}:risk:{n}", {"type": "RISK_EVENT", "account": self.name, "rule": rule,
                                                      "trade_date": str(day) if day else None, "detail": detail},
                            at_ms=at_ms)

    def _halt(self, reason: str, at_ms: int) -> None:
        if not self._account(self.journal.state())["halted"]:
            self.journal.append(f"{self.name}:halt", {"type": "HALTED", "account": self.name, "reason": reason},
                                at_ms=at_ms)

    def _locked_today(self, state: dict, day) -> list[str]:
        return [e["rule"] for e in self._account(state).get("risk_events", [])
                if e["rule"] in DAY_LOCKS and e["trade_date"] == str(day)]

    # ---- venue -------------------------------------------------------------------------------------------------
    def _mine(self, *states: str) -> list[str]:
        return sorted(cid for cid, b in self.venue.brackets.items()
                      if b["request"].account == self.name and b["state"] in states)

    def _flatten_all(self, at_ms: int) -> None:
        try:
            for cid in self._mine("PENDING"):
                try:
                    self.venue.cancel(cid, at_ms=at_ms)
                except ValueError:                           # it filled between our view and the cancel
                    if self.venue.brackets[cid]["state"] == "OPEN":
                        self.venue.request_flatten(cid)
            for cid in self._mine("OPEN"):
                if not self.venue.brackets[cid]["flatten"]:
                    self.venue.request_flatten(cid)
        except Disconnected:
            self._note("FLATTEN_UNSENT", at_ms, None, "venue unreachable; retried on the next bar")

    def _sync(self, at_ms: int) -> list[str]:
        try:
            self.client.sync()
        except Disconnected:
            return ["VENUE_UNREACHABLE"]
        except ledger.LedgerError as exc:
            self._halt("JOURNAL_REJECTED_VENUE_EVENT", at_ms)
            self._note("JOURNAL_REJECTED_VENUE_EVENT", at_ms, None, str(exc))
            return ["JOURNAL_REJECTED_VENUE_EVENT"]
        try:
            ok, _ = self.client.reconcile()
        except Disconnected:
            return ["VENUE_UNREACHABLE"]
        if not ok:
            self._halt("RECONCILIATION_MISMATCH", at_ms)
            return ["RECONCILIATION_MISMATCH"]
        return []

    def _kill(self, at_ms: int) -> bool:
        if self.kill_path.exists():
            self._halt("GLOBAL_KILL", at_ms)
            self._flatten_all(at_ms)
            return True
        return False

    # ---- equity -----------------------------------------------------------------------------------------------
    def _equity_at(self, state: dict, prices: dict) -> int:
        equity = ledger.cash_cents(state, self.name)
        for symbol, pos in self._account(state)["positions"].items():
            if pos["lots"]:
                tick = self.profile.product(symbol).tick_value_cents
                equity += pos["side"] * sum((prices[symbol] - p) * q for q, p in pos["lots"]) * tick
        return equity

    def _equity_range(self, state: dict, symbol: str, bar: Bar) -> tuple[int, int]:
        a, b = self._equity_at(state, {symbol: bar.low}), self._equity_at(state, {symbol: bar.high})
        return min(a, b), max(a, b)

    # ---- decisions ---------------------------------------------------------------------------------------------
    def propose(self, sig: Signal, *, at_ms: int) -> Verdict:
        last = self.journal.last_at_ms()
        if at_ms < last:                                     # never write into the past; never act on a stale clock
            return Verdict(False, (f"CLOCK_SKEW: {at_ms} is before the journal's {last}",))
        moment = utc(at_ms)
        reasons = self._sync(at_ms)
        self._kill(at_ms)
        state = self.journal.state()
        cid = f"{self.name}:{sig.signal_id}"
        if cid in state["orders"]:                           # identity: a signal is sent once, even across restarts
            return Verdict(False, ("ALREADY_SUBMITTED",), state["orders"][cid]["quantity"], cid)
        acct_state = self._account(state)
        if acct_state["halted"]:
            reasons.insert(0, f"HALTED: {acct_state['halt_reason']}")
        day = self.profile.trade_date(moment)
        reasons += self._locked_today(state, day) if day else []
        if ledger.open_orders(state, self.name) or any(ledger.position(state, self.name, s) for s in acct_state["positions"]):
            reasons.append("ACTIVE_BRACKET")
        equity = ledger.cash_cents(state, self.name)
        breach = self.limits.breach(equity)
        if breach:
            reasons.append(breach)
        decision = self.profile.check_open(self.acct, sig.symbol, moment, 1, 0, self.calendar, self.releases)
        reasons += list(decision.reasons)
        if reasons:
            return Verdict(False, tuple(dict.fromkeys(reasons)))
        policy = self.profile.risk_policy(self.acct, sig.symbol, moment, self.releases, self.calendar,
                                stop_slippage_ticks=self.slip, budget_cents=self.budget)
        risk = sig.side * (sig.limit_ticks - sig.stop_ticks)
        intent = Intent(sig.signal_id, sig.symbol, sig.side, sig.limit_ticks, sig.stop_ticks,
                        reward_target(sig.limit_ticks, sig.stop_ticks, sig.side, sig.reward_r) if risk > 0 else sig.limit_ticks,
                        at_ms, at_ms)
        try:
            intent.validate(at_ms, policy.max_age_ms)
        except ValueError as exc:
            return Verdict(False, (f"INVALID_SIGNAL: {exc}",))
        floor = equity - self.limits.headroom_cents(equity) - 1
        notes = ()
        if sig.quantity is None:
            quantity = min(sized_quantity(intent, policy, equity, floor), decision.max_new_contracts)
        else:
            if type(sig.quantity) is not int or sig.quantity < 1:
                return Verdict(False, ("INVALID_SIGNAL: quantity must be a positive integer",))
            hard = replace(policy, budget_cents=max(1, equity - floor - 1))    # loss limits only, not the budget
            allowed = min(sized_quantity(intent, hard, equity, floor), decision.max_new_contracts)
            quantity = min(sig.quantity, allowed)
            if 0 < quantity < sig.quantity:
                notes = (f"REDUCED_TO_HARD_LIMIT: {sig.quantity} -> {quantity}",)
        if quantity < 1:
            return Verdict(False, ("INSUFFICIENT_RISK_HEADROOM",))
        product = self.profile.product(sig.symbol)
        bracket = Bracket(client_id=cid, account=self.name, symbol=sig.symbol, side=sig.side, quantity=quantity,
                          stop_ticks=sig.stop_ticks, tick_value_cents=product.tick_value_cents,
                          round_trip_fee_cents=product.round_trip_fee_cents, limit_ticks=sig.limit_ticks,
                          reward_r=sig.reward_r, eligible_bars=sig.eligible_bars, entry_kind=sig.entry_kind)
        try:
            self.venue.submit(bracket, at_ms=at_ms)
        except Disconnected:
            return Verdict(False, ("SUBMIT_UNCONFIRMED",), quantity, cid)   # resolve by identity, never a new id
        except ValueError as exc:                            # the venue knows this id or an active bracket we do not
            self._halt("CLIENT_ID_CONFLICT", at_ms)
            self._note("CLIENT_ID_CONFLICT", at_ms, day, str(exc))
            return Verdict(False, ("CLIENT_ID_CONFLICT",), quantity, cid)
        self._sync(at_ms)
        self.entries += 1
        return Verdict(True, notes, quantity, cid)

    def _exposed(self, state: dict) -> bool:
        return any(ledger.position(state, self.name, s) for s in self._account(state)["positions"])

    def after_bar(self, bar: Bar, symbol: str) -> list[str]:
        """Run every switch after the venue has processed `bar`. Returns the switches that fired.

        Worst equity is the post-bar state marked at the minute's adverse extreme. A position closed inside the
        minute is already in realised cash, and the venue resolves every minute worst-case (stop first, gaps at
        the open), so marking the pre-bar position at the extreme would invent losses its stop prevented."""
        at, moment, fired = bar.open_ms, utc(bar.open_ms), []
        if at < self.journal.last_at_ms():
            return ["CLOCK_SKEW"]                            # a stale bar: write nothing
        before = self.journal.view()                        # read-only snapshots: never mutated
        problems = self._sync(at)
        fired += [p for p in problems if p != "VENUE_UNREACHABLE"]
        if self._kill(at):
            fired.append("GLOBAL_KILL")
        state = self.journal.view()
        day = self.profile.trade_date(moment)
        lo, hi = self._equity_range(state, symbol, bar)
        was, now = self._exposed(before), self._exposed(state)
        traded = ledger.cash_cents(before, self.name) != ledger.cash_cents(state, self.name)
        if was or now or traded:
            start = self.acct.starting_balance_cents
            row = {"time": moment.isoformat(), "session": str(day), "minimum": (lo - start) / 100,
                   "maximum": (hi - start) / 100}
            if not now:
                row.update(exit_minute=True, close_equity=(ledger.cash_cents(state, self.name) - start) / 100)
            self.compliance_rows.append(row)
        breach = self.limits.breach(lo)
        if breach == "MLL":
            self._halt("MLL", at)
            self._flatten_all(at)
            fired.append("MLL")
        elif breach == "DLL" and day and "DLL_BREACH" not in self._locked_today(state, day):
            self._note("DLL_BREACH", at, day, f"worst equity {lo}")
            self._flatten_all(at)
            fired.append("DLL_BREACH")
        elif day and lo - self.limits.session_start <= -self.soft_stop and not self._locked_today(state, day):
            self._note("SOFT_DAILY_STOP", at, day, f"session P&L {lo - self.limits.session_start}")
            fired.append("SOFT_DAILY_STOP")
        if day and moment >= self.profile.session_close(day, self.calendar) - self.flatten_lead and self._mine("PENDING", "OPEN"):
            self._flatten_all(at)
            fired.append("FLATTEN_DEADLINE")
        return fired

    def expire_due(self, at_ms: int) -> None:
        """Record pending entries whose eligibility has ended as expired now (resting-limit v2 replacement rule)."""
        try:
            self.venue.expire_due(at_ms=at_ms)
        except Disconnected:
            return
        self._sync(at_ms)

    def exit_all(self, at_ms: int) -> None:
        """A strategy's own time exit: cancel pending entries and flatten open positions."""
        self._flatten_all(at_ms)

    def close_day(self, day, *, at_ms: int) -> None:
        """Record the end-of-day balance (the account must be flat) and trail the MLL from it."""
        self._sync(at_ms)
        balance = ledger.cash_cents(self.journal.state(), self.name)
        self.journal.append(f"{self.name}:eod:{day}", {"type": "END_OF_DAY", "account": self.name,
                                                       "trade_date": str(day), "balance_cents": balance}, at_ms=at_ms)
        self.limits.end_of_day(balance)

    def compliance_receipt(self) -> dict:
        """Frozen-research survival receipt (compliance v3) on this run's simulated minute equity."""
        return replay_account_risk_v3(self.compliance_rows, trade_count=self.entries)
