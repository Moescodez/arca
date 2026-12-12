"""Durable offline order reservations, integer economics and fail-closed recovery.

No network adapter exists. Prices are integer ticks and money integer cents.
One active intent per account is intentional; this is not a matching engine.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path


def integer(value: int, name: str, minimum: int = 0) -> None:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")


@dataclass(frozen=True)
class Intent:
    signal_id: str
    instrument: str
    side: int
    entry_ticks: int
    stop_ticks: int
    target_ticks: int
    observed_ms: int
    decision_ms: int

    def validate(self, now_ms: int, max_age_ms: int) -> None:
        if not self.signal_id or not self.instrument:
            raise ValueError("signal and instrument required")
        if type(self.side) is not int or self.side not in (-1, 1):
            raise ValueError("side must be -1 or 1")
        for name in ('entry_ticks', 'stop_ticks', 'target_ticks'):
            integer(getattr(self, name), name, 1)
        for name in ('observed_ms', 'decision_ms'):
            integer(getattr(self, name), name)
        if not self.observed_ms <= self.decision_ms <= now_ms:
            raise ValueError("noncausal signal clock")
        if now_ms - self.observed_ms > max_age_ms:
            raise ValueError("stale signal")
        if not (self.side * (self.entry_ticks - self.stop_ticks) > 0
                and self.side * (self.target_ticks - self.entry_ticks) > 0):
            raise ValueError("invalid bracket")


@dataclass(frozen=True)
class RiskPolicy:
    instrument: str
    tick_value_cents: int
    round_trip_fee_cents: int
    stop_slippage_ticks: int
    budget_cents: int
    max_contracts: int
    max_age_ms: int = 1000
    # K-2: ticks a price may gap beyond the stop and its slippage (open, news, halt). It has no default that sizes
    # safely, so it must be stated: 0 only for synthetic fixtures; real policies take it from the rule model.
    max_adverse_gap_ticks: int = -1

    def validate(self) -> None:
        if not self.instrument:
            raise ValueError("instrument required")
        for name in ('tick_value_cents', 'budget_cents', 'max_contracts', 'max_age_ms'):
            integer(getattr(self, name), name, 1)
        integer(self.round_trip_fee_cents, 'round_trip_fee_cents')
        integer(self.stop_slippage_ticks, 'stop_slippage_ticks')
        if type(self.max_adverse_gap_ticks) is not int or self.max_adverse_gap_ticks < 0:
            raise ValueError("max_adverse_gap_ticks must be stated as an integer >= 0")


def net_pnl_cents(intent: Intent, exit_ticks: int, quantity: int, policy: RiskPolicy) -> int:
    """Actual synthetic fill prices embed slippage; charge RT fees exactly once."""
    policy.validate()
    intent.validate(intent.decision_ms, policy.max_age_ms)
    integer(exit_ticks, 'exit_ticks', 1)
    integer(quantity, 'quantity', 1)
    if intent.instrument != policy.instrument:
        raise ValueError('instrument mismatch')
    return quantity * (intent.side * (exit_ticks - intent.entry_ticks)
                       * policy.tick_value_cents - policy.round_trip_fee_cents)


def sized_quantity(intent: Intent, policy: RiskPolicy, equity_cents: int, floor_cents: int) -> int:
    """Contracts whose loss at the stop + slippage + stated gap, plus fees, stays strictly above the floor."""
    risk = (abs(intent.entry_ticks - intent.stop_ticks) + policy.stop_slippage_ticks
            + policy.max_adverse_gap_ticks) * policy.tick_value_cents + policy.round_trip_fee_cents
    available = min(policy.budget_cents, equity_cents - floor_cents - 1)
    return min(policy.max_contracts, available // risk)


class PaperKernel:
    """SQLite serializes competing reservations; restart requires reconciliation.

    Single operator process per database. Each new instance pauses all accounts.
    Reconciliation compares complete local simulated state, never a real broker.
    Halt has no reset API: retain the database and investigate before a new run.
    """

    def __init__(self, path: Path):
        self.db = sqlite3.connect(path, timeout=5, isolation_level=None)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS accounts (
                id TEXT PRIMARY KEY, ready INTEGER NOT NULL DEFAULT 0,
                halted INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS intents (
                account TEXT NOT NULL, signal TEXT NOT NULL, payload TEXT NOT NULL,
                quantity INTEGER NOT NULL, state TEXT NOT NULL,
                PRIMARY KEY(account, signal));
        ''')
        self.db.execute('UPDATE accounts SET ready=0')

    def close(self) -> None:
        self.db.close()

    def add_account(self, account: str) -> None:
        if not account:
            raise ValueError('account required')
        self.db.execute('INSERT OR IGNORE INTO accounts(id) VALUES (?)', (account,))

    def snapshot(self, account: str) -> list[tuple]:
        return self.db.execute(
            'SELECT signal,payload,quantity,state FROM intents WHERE account=? '
            "AND state IN ('RESERVED','OPEN') ORDER BY signal", (account,)).fetchall()

    def reconcile(self, account: str, observed: list[tuple]) -> bool:
        self.db.execute('BEGIN IMMEDIATE')
        try:
            row = self.db.execute('SELECT halted FROM accounts WHERE id=?', (account,)).fetchone()
            if row is None:
                raise ValueError('unknown account')
            matches = observed == self.snapshot(account)
            self.db.execute('UPDATE accounts SET ready=?, halted=? WHERE id=?',
                            (int(matches and not row[0]), int(bool(row[0]) or not matches), account))
            self.db.execute('COMMIT')
            return matches and not bool(row[0])
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def halt(self, account: str) -> None:
        # Stops new intents; never claims to flatten outstanding exposure.
        # A halt that matches no account must fail loudly, not leave the intended account trading.
        changed = self.db.execute('UPDATE accounts SET ready=0,halted=1 WHERE id=?', (account,)).rowcount
        if changed != 1:
            raise ValueError('unknown account: halt not applied')

    def reserve(self, account: str, intent: Intent, policy: RiskPolicy, *,
                now_ms: int, snapshot_ms: int, equity_cents: int, floor_cents: int) -> int:
        policy.validate()
        integer(now_ms, 'now_ms')
        integer(snapshot_ms, 'snapshot_ms')
        for name, value in (('equity_cents', equity_cents), ('floor_cents', floor_cents)):
            if type(value) is not int:
                raise ValueError(f'{name} must be integer cents')
        intent.validate(now_ms, policy.max_age_ms)
        if intent.instrument != policy.instrument:
            raise ValueError('instrument mismatch')
        if not 0 <= now_ms - snapshot_ms <= policy.max_age_ms:
            raise ValueError('stale or future account snapshot')
        payload = json.dumps({'intent': asdict(intent), 'policy': asdict(policy)}, sort_keys=True)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            prior = self.db.execute('SELECT payload,quantity FROM intents WHERE account=? AND signal=?',
                                    (account, intent.signal_id)).fetchone()
            if prior:
                if prior[0] != payload:
                    raise ValueError('idempotency conflict')
                quantity = prior[1]  # Receipt only; no second order or state transition.
            else:
                state = self.db.execute('SELECT ready,halted FROM accounts WHERE id=?', (account,)).fetchone()
                if state is None:
                    raise ValueError('unknown account')
                if state != (1, 0):
                    raise ValueError('account paused or halted')
                if self.snapshot(account):
                    raise ValueError('active exposure exists')
                quantity = sized_quantity(intent, policy, equity_cents, floor_cents)
                if quantity < 1:
                    raise ValueError('insufficient risk headroom')
                self.db.execute('INSERT INTO intents VALUES (?,?,?,?,?)',
                                (account, intent.signal_id, payload, quantity, 'RESERVED'))
            self.db.execute('COMMIT')
            return quantity
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def transition(self, account: str, signal: str, expected: str, target: str) -> None:
        """Explicit synthetic lifecycle. No partial fills or implicit retry."""
        if (expected, target) not in {('RESERVED', 'OPEN'), ('RESERVED', 'CANCELLED'), ('OPEN', 'CLOSED')}:
            raise ValueError('invalid transition')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            state = self.db.execute('SELECT ready,halted FROM accounts WHERE id=?', (account,)).fetchone()
            if state is None:
                raise ValueError('unknown account')
            if target == 'OPEN' and state != (1, 0):
                raise ValueError('account paused or halted')
            changed = self.db.execute('UPDATE intents SET state=? WHERE account=? AND signal=? AND state=?',
                                      (target, account, signal, expected)).rowcount
            if changed != 1:
                raise ValueError('state mismatch')
            self.db.execute('COMMIT')
        except BaseException:
            self.db.execute('ROLLBACK')
            raise
