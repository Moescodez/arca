"""GOLD-IMOM-SPEC-v1 rule and engine extension: settlement momentum, GC signal, execution on a second stream.

Built from outside the frozen engines (replay_gold.py and replay_dual.py are not edited):
- ImomRule: r_ROD = close(minute starting 12:59 ET, t) / close(minute starting 13:29 ET, prior session) - 1, same
  contract; the prior session is the most recent earlier weekday not excluded by the holiday rule. Evaluated once, at
  13:00:00 ET exactly; if the 12:59 minute is missing the clock passes 13:00 first and the session is skipped.
- make_imom_strategy: the GoldSessionStrategy clock pattern with one decision time, 13:00 ET, and a per-session log.
- ImomEngine (model gold_imom_v1 = gold_dual_stream_v1 + fixed one-contract sizing + a 13:05 entry deadline):
  one MGC contract, the frozen 1% liquidity cap on execution volume over [12:55, 13:00) (off for the GC proxy),
  the order expires at 13:05 ET, the position exits at 13:30 ET (close of the last execution minute seen, 1 tick).
  The catastrophic stop is 0.75% of the actual entry, rounded away from entry. There is no profit target: the engine
  needs one, so an unreachable sentinel at 50% from entry is used and never fires (checked in verification).
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np

from src.backtest.gold import imom_spec as spec
from src.backtest.gold.hist_calendar import excluded_sessions
from src.backtest.gold.replay_dual import DualStreamEngine
from src.backtest.gold.replay_gold import ClockMarket
from src.backtest.gold.session_engine import ET, MIN, TICK, Signal, at, away, iso, ticks

MODEL = "gold_imom_v1"
HID = "IMOM"
NS = 1_000_000_000
TERMINAL_OK = ("SIGNAL",)


class ImomRule:
    ID = HID

    def __init__(self, first: str = "2018-07-02", last: str = "2024-12-31"):
        self.excluded = set(excluded_sessions(first, last))
        self.first = first

    def prior_session(self, s: str) -> str | None:
        d = date.fromisoformat(s) - timedelta(days=1)
        while d.isoformat() >= self.first:
            if d.weekday() < 5 and d.isoformat() not in self.excluded:
                return d.isoformat()
            d -= timedelta(days=1)
        return None

    def signal(self, m, s):
        decision = at(s, "13:00", ET)
        if m.now_ns != decision:
            return "MISSING_SIGNAL_MINUTE", None, {}
        p = self.prior_session(s)
        if p is None or p not in m.data or m.data[p] is None:
            return "MISSING_REFERENCE", None, {"reference_session": p}
        if m.data[p]["contract"] != m.data[s]["contract"]:
            return "REFERENCE_OTHER_CONTRACT", None, {"reference_session": p}
        k_ref, k_sig = m.minute(p, at(p, "13:29", ET)), m.minute(s, at(s, "12:59", ET))
        if k_ref is None:
            return "MISSING_REFERENCE", None, {"reference_session": p}
        if k_sig is None:
            return "MISSING_SIGNAL_MINUTE", None, {"reference_session": p}
        ref, close = float(m.data[p]["close"][k_ref]), float(m.data[s]["close"][k_sig])
        r = close / ref - 1.0
        detail = {"reference_session": p, "reference": ref, "signal_close": close, "r_rod": r, "contract": m.data[s]["contract"]}
        if r == 0.0:
            return "ZERO_SIGNAL", None, detail
        d = 1 if r > 0 else -1
        ii, jj = m.window(s, at(s, "12:55", ET), decision)
        vol = float(m.data[s]["volume"][ii:jj].sum())
        stop = lambda e, d=d: away(e - d * spec.STOP_FRACTION * e, e)          # noqa: E731
        target = lambda e, st, d=d: ticks(e + d * 0.5 * e)                     # noqa: E731  unreachable sentinel
        return "SIGNAL", Signal(d, decision, ticks(close + d * TICK), stop, target, at(s, "13:30", ET), vol, detail), detail


def make_imom_strategy(rule: ImomRule):
    class ImomStrategy:
        ID = HID

        def __init__(self, config, evaluation_sessions, tick=TICK):
            self.evaluation = set(evaluation_sessions)
            self.market = ClockMarket(None)
            self.pending: list[int] = []
            self.session = None
            self.done = False
            self.final_reason: dict[str, str] = {}
            self.log: dict[str, dict] = {}
            self.specs: dict[str, object] = {}

        def on_minute(self, m, emit):
            self.market.push(m)
            if m.session != self.session:
                self.session = m.session
                self.pending = [at(m.session, "13:00", ET)] if m.session in self.evaluation else []
                self.done = False
            now = (m.start_utc + 60) * NS
            if self.done or not self.pending or now < self.pending[0]:
                return None
            self.pending = []
            self.done = True
            self.market.now_ns = now
            reason, sig, detail = rule.signal(self.market.view(), m.session)
            self.final_reason[m.session] = reason
            self.log[m.session] = {"reason": reason, **detail}
            if sig is None:
                return None
            key = f"{m.session}|{sig.signal_end}"
            self.specs[key] = sig
            return {"session": m.session, "contract": m.contract, "direction": sig.direction, "signal_time": iso(sig.signal_end),
                    "signal_close": ticks(sig.plan_entry - sig.direction * TICK), "limit": sig.plan_entry, "stop": sig.stop(sig.plan_entry),
                    "setup": HID, "signal_eligible": True, "prior5_volume": sig.volume, "volatility_regime": None, "spec_key": key,
                    "signal_end_ns": sig.signal_end, "time_exit_ns": sig.time_exit, "order_end_ns": at(m.session, spec.ENTRY_ORDER_END_ET, ET),
                    "detail": sig.detail}

        def structure_asof(self, _):
            return None

        hour = None
        builders: dict = {}

    return ImomStrategy


class ImomEngine(DualStreamEngine):
    """gold_imom_v1. With identical streams it is the GC proxy (liquidity_cap=False); with MGC execution, Part B."""

    def __init__(self, signal_data, exec_data, evaluation, account_mode="fixed_risk_ledger_v1", liquidity_cap=True,
                 strategy_id=spec.TRIAL, retain_events=False):
        super().__init__(signal_data, exec_data, HID, evaluation, "causal", account_mode=account_mode, rules=ImomRule(),
                         strategy_id=strategy_id, retain_events=retain_events)
        self.rule = ImomRule()
        self.strategy = make_imom_strategy(self.rule)(self.config, evaluation, self.tick)
        self.liquidity_cap = liquidity_cap
        self._emit("MODEL", model=MODEL, liquidity_cap=liquidity_cap, quantity=1, stop_fraction=spec.STOP_FRACTION,
                   entry_order_end_et=spec.ENTRY_ORDER_END_ET, spec=spec.NAME)

    def _decide_compat(self, signal, m):
        end = int(signal["signal_end_ns"])
        lo, hi = np.searchsorted(self._exec_ns, end - 5 * 60 * NS, "left"), np.searchsorted(self._exec_ns, end, "left")
        vol = float(self._exec_vol[lo:hi].sum())
        self.exec_volume_used[signal["session"]] = vol
        signal = {**signal, "prior5_volume": vol}
        d = signal["direction"]
        decision = {k: v for k, v in signal.items() if k != "detail"} | {"hypothesis": self.hid}
        ledger = self.account_mode == "fixed_risk_ledger_v1"
        worst = d * (signal["limit"] - signal["stop"])
        per = (worst + 3 * self.tick) * self.point + self.fee
        cap = 250.0 if ledger else min(250.0, 0.005 * (50000 + self.pnl), 500 + (self.pnl - self.day_start_pnl), self.pnl - self.account.floor - 1)
        decision.update(risk_cap=cap, per_contract_risk=per, planned_quantity=1)
        reason = None
        if not ledger and self.account.status != "SURVIVED":
            reason = "ACCOUNT_CLOSED"
        elif worst <= 0:
            reason = "NONPOSITIVE_STOP_DISTANCE"
        elif per > cap:
            reason = "RISK_CAP_REJECTED"
        elif self.liquidity_cap and int(vol * 0.01) < 1:
            reason = "LIQUIDITY_CAP_REJECTED"
        decision["disposition"] = reason or "ORDER_SUBMITTED"
        self.decisions.append(decision)
        self._emit("SIGNAL", direction=d, signal_time=signal["signal_time"], signal_close=signal["signal_close"], stop=signal["stop"],
                   limit=signal["limit"], setup=self.hid, contract=signal["contract"])
        self._emit("DECISION", disposition=decision["disposition"], signal_time=signal["signal_time"], planned_quantity=1, risk_cap=cap,
                   prior5_volume=vol)
        if reason is None:
            self.pending_order = {"decision": decision, "signal": signal, "session": m.session, "quantity": 1, "end_ns": int(signal["order_end_ns"])}
            self._emit("ORDER_SUBMITTED", order_type="MARKET_FIRST_MINUTE_AT_OR_AFTER_SIGNAL", direction=d, quantity=1,
                       eligible=m.iso_end_et, slip_ticks=1, expires=iso(int(signal["order_end_ns"])))

    def _fill(self, m, ts):
        order = self.pending_order
        out = super()._fill(m, ts)
        if self.position is not None and self.pending_order is None and order is not None:
            self.exit_end_ns = min(int(order["signal"]["time_exit_ns"]), at(order["session"], self.flat_hhmm, ET))
        return out

    def snapshot(self):
        return {**super().snapshot(), "execution_model": MODEL, "liquidity_cap": self.liquidity_cap}


def r_rod_offline(data, rule: ImomRule):
    """Recompute r_ROD and r_LH per session straight from a GoldMinuteData stream (verification and S9; not causal by design,
    used only after the run). Returns {session: {"contract", "r_rod", "c1259", "c1329"}} where the minutes exist."""
    idx = {}
    for i in range(data.n):
        if data.minute[i] in (12 * 60 + 59, 13 * 60 + 29):
            idx[(data.session[i], data.minute[i])] = i
    out = {}
    for s in sorted(set(data.session)):
        i59, i29 = idx.get((s, 12 * 60 + 59)), idx.get((s, 13 * 60 + 29))
        p = rule.prior_session(s)
        j = idx.get((p, 13 * 60 + 29)) if p else None
        row = {"contract": data.contract[i59] if i59 is not None else None, "reference_session": p}
        if i59 is not None:
            row["c1259"] = data.close[i59]
        if i29 is not None:
            row["c1329"] = data.close[i29]
        if i59 is not None and j is not None and data.contract[j] == data.contract[i59]:
            row["r_rod"] = data.close[i59] / data.close[j] - 1.0
        out[s] = row
    return out
