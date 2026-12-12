"""Broker-independent paper runner: existing strategies, unchanged, on paper accounts. Offline: no broker or orders.

- A strategy is any existing class with `on_minute(minute, emit) -> signal | None` (the replay engine's contract:
  `RegisteredRules` presets, gold session strategies, ...). It sees each completed minute once, in order, and holds no
  reference to the data, so later minutes cannot reach its rules.
- Each R:R variant (1.5, 2, 2.5, 3, ...) is an "arm": its own paper account, controller and risk limits, all on one
  venue and one journal. Arms share the strategy's signals; only the target differs. Every arm is declared in the
  journal's RUN_STARTED event before the first minute, so a variant cannot be chosen after its results are seen.
- Every signal, filtered candidate, per-arm decision, order, fill, fee, exit and risk event is journalled.
- A journal holds one mode (SYNTHETIC, HISTORICAL_REPLAY, FORWARD_EOD, FORWARD_LIVE). Forward runs must name their
  registration, and `ForwardFeed` yields only sessions collected after it.
- Minutes become venue bars at the minute's open and the strategy decides at its close, so an order can first fill on
  the next minute.
"""
from __future__ import annotations

import hashlib
import inspect
import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from fractions import Fraction
from pathlib import Path
from typing import Iterable

import pandas as pd

from src.backtest.replay_engine import MinuteBar, MinuteData
from src.paper_execution import ledger
from src.paper_execution import topstep_rules as tr
from src.paper_execution.controller import AccountController, Signal
from src.paper_execution.fake_adapter import Bar, FakeVenue
from src.paper_execution.journal import Journal
from src.paper_execution.profiles import ResearchProfile, research_account

DEFAULT_REWARDS = (Fraction(3, 2), Fraction(2), Fraction(5, 2), Fraction(3))
ET = ZoneInfo("America/New_York")


def reward_label(reward) -> str:
    r = Fraction(reward)
    return f"R{r.numerator}/{r.denominator}" if r.denominator != 1 else f"R{r.numerator}"


def source_sha256(obj) -> str:
    return hashlib.sha256(Path(inspect.getsourcefile(type(obj) if not inspect.isclass(obj) else obj)).read_bytes()).hexdigest()


