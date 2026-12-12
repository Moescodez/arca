"""Prop-account simulator: Arca's paper trades under versioned Tradeify Select rules. Offline; integer cents and ticks.

Input is a trade sequence from any Arca paper journal (historical reproduction or forward paper), each trade with its
fill, stop, exit, quantity and the worst adverse excursion while open (`excursions`, from the same minute bars). The
same sequence runs through every account profile (`configs/tradeify/select_rules_*.json`), in two separated modes:

- **fixed**: the strategy's own quantity on every account; a trade above the account's contract limit is refused.
- **scaled**: each account sizes the same signal and stop to its own budget, `risk_fraction x max drawdown`
  (default 1/8, C1's own $250 of $2,000), over (stop distance + 3 ticks) x tick value + commission, capped by the
  account's contract limit and the signal's 1% volume cap.

Account mechanics (per the rules file): the end-of-day trailing floor (highest EOD balance - max drawdown), enforced
intraday on the trade's worst equity; the funded lock at start + $100; the soft daily loss limit (liquidated at the
limit, then no more trades that day: optimistic, as the rules warn); contract scaling from EOD profit, next day,
cumulative; the evaluation target with the consistency cap; Flex payouts every 5 winning days (50% of total profit,
capped) and Daily payouts above the buffer (2x cycle profit, capped); 90% to the trader; $250 minimum; purchase and
reset costs. Nothing here knows an account's nominal size except through these rules, so no size can win by label.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

ET = ZoneInfo("America/New_York")
LOCK_OFFSET_CENTS = 10_000          # funded floor locks at start + $100
RESERVE_TICKS = 3                   # C1's frozen sizing reserve


def load_rules(path: Path) -> dict:
    rules = json.loads(Path(path).read_text())
    if rules.get("schema") != "tradeify_select_rules_v1":
        raise ValueError("unknown rules schema")
    return rules


@dataclass(frozen=True)
class TradeUnit:
    """One trade, per contract, in ticks. `quantity` is the strategy's own size (fixed mode)."""
    signal_id: str
    session: str
    side: int
    stop_ticks: int                 # |fill - stop|
    gross_ticks: int                # side x (exit - fill)
    adverse_ticks: int              # worst excursion against the position while open, >= 0
    quantity: int
    liquidity_cap: int | None
    tick_value_cents: int


@dataclass
class DayRecord:
    session: str
    net_cents: int = 0
    trades: int = 0
    refused: list = field(default_factory=list)


