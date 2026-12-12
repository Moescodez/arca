"""MNQ-C1's frozen decision rules for the paper runner: which signals trade, and how many contracts.

Ported from `run_config` and `execute` in `reports/futures/trade_first/v1/engine.py` (sha256 pinned below; not
edited). The signal rule itself is `c1_strategy.C1Strategy`. Each rule, in the frozen order:

| Frozen rule (run_config)                                 | Here                                                      |
|----------------------------------------------------------|-----------------------------------------------------------|
| `day in roll_sessions` -> ROLL_SESSION_EXCLUDED          | `roll_sessions` given, or derived causally (`observe`)    |
| `account.status != SURVIVED` -> ACCOUNT_CLOSED           | the arm's account is halted (MLL or any kill switch)      |
| `not signal_eligible` -> HTF_MISMATCH                    | same field (always eligible for C1)                       |
| `signal_time < exit_time + 1 min` -> POSITION_OPEN       | same, from the arm's journalled exit fills; also any open |
|                                                          | position or pending entry                                 |
| `n >= 2` -> DAILY_TRADE_CAP                              | filled trades this session, from the journal              |
| `pnl - start <= -500` -> DAILY_RISK_LOCK                 | realised P&L since the session began                      |
| `cap = min(250, .005(50000+pnl), 500+(pnl-start),        | identical float arithmetic: P&L is re-accumulated from    |
|        pnl-floor-100)`; `per = (worst+3 ticks)pv + fee`; | fills in the frozen order and expression, so every cap is |
| `qty = min(10, cap//per, int(1% of 5-min volume))`       | bit-identical                                             |
| `worst <= 0` -> NONPOSITIVE_STOP_DISTANCE                | same                                                      |
| `qty < 1` -> RISK_OR_LIQUIDITY_CAP                       | same                                                      |
| EODLossLimit: floor = min(0, max EOD P&L - 2000)         | same, from the arm's END_OF_DAY events                    |

`execute` (entry, stop, 2R target, 15:55 flat, gaps, slippage) is the venue's `entry_kind="IOC"`; resting-limit v2 is
`entry_kind="LIMIT"`. The frozen intra-trade account and daily floors (`accountstop`) cannot bind under this sizing:
the loss at the stop plus one tick and fees is at most `qty * per <= cap`, which is below both floors by construction
(`cap <= 500 + (pnl - start)` and `cap <= pnl - floor - 100`). `decide` checks that bound on every accepted signal and
refuses with POLICY_FLOOR_WOULD_BIND rather than trade differently from the frozen engine.

`same_bar_reentry_block` is `replay_resting_limit_v2`'s rule (a signal on the bar that holds an exit is refused). It
is not frozen C1 behaviour, so it is off unless a run states it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
FROZEN_ENGINE = "reports/futures/trade_first/v1/engine.py"
FROZEN_ENGINE_SHA256 = "aaedb20824f7916b93c51eb05e1707534e227dfb3b8e58ffb199677d4f2b99e1"


@dataclass(frozen=True)
class C1Rules:
    max_trades_per_session: int = 2
    daily_lock_usd: float = 500.0
    risk_cap_usd: float = 250.0
    equity_fraction: float = .005
    account_usd: float = 50_000.0
    floor_buffer_usd: float = 100.0
    trailing_usd: float = 2_000.0
    reserve_ticks: int = 3
    liquidity_fraction: float = .01
    max_quantity: int = 10
    bar_minutes: int = 5
    same_bar_reentry_block: bool = False          # resting-limit v2 only

    def describe(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


@dataclass(frozen=True)
class PolicyVerdict:
    reason: str | None                            # None: trade `quantity` contracts
    quantity: int = 0
    detail: dict = field(default_factory=dict)


def et_session(at_ms: int) -> str:
    return datetime.fromtimestamp(at_ms / 1000, tz=timezone.utc).astimezone(ET).date().isoformat()


class ArmHistory:
    """One arm's trades and end-of-day marks, read from its journal rows in order (so a restart rebuilds it)."""

    def __init__(self, account: str, *, tick: float, point_value: float, fee: float, trailing: float):
        self.account, self.tick, self.pv, self.fee, self.trailing = account, tick, point_value, fee, trailing
        self.cursor = 0
        self.entries: dict[str, dict] = {}         # entry order id -> side, fills
        self.pnl = 0.0                              # frozen: float sum of net_pnl in trade order
        self.high, self.floor = 0.0, -trailing      # EODLossLimit
        self.trades: dict[str, int] = {}            # session -> filled trades
        self.start: dict[str, float] = {}           # session -> P&L before its first exit
        self.last_exit_ms: int | None = None

    def update(self, rows: list[dict]) -> None:
        for row in rows[self.cursor:]:
            e, at = row["event"], row["at_ms"]
            kind = e["type"]
            if kind == "ORDER_SUBMITTED" and e["account"] == self.account and not e["reduce_only"]:
                self.entries[e["order_id"]] = {"side": e["side"], "qty": 0, "price": None, "session": None}
            elif kind == "FILL":
                oid = e["order_id"]
                if oid in self.entries:
                    t = self.entries[oid]
                    if t["price"] is None:
                        t["session"] = et_session(at)
                        self.trades[t["session"]] = self.trades.get(t["session"], 0) + 1
                    t["price"], t["qty"] = e["price_ticks"], t["qty"] + e["quantity"]
                else:
                    parent = oid.rsplit(":", 1)[0]
                    if parent in self.entries and oid.rsplit(":", 1)[1] in ("stop", "target", "flat"):
                        t = self.entries[parent]
                        self.start.setdefault(t["session"], self.pnl)
                        entry, exit_ = t["price"] * self.tick, e["price_ticks"] * self.tick
                        gross = t["side"] * (exit_ - entry) * self.pv * e["quantity"]   # engine.execute, verbatim
                        self.pnl += gross - self.fee * e["quantity"]
                        self.last_exit_ms = at
            elif kind == "END_OF_DAY" and e["account"] == self.account:
                self.high = max(self.high, self.pnl)
                self.floor = min(0., self.high - self.trailing)
        self.cursor = len(rows)

    def session_start(self, session: str) -> float:
        return self.start.get(session, self.pnl)