class PaperRun:
    def __init__(self, *, run_id: str, mode: str, strategy, strategy_config: dict, symbol: str, journal_path: Path,
                 calendar: tr.Calendar, kill_path: Path, feed: dict, rewards=DEFAULT_REWARDS, profile=None,
                 registration: str | None = None, releases: Iterable[datetime] = (), entry_eligible_bars: int = 1,
                 flat_et_minute: int | None = None, slip_ticks: int = 1, stop_slippage_ticks: int = 2,
                 budget_cents: int = 25_000, account_factory=research_account, evaluation_sessions=None,
                 policy=None, entry_kind: str = "LIMIT", evaluation_rule: dict | None = None,
                 session_meta: dict | None = None):
        self.run_id, self.strategy, self.symbol = run_id, strategy, symbol
        self.profile = profile or ResearchProfile()
        self.product = self.profile.product(symbol)
        self.journal, self.venue = Journal(journal_path), FakeVenue(slip_ticks=slip_ticks)
        self.entry_eligible_bars, self.flat_et_minute = entry_eligible_bars, flat_et_minute
        # A strategy's own decision rules (e.g. MNQ-C1's frozen run_config), applied per arm before the controller.
        self.policy, self.entry_kind = policy, entry_kind
        # Warm-up sessions may update the strategy's indicators but never trade (a second guard beside the strategy's).
        self.evaluation = set(evaluation_sessions) if evaluation_sessions is not None else None
        self.rewards = [Fraction(r) for r in rewards]
        self.arms = {}
        for reward in self.rewards:
            name = f"{run_id}:{reward_label(reward)}"
            self.arms[name] = (reward, AccountController(
                name, account_factory(), self.journal, self.venue, calendar, list(releases), kill_path=kill_path,
                budget_cents=budget_cents, stop_slippage_ticks=stop_slippage_ticks, profile=self.profile))
        start = {"type": "RUN_STARTED", "run_id": run_id, "mode": mode, "registration": registration,
                 "strategy": {"class": type(strategy).__name__, "config": strategy_config,
                              "source_sha256": source_sha256(strategy)},
                 "feed": feed, "profile": self.profile.name, "symbol": symbol,
                 "arms": [{"account": name, "reward": str(reward)} for name, (reward, _) in self.arms.items()],
                 "execution": {"model": "replay_resting_limit_v2 (FakeVenue)" if entry_kind == "LIMIT" else
                               "trade_first_ioc_v1 (FakeVenue IOC)" if entry_kind == "IOC" else entry_kind,
                               "entry_kind": entry_kind, "slip_ticks": slip_ticks,
                               "entry_eligible_bars": entry_eligible_bars, "flat_et_minute": flat_et_minute},
                 "policy": policy.describe() if policy is not None else None,
                 # A forward run states its rule, not a list that grows daily, so each rebuild extends the journal.
                 "evaluation_sessions": ({"rule": evaluation_rule} if evaluation_rule is not None else
                                         sorted(self.evaluation) if self.evaluation is not None else None)}
        self._session = None
        self.session_meta = session_meta or {}             # e.g. when each session's bars were collected
        self._append(f"{run_id}:start", start, self.journal.last_at_ms())

    def _append(self, event_id: str, event: dict, at_ms: int) -> None:
        self.journal.append(event_id, json.loads(json.dumps(event, default=str)), at_ms=at_ms)

    def ticks(self, price: float) -> int:
        value = price / self.product.tick_size
        ticks = round(value)
        if abs(value - ticks) > 1e-6:
            raise ValueError(f"price {price} is off the {self.product.tick_size} tick grid")
        return ticks

    def on_minute(self, m: MinuteBar) -> list[str]:
        """Venue fills at the minute's open; switches run; the strategy then decides at the minute's close."""
        open_ms, close_ms = m.start_utc * 1000, (m.start_utc + 60) * 1000
        if self.evaluation is not None and m.session != self._session:
            self._session = m.session                  # each session's role is journalled before its first minute
            self._append(f"{self.run_id}:session:{m.session}",
                         {"type": "SESSION", "run_id": self.run_id, "session": m.session, "contract": m.contract,
                          "role": "EVALUATION" if m.session in self.evaluation else "WARMUP",
                          **self.session_meta.get(m.session, {})}, open_ms)
        bar = Bar(open_ms, self.ticks(m.open), self.ticks(m.high), self.ticks(m.low), self.ticks(m.close))
        self.venue.on_bar(bar)
        fired = []
        for _, ctl in self.arms.values():
            fired += ctl.after_bar(bar, self.symbol)
        if self.policy is not None:
            self.policy.observe(m)
        candidates = []

        def emit(kind, **payload):
            if kind == "RULE_EVAL" and payload.get("result") == "FILTERED":
                candidates.append(payload)

        signal = self.strategy.on_minute(m, emit)
        for payload in candidates:                         # strategy decisions that were filtered, not traded
            sid = f"{m.session}:{payload.get('bar_end', m.iso_end_et)}:filtered"
            self._append(f"{self.run_id}:signal:{sid}",
                         {"type": "SIGNAL", "run_id": self.run_id, "signal_id": sid,
                          "payload": {"result": "FILTERED", "candidate": payload.get("candidate"),
                                      "blockers": payload.get("blockers"), "bar_end": payload.get("bar_end")}}, close_ms)
        if signal and self.evaluation is not None and m.session not in self.evaluation:
            sid = f"{m.session}:{signal.get('signal_time', m.iso_end_et)}:warmup"
            self._append(f"{self.run_id}:signal:{sid}", {"type": "SIGNAL", "run_id": self.run_id, "signal_id": sid,
                                                          "payload": {**signal, "result": "WARMUP_NOT_TRADED"}}, close_ms)
            signal = None
        if signal:
            sid = f"{m.session}:{signal.get('signal_time', m.iso_end_et)}"
            known = self.journal.view().get("runs", {}).get(self.run_id, {}).get("signals", {})
            if sid in known:                               # duplicate processing: recorded, never traded twice
                n = 1
                while f"{sid}:duplicate{n}" in known:
                    n += 1
                self._append(f"{self.run_id}:signal:{sid}:duplicate{n}",
                             {"type": "SIGNAL", "run_id": self.run_id, "signal_id": f"{sid}:duplicate{n}",
                              "payload": {**signal, "result": "DUPLICATE_IGNORED"}}, close_ms)
                signal = None
        if signal:
            self._append(f"{self.run_id}:signal:{sid}", {"type": "SIGNAL", "run_id": self.run_id, "signal_id": sid,
                                                          "payload": signal}, close_ms)
            for name, (reward, ctl) in self.arms.items():
                quantity, detail = None, None
                if self.policy is not None:
                    if self.entry_kind == "LIMIT":
                        ctl.expire_due(close_ms)           # v2: a signal at the expiry close replaces the order
                    view = self.journal.view()
                    acct = view["accounts"][name]
                    active = bool(ledger.open_orders(view, name)) or any(
                        ledger.position(view, name, s) for s in acct["positions"])
                    pv = self.policy.decide(signal, self.policy.history(name, self.journal.rows_view()),
                                            at_ms=close_ms, halted=acct["halt_reason"], active=active)
                    detail = {"reason": pv.reason, **pv.detail}
                    if pv.reason:
                        self._append(f"{self.run_id}:decision:{sid}:{name}",
                                     {"type": "DECISION", "run_id": self.run_id, "signal_id": sid, "account": name,
                                      "accepted": False, "reasons": [pv.reason], "quantity": 0, "client_id": None,
                                      "reward": str(reward), "policy": detail}, close_ms)
                        continue
                    quantity = pv.quantity
                verdict = ctl.propose(Signal(sid, self.symbol, int(signal["direction"]), self.ticks(signal["limit"]),
                                             self.ticks(signal["stop"]), reward, self.entry_eligible_bars,
                                             entry_kind=self.entry_kind, quantity=quantity), at_ms=close_ms)
                event = {"type": "DECISION", "run_id": self.run_id, "signal_id": sid, "account": name,
                         "accepted": verdict.accepted, "reasons": list(verdict.reasons),
                         "quantity": verdict.quantity, "client_id": verdict.client_id, "reward": str(reward)}
                if detail is not None:
                    event["policy"] = detail
                self._append(f"{self.run_id}:decision:{sid}:{name}", event, close_ms)
        if self.flat_et_minute is not None and m.et_minute + 1 >= self.flat_et_minute:
            for _, ctl in self.arms.values():              # the strategy's own time exit, through the controller
                ctl.exit_all(close_ms)
        return fired

    def close_session(self, last: MinuteBar) -> None:
        """End a session: exit anything still open at the final close (one flat bar at that price, an execution
        assumption), then record each arm's end-of-day balance, which trails its loss limit."""
        at_close = (last.start_utc + 60) * 1000
        for _, ctl in self.arms.values():
            ctl.exit_all(at_close)
        flat_bar = Bar(at_close, *(self.ticks(last.close),) * 4)
        self.venue.on_bar(flat_bar)
        for _, ctl in self.arms.values():
            ctl.after_bar(flat_bar, self.symbol)
        for _, ctl in self.arms.values():
            ctl.close_day(date.fromisoformat(last.session), at_ms=at_close + 60_000)

    def run(self, data: MinuteData) -> None:
        last = None
        for i in range(data.n):
            m = data.bar(i)
            if last is not None and m.session != last.session:
                self.close_session(last)
            self.on_minute(m)
            last = m
        if last is not None:
            self.close_session(last)