class Account:
    """One account's life under one profile. Every amount is integer cents."""

    def __init__(self, profile: dict, *, commission_cents: int, extra_slip_ticks: int = 0, split_percent: int = 90,
                 min_payout_cents: int = 25_000):
        self.p, self.commission, self.slip = profile, commission_cents, extra_slip_ticks
        self.split, self.min_payout = split_percent, min_payout_cents
        self.start = profile["start_cents"]
        self.balance = self.start
        self.eod_high = self.start
        self.floor = self.start - profile["max_drawdown_cents"]
        self.locked = False
        self.status = "ACTIVE"              # ACTIVE, PASSED, FAILED
        self.days: list[DayRecord] = []
        self.day: DayRecord | None = None
        self.day_start_balance = self.start
        self.paused = False
        self.tier_micros = profile["scaling"][0][1] if profile["kind"] == "funded" else profile["max_micros"]
        self.winning_days = 0
        self.cycle_start_balance = self.start
        self.payouts: list[dict] = []
        self.worst_utilisation = 0.0        # max (floor distance used) / max drawdown
        self.failure = None

    # ---- session ----------------------------------------------------------------------------------------------
    def open_session(self, session: str) -> None:
        self.day = DayRecord(session)
        self.day_start_balance = self.balance
        self.paused = False

    def contract_limit(self) -> int:
        return self.tier_micros

    def _refuse(self, unit: TradeUnit, reason: str) -> dict:
        self.day.refused.append((unit.signal_id, reason))
        return {"taken": False, "reason": reason}

    def trade(self, unit: TradeUnit, quantity: int) -> dict:
        if self.status != "ACTIVE":
            return self._refuse(unit, f"ACCOUNT_{self.status}")
        if self.paused:
            return self._refuse(unit, "DAILY_LOSS_LIMIT_PAUSE")
        if quantity < 1:
            return self._refuse(unit, "SIZE_BELOW_ONE")
        if quantity > self.contract_limit():
            return self._refuse(unit, f"CONTRACT_LIMIT_{self.contract_limit()}")
        tv, c = unit.tick_value_cents, self.commission
        half = c * quantity // 2
        worst = self.balance - (unit.adverse_ticks + self.slip) * tv * quantity - half
        dll = self.p.get("dll_cents")
        dll_level = self.day_start_balance - dll if dll else None
        # Whichever level the worst equity reaches first is the higher one.
        level, kind = self.floor, "FLOOR"
        if dll_level is not None and dll_level > self.floor:
            level, kind = dll_level, "DLL"
        used = (self.eod_high - worst) / self.p["max_drawdown_cents"]
        self.worst_utilisation = max(self.worst_utilisation, used)
        self.day.trades += 1
        if worst <= level:
            loss = self.balance - level                     # liquidated at the level (optimistic: no slippage)
            self.balance = level
            self.day.net_cents -= loss
            if kind == "FLOOR":
                self.status, self.failure = "FAILED", f"TRAILING_DRAWDOWN {self.day.session}"
                return {"taken": True, "net_cents": -loss, "event": "BREACH"}
            self.paused = True
            return {"taken": True, "net_cents": -loss, "event": "DAILY_LOSS_LIMIT"}
        net = (unit.gross_ticks - 2 * self.slip) * tv * quantity - c * quantity
        self.balance += net
        self.day.net_cents += net
        return {"taken": True, "net_cents": net, "event": None}

    def close_session(self) -> list[dict]:
        """End of day: trail and lock the floor, scale, check the target, and take any payout due."""
        day, events = self.day, []
        self.days.append(day)
        if self.status != "ACTIVE":
            return events
        self.eod_high = max(self.eod_high, self.balance)
        p = self.p
        if p["kind"] == "funded" and not self.locked and self.balance >= p["lock_trigger_cents"]:
            self.locked = True
        self.floor = self.start + LOCK_OFFSET_CENTS if self.locked else max(self.floor, self.eod_high - p["max_drawdown_cents"])
        if p["kind"] == "evaluation":
            profit = self.balance - self.start
            best = max((d.net_cents for d in self.days), default=0)
            if profit >= p["profit_target_cents"] and best * 100 <= p["consistency_percent"] * profit:
                self.status = "PASSED"
                events.append({"event": "PASSED", "session": day.session, "days": len(self.days)})
            return events
        profit = self.balance - self.start
        for threshold, micros in p["scaling"]:
            if profit >= threshold:
                self.tier_micros = max(self.tier_micros, micros)     # cumulative, effective next day
        cycle = self.balance - self.cycle_start_balance
        amount = 0
        if p["policy"] == "FLEX":
            if day.net_cents >= p["winning_day_cents"]:
                self.winning_days += 1
            if self.winning_days >= p["payout_every_winning_days"] and cycle > 0 and profit > 0:
                amount = min(profit * p["payout_percent_of_profit"] // 100, p["payout_cap_cents"])
        else:
            room = self.balance - (self.start + p["buffer_cents"])
            if cycle > 0 and room > 0:
                multiple = p.get("payout_multiple_of_cycle_profit", 2)
                amount = min(multiple * cycle, p["payout_cap_cents"], room)
        if amount >= self.min_payout:
            if p["policy"] == "FLEX" and not self.locked:
                self.locked = True                              # a Flex payout before the lock locks it now
                self.floor = self.start + LOCK_OFFSET_CENTS
            self.balance -= amount
            self.cycle_start_balance = self.balance
            self.winning_days = 0
            paid = amount * self.split // 100
            self.payouts.append({"session": day.session, "withdrawn_cents": amount, "trader_cents": paid})
            events.append({"event": "PAYOUT", "session": day.session, "withdrawn_cents": amount, "trader_cents": paid})
        return events


def size(unit: TradeUnit, account: Account, mode: str, risk_fraction_den: int = 8) -> int:
    if mode == "fixed":
        return unit.quantity
    budget = account.p["max_drawdown_cents"] // risk_fraction_den
    per = (unit.stop_ticks + RESERVE_TICKS) * unit.tick_value_cents + account.commission
    qty = min(account.contract_limit(), budget // per)
    return min(qty, unit.liquidity_cap) if unit.liquidity_cap is not None else qty


def lifecycle(sessions: list[str], trades: list[TradeUnit], rules: dict, *, size_label: str, policy: str, mode: str,
              extra_slip_ticks: int = 0) -> dict:
    """Evaluation -> funded (policy) -> on failure buy again, across the whole sequence. Costs and payouts in cents."""
    profiles = rules["profiles"]
    ev, fu = profiles[f"SELECT_{size_label}_EVAL"], profiles[f"SELECT_{size_label}_{policy}"]
    commission = rules["common"]["commission_cents_round_turn"]["MNQ"]
    by_session: dict[str, list[TradeUnit]] = {}
    for t in trades:
        by_session.setdefault(t.session, []).append(t)
    cost = ev["price_cents"]
    purchases, resets, evals_failed, funded_failed, passes = 1, 0, 0, 0, []
    account = Account(ev, commission_cents=commission, extra_slip_ticks=extra_slip_ticks)
    phase, sessions_in_eval, payouts, taken, refused, util = "EVAL", 0, [], 0, {}, 0.0
    first_pass = None
    for i, day in enumerate(sessions):
        account.open_session(day)
        if phase == "EVAL":
            sessions_in_eval += 1
        for unit in by_session.get(day, []):
            result = account.trade(unit, size(unit, account, mode))
            if result["taken"]:
                taken += 1
            else:
                refused[result["reason"]] = refused.get(result["reason"], 0) + 1
        events = account.close_session()
        util = max(util, account.worst_utilisation)
        payouts += [dict(e, phase=phase) for e in events if e["event"] == "PAYOUT"]
        if account.status == "PASSED":
            passes.append({"session": day, "sessions_in_evaluation": sessions_in_eval})
            first_pass = first_pass or i + 1
            account, phase, sessions_in_eval = Account(fu, commission_cents=commission, extra_slip_ticks=extra_slip_ticks), "FUNDED", 0
        elif account.status == "FAILED":
            if phase == "EVAL":
                evals_failed += 1
                if ev["reset_cents"] is not None:
                    cost += ev["reset_cents"]
                    resets += 1
                else:
                    cost += ev["price_cents"]
                    purchases += 1
            else:
                funded_failed += 1
                cost += ev["price_cents"]
                purchases += 1
            account, phase, sessions_in_eval = Account(ev, commission_cents=commission, extra_slip_ticks=extra_slip_ticks), "EVAL", 0
    trader = sum(p["trader_cents"] for p in payouts)
    unwithdrawn = account.balance - account.start if phase == "FUNDED" else 0
    return {"size": size_label, "policy": policy, "mode": mode, "sessions": len(sessions), "trades_taken": taken,
            "trades_refused": refused, "evaluations_passed": len(passes), "first_pass_session_index": first_pass,
            "evaluations_failed": evals_failed, "funded_failures": funded_failed, "purchases": purchases,
            "resets": resets, "cost_cents": cost, "payouts": len(payouts), "withdrawn_cents": sum(p["withdrawn_cents"] for p in payouts),
            "trader_received_cents": trader, "net_cash_cents": trader - cost, "final_phase": phase,
            "unwithdrawn_funded_profit_cents": unwithdrawn, "max_drawdown_utilisation": round(util, 4)}


def block_resample(sessions: list[str], trades: list[TradeUnit], *, block: int, seed: int, draws: int):
    """Dependence-aware resampling: whole consecutive-session blocks (with their trades), same length as the sample.
    Yields (sessions, trades) with fresh session labels so blocks never merge."""
    rng = np.random.default_rng(seed)
    by_session: dict[str, list[TradeUnit]] = {}
    for t in trades:
        by_session.setdefault(t.session, []).append(t)
    n = len(sessions)
    for _ in range(draws):
        out_sessions, out_trades = [], []
        while len(out_sessions) < n:
            s = int(rng.integers(0, n - block + 1))
            for day in sessions[s:s + block]:
                if len(out_sessions) == n:
                    break
                label = f"r{len(out_sessions):05d}"
                out_sessions.append(label)
                out_trades += [TradeUnit(**{**t.__dict__, "session": label}) for t in by_session.get(day, [])]
        yield out_sessions, out_trades


def excursions(trades: list[dict], bars: dict[int, tuple[int, int]]) -> dict[str, int]:
    """Worst adverse excursion in ticks for each closed paper trade, from minute bars {minute_start_ms: (high, low)}.
    Every minute from the entry minute to the exit minute counts at its extreme; on a stop exit the excursion is capped
    at the stop fill, because the position no longer exists beyond it."""
    out = {}
    for t in trades:
        side, entry = t["side"], t["entry_fill"]
        worst = max(0, side * (entry - t["exit_fill"]))
        for ms in range(t["entry_at_ms"], t["exit_at_ms"] + 60_000, 60_000):
            high, low = bars[ms]
            worst = max(worst, side * (entry - (low if side == 1 else high)))
        if t["exit_kind"] == "stop":
            worst = min(worst, side * (entry - t["exit_fill"]))
        out[t["client_id"]] = worst
    return out


def units_from_journal(report: dict, rows: list[dict], arm: str, bars: dict[int, tuple[int, int]],
                       tick_value_cents: int = 50, liquidity_fraction_pct: int = 1) -> list[TradeUnit]:
    """Closed trades of one arm of an Arca paper report, with each signal's 5-minute volume from the journal."""
    payload = {e["signal_id"]: e["payload"] for e in rows if e["type"] == "SIGNAL"}
    trades = [t for t in report["arms"][arm]["trades"] if t["exit_kind"] != "OPEN"]
    worst = excursions(trades, bars)
    units = []
    for t in trades:
        sid = t["client_id"][len(arm) + 1:]
        vol = payload.get(sid, {}).get("prior5_volume")
        units.append(TradeUnit(signal_id=sid, session=t["session"], side=t["side"],
                               stop_ticks=abs(t["entry_fill"] - t["stop"]),
                               gross_ticks=t["side"] * (t["exit_fill"] - t["entry_fill"]),
                               adverse_ticks=worst[t["client_id"]], quantity=t["quantity"],
                               liquidity_cap=None if vol is None else int(vol) * liquidity_fraction_pct // 100,
                               tick_value_cents=tick_value_cents))
    return units


def session_of(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone(ET).date().isoformat()