class C1DecisionPolicy:
    name = "c1_frozen_run_config_v1"

    def __init__(self, *, tick: float, point_value: float, fee: float, rules: C1Rules = C1Rules(),
                 roll_sessions=None):
        self.tick, self.pv, self.fee, self.rules = tick, point_value, fee, rules
        self.roll_given = roll_sessions is not None
        self.roll_sessions = set(roll_sessions or ())
        self._last_contract, self._session = None, None
        self.histories: dict[str, ArmHistory] = {}

    def describe(self) -> dict:
        return {"name": self.name, "frozen_engine": FROZEN_ENGINE, "frozen_engine_sha256": FROZEN_ENGINE_SHA256,
                "rules": self.rules.describe(), "tick": self.tick, "point_value": self.pv, "fee": self.fee,
                "roll_sessions": sorted(self.roll_sessions) if self.roll_given else "derived: first session of a new contract"}

    def observe(self, m) -> None:
        """Every minute, in order. Without a given list, a roll session is the first session on a new contract,
        known at that session's first minute (causal)."""
        if m.session != self._session:
            if not self.roll_given and self._last_contract is not None and m.contract != self._last_contract:
                self.roll_sessions.add(m.session)
            self._session, self._last_contract = m.session, m.contract

    def history(self, account: str, rows: list[dict]) -> ArmHistory:
        h = self.histories.setdefault(account, ArmHistory(account, tick=self.tick, point_value=self.pv, fee=self.fee,
                                                          trailing=self.rules.trailing_usd))
        h.update(rows)
        return h

    def decide(self, signal: dict, h: ArmHistory, *, at_ms: int, halted: str | None, active: bool) -> PolicyVerdict:
        r, day, d = self.rules, signal["session"], int(signal["direction"])
        pnl, start = h.pnl, h.session_start(day)
        available = None if h.last_exit_ms is None or et_session(h.last_exit_ms) != day else h.last_exit_ms + 60_000
        base = {"pnl": pnl, "session_start_pnl": start, "eod_floor": h.floor,
                "trades_today": h.trades.get(day, 0)}
        if day in self.roll_sessions:
            return PolicyVerdict("ROLL_SESSION_EXCLUDED", 0, base)
        if halted:
            return PolicyVerdict("ACCOUNT_CLOSED", 0, {**base, "halt_reason": halted})
        if not signal.get("signal_eligible", True):
            return PolicyVerdict("HTF_MISMATCH", 0, base)
        if active or (available is not None and at_ms < available):
            return PolicyVerdict("POSITION_OPEN", 0, base)
        if r.same_bar_reentry_block and available is not None and h.last_exit_ms >= at_ms - r.bar_minutes * 60_000:
            return PolicyVerdict("SAME_BAR_REENTRY_BLOCKED", 0, base)
        if h.trades.get(day, 0) >= r.max_trades_per_session:
            return PolicyVerdict("DAILY_TRADE_CAP", 0, base)
        if pnl - start <= -r.daily_lock_usd:
            return PolicyVerdict("DAILY_RISK_LOCK", 0, base)
        cap = min(r.risk_cap_usd, r.equity_fraction * (r.account_usd + pnl), r.daily_lock_usd + (pnl - start),
                  pnl - h.floor - r.floor_buffer_usd)
        worst = d * (signal["limit"] - signal["stop"])
        per = (worst + r.reserve_ticks * self.tick) * self.pv + self.fee
        qty = min(r.max_quantity, int(max(0, cap) // per) if per > 0 else 0,
                  int(signal["prior5_volume"] * r.liquidity_fraction))
        detail = {**base, "risk_cap": cap, "worst_points": worst, "per_contract_usd": per, "planned_quantity": qty,
                  "worst_planned_risk": qty * per}
        if worst <= 0:
            return PolicyVerdict("NONPOSITIVE_STOP_DISTANCE", 0, detail)
        if qty < 1:
            return PolicyVerdict("RISK_OR_LIQUIDITY_CAP", 0, detail)
        # Bound used above to show the frozen intra-trade floors cannot bind: loss at the stop (entry no worse than the
        # limit), one tick of stop slippage and fees, for qty contracts.
        loss = (worst + self.tick) * self.pv * qty + self.fee * qty
        if not (loss <= qty * per + 1e-7 and qty * per <= cap + 1e-7) or not math.isfinite(cap):
            return PolicyVerdict("POLICY_FLOOR_WOULD_BIND", 0, detail)
        return PolicyVerdict(None, qty, detail)