def minute_frame(rows: pd.DataFrame, instrument: str) -> MinuteData:
    """Collector-normalised rows (timestamp_utc, timestamp_et, OHLCV, session_end_date, selected_contract) as the
    replay engine's validated MinuteData: ordering, geometry, a 09:30 open and regular-hours bounds are re-checked."""
    frame = rows.rename(columns={"timestamp_utc": "bar_start_utc", "timestamp_et": "bar_start_et"}).copy()
    frame["instrument"] = instrument
    return MinuteData(frame.reset_index(drop=True))


class ForwardFeed:
    """Forward sessions from the prospective collector. Only sessions collected after the run's registration are
    evaluated; earlier ones (`warmup`) may feed the strategy's indicators and prior-session levels, never trades.

    `sessions` are the collector's accepted session rows (product, session, contract, recorded_at); `load` returns the
    raw provider rows for (contract, session). Both are injected, so tests run on synthetic files and real runs read
    `data/futures/prospective/` through the collector's own `_normalize` admission."""

    def __init__(self, product: str, registered_at: datetime, sessions: list[dict], load, normalize, *,
                 tick: float = 0.25, close_buffer: timedelta = timedelta(minutes=15)):
        if registered_at.tzinfo is None:
            raise ValueError("registered_at must be timezone-aware")
        self.product, self.registered_at, self.load, self.normalize = product, registered_at, load, normalize
        self.tick, self.close_buffer = tick, close_buffer
        self.sessions, self.warmup, self.refused = [], [], []
        for row in sorted(sessions, key=lambda r: r["session"]):
            if row["product"] != product:
                continue
            collected = datetime.fromisoformat(row["recorded_at"])
            session_day = date.fromisoformat(row["session"])
            if collected <= registered_at or session_day <= registered_at.astimezone(tr.CT).date():
                self.warmup.append(row)                  # existed before registration: indicators only, never traded
            else:
                self.sessions.append(row)

    @property
    def evaluation_sessions(self) -> list[str]:
        return [row["session"] for row in self.sessions]

    def data(self, *, include_warmup: bool = False) -> MinuteData:
        frames = []
        for row in (self.warmup if include_warmup else []) + self.sessions:
            # Point in time: a session recorded before its close (plus a buffer) cannot be complete or final.
            closed = datetime.combine(date.fromisoformat(row["session"]), time(16, 0), tzinfo=ET) + self.close_buffer
            if datetime.fromisoformat(row["recorded_at"]) < closed:
                self.refused.append((row["session"], "recorded before the session closed: not point-in-time final"))
                continue
            try:
                raw = self.load(row["contract"], row["session"])
            except (ValueError, OSError, KeyError) as exc:      # provenance or storage: refused, never substituted
                self.refused.append((row["session"], f"load failed: {exc}"))
                continue
            frame, issues = self.normalize(raw, row["contract"], date.fromisoformat(row["session"]),
                                           require_complete_rth=True)
            if frame is None:
                self.refused.append((row["session"], f"admission failed: {issues}"))
                continue
            prices = frame[["open", "high", "low", "close"]].to_numpy(dtype=float) / self.tick
            if (abs(prices - prices.round()) > 1e-6).any():
                self.refused.append((row["session"], f"prices off the {self.tick} tick grid"))
                continue
            frames.append(frame)
        if not any(f.session_end_date.astype(str).isin(self.evaluation_sessions).any() for f in frames):
            raise ValueError("no forward-observed session is admissible yet")
        return minute_frame(pd.concat(frames, ignore_index=True), self.product)
