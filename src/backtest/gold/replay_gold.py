"""Gold on Arca's event-clock replay (replay_engine.ReplayEngine), without editing it.

- GoldMinuteData: full COMEX MGC sessions (18:00 ET prior day to 17:00 ET), front contract, gaps detected and logged,
  never filled.
- ClockMarket: the strategy's own store, built only from minutes the clock has pushed. Later minutes cannot reach it.
- GoldSessionStrategy: G1-G6 (session_hypotheses, unchanged) evaluated at their candidate decision times.
- GoldReplayEngine: execution mode `gold_batch_compat_v1`, the semantics of replay_session_anchor_v1 that produced
  the saved G1-G6 results. It differs from the index engine's IOC semantics on purpose (see docs/xauusd/GOLD_REPLAY.md).

Coverage: the batch engine's gap rule judged a hypothesis window, including minutes after the decision, by
whether bars existed. That is future knowledge of data availability (not prices). Mode "oracle" reproduces it from
an explicit, flagged input built outside the strategy; mode "causal" judges only minutes already seen.
"""

from __future__ import annotations

import math
from typing import Callable

import numpy as np
import pandas as pd

from src.backtest import replay_engine as base
from src.backtest import research_execution as execution
from src.backtest.gold import session_hypotheses as hy, specs
from src.backtest.gold.session_engine import ET, LON, MIN, TICK, POINT, Market, at, iso, ticks

COMPAT_MODEL = "gold_batch_compat_v1"
ENGINE_VERSION = "gold_replay_v1"
execution.PRODUCTS.setdefault("MGC", {"tick": specs.PRODUCT["tick"], "point": specs.PRODUCT["point"],
                                      "fee": specs.COSTS["round_turn_usd"]["base"], "max_qty": specs.PRODUCT["max_qty"]})


class GoldMinuteData:
    """Validated full-session minutes. Same interface as replay_engine.MinuteData; rejects rather than repairs."""

    def __init__(self, frame: pd.DataFrame):
        need = ("ts_ns", "session", "contract", "open", "high", "low", "close", "volume")
        if any(c not in frame for c in need) or frame.empty:
            raise base.ReplayDataError("MISSING_COLUMNS_OR_EMPTY")
        ts = frame.ts_ns.astype("int64").to_numpy()
        if (np.diff(ts) <= 0).any():
            raise base.ReplayDataError("UNORDERED_OR_DUPLICATE_BARS")
        if (ts % MIN != 0).any():
            raise base.ReplayDataError("BAR_NOT_ON_MINUTE")
        px = frame[["open", "high", "low", "close"]].astype(float)
        if (px <= 0).any().any() or (frame.volume < 0).any() or not np.isfinite(px.to_numpy()).all():
            raise base.ReplayDataError("NONPOSITIVE_OR_NONFINITE")
        if (px.high < px[["open", "close", "low"]].max(axis=1)).any() or (px.low > px[["open", "close", "high"]].min(axis=1)).any():
            raise base.ReplayDataError("INVALID_OHLC_GEOMETRY")
        sess = frame.session.astype(str).to_numpy()
        lo = pd.to_datetime(sess) - pd.Timedelta(days=1)
        opens = np.array([pd.Timestamp(f"{d.date()} 18:00", tz=ET).value for d in lo])
        closes = np.array([pd.Timestamp(f"{s} 17:00", tz=ET).value for s in sess])
        if ((ts < opens) | (ts >= closes)).any():
            raise base.ReplayDataError("BAR_OUTSIDE_ITS_TRADING_SESSION")
        et = pd.to_datetime(ts, utc=True).tz_convert(ET)
        self.instrument = "MGC"
        self.ts_ns = ts
        self.start_utc = (ts // 1_000_000_000).tolist()
        offset = (et.tz_localize(None) - pd.to_datetime(ts)).total_seconds().astype("int64")
        self.display = [int(s + o) for s, o in zip(self.start_utc, offset)]  # ET wall-clock seconds, for charts
        self.session = sess.tolist()
        self.contract = frame.contract.astype(str).tolist()
        self.minute = (et.hour * 60 + et.minute).astype(int).tolist()
        self.iso_et = [t.isoformat() for t in et]
        self.iso_end = [t.isoformat() for t in et + pd.Timedelta(minutes=1)]
        self.open, self.high, self.low, self.close = (px[c].tolist() for c in ("open", "high", "low", "close"))
        self.volume = frame.volume.astype(float).tolist()
        self.n = len(ts)
        self.session_start: dict[str, int] = {}
        for i, d in enumerate(self.session):
            self.session_start.setdefault(d, i)
        self.gaps = {i: int((ts[i] - ts[i - 1]) // MIN - 1) for i in range(1, self.n)
                     if self.session[i] == self.session[i - 1] and ts[i] - ts[i - 1] != MIN}

    def __deepcopy__(self, memo):
        return self

    def bar(self, i: int) -> base.MinuteBar:
        return base.MinuteBar(i, self.session[i], self.contract[i], self.start_utc[i], self.minute[i], self.iso_et[i],
                              self.iso_end[i], self.open[i], self.high[i], self.low[i], self.close[i], self.volume[i])


class ClockMarket(Market):
    """A Market holding only pushed minutes. The current session is visible up to the clock; later sessions don't exist."""

    def __init__(self, coverage: Callable[[str, int, int], bool] | None = None):
        self.order, self.data, self.atr20, self._rows, self._tr = [], {}, {}, {}, []
        self.table = pd.DataFrame({"session": []}).set_index("session")
        self._oracle = coverage

    def push(self, m: base.MinuteBar):
        s = m.session
        if s not in self._rows:
            if self.order:
                self._finish(self.order[-1])
            self.order.append(s)
            self._rows[s] = {k: [] for k in ("ts_ns", "open", "high", "low", "close", "volume")}
            self._rows[s]["contract"] = m.contract
            self.atr20[s] = float(np.mean(self._tr[-20:])) if len(self._tr) >= 20 else None
        r = self._rows[s]
        r["ts_ns"].append(m.start_utc * 1_000_000_000)
        for k in ("open", "high", "low", "close", "volume"):
            r[k].append(getattr(m, k))
        self.data[s] = None  # invalidate

    def _finish(self, s):
        d = self._arrays(s)
        prev = self.order[-2] if len(self.order) >= 2 else None
        same = prev is not None and self._rows[prev]["contract"] == self._rows[s]["contract"]
        h, l, c = float(d["high"].max()), float(d["low"].min()), float(d["close"][-1])
        pc = float(self._arrays(prev)["close"][-1]) if same else None
        self._tr.append((max(h, pc) - min(l, pc)) if pc is not None else (h - l))

    def _arrays(self, s):
        r = self._rows[s]
        return {k: np.array(r[k], dtype="int64" if k == "ts_ns" else float) for k in ("ts_ns", "open", "high", "low", "close", "volume")} | {"contract": r["contract"]}

    def view(self):
        for s in self.order:
            if self.data.get(s) is None:
                self.data[s] = self._arrays(s)
        return self

    now_ns: int | None = None   # end of the minute just closed; set by the strategy before each evaluation

    def bars5(self, s, a, b):
        """Completed 5-minute bars only. After a data gap the clock can stand inside a bar; that bar's close is not
        known yet, so it is left out until its end has passed (the batch engine only ever saw completed bars)."""
        bars = super().bars5(s, a, b)
        return bars if self.now_ns is None else [x for x in bars if x["end"] <= self.now_ns]

    def coverage_ok(self, s, a, b):
        if self._oracle is not None:
            return self._oracle(s, a, b)
        if s not in self.data:
            return False
        known = int(self.data[s]["ts_ns"][-1]) + MIN if self.now_ns is None else self.now_ns
        return super().coverage_ok(s, a, min(b, known))


def candidates(hid: str, s: str) -> list[int]:
    """Decision times (bar ends) at which each frozen hypothesis can first signal."""
    five = 5 * MIN
    spans = {"G1": (at(s, "08:10", LON), at(s, "10:00", LON)), "G2": (at(s, "07:05", LON), at(s, "08:15", ET)),
             "G3": (at(s, "09:00", ET), at(s, "10:30", ET)), "G5": (at(s, "08:30", ET), at(s, "13:00", ET)),
             "G6": (at(s, "08:30", ET), at(s, "10:30", ET))}
    if hid == "G4":
        return [at(s, "08:21", ET)]
    a, b = spans[hid]
    return list(range(a, b + 1, five))


def oracle_from(full: Market) -> Callable[[str, int, int], bool]:
    """COVERAGE ORACLE (non-causal, flagged): window coverage judged on the full session, as the batch engine did."""
    return lambda s, a, b: full.coverage_ok(s, a, b)


ACCOUNT_MODES = {
    "frozen_research_v1": "Frozen research account: $250 cap, 0.5% of equity, $500 daily lock, $2,000 trailing floor; no new trades once breached",
    "fixed_risk_ledger_v1": "Research ledger: every signal sized as if the account were fresh ($250 cap); no daily lock, floor or closure. "
                            "Trades are independent of earlier results. The frozen account is still observed and reported, not enforced",
}


def make_strategy(hid: str, coverage_mode: str, oracle: Callable | None, rules=None):
    if coverage_mode not in ("oracle", "causal"):
        raise ValueError("coverage_mode")
    if coverage_mode == "oracle" and oracle is None:
        raise ValueError("coverage_mode='oracle' reproduces gold_sessions_v1 only and needs the flagged oracle passed explicitly")
    if coverage_mode == "causal" and oracle is not None:
        raise ValueError("an oracle cannot be combined with causal coverage")
    h = rules if rules is not None else hy.ALL[hid]

    class GoldSessionStrategy:
        ID = hid

        def __init__(self, config, evaluation_sessions, tick=TICK):
            self.evaluation = set(evaluation_sessions)
            self.market = ClockMarket(oracle if coverage_mode == "oracle" else None)
            self.pending: list[int] = []
            self.session = None
            self.final_reason: dict[str, str] = {}
            self.specs: dict[str, object] = {}

        def on_minute(self, m: base.MinuteBar, emit):
            self.market.push(m)
            if m.session != self.session:
                self.session = m.session
                self.pending = candidates(hid, m.session) if m.session in self.evaluation else []
                self.done = False
            now = (m.start_utc + 60) * 1_000_000_000
            if self.done or not self.pending or now < self.pending[0]:
                return None
            while self.pending and self.pending[0] <= now:
                self.pending.pop(0)
            self.market.now_ns = now
            reason, sig = h.signal(self.market.view(), m.session)
            self.final_reason[m.session] = reason
            if sig is None:
                if reason not in ("NO_SIGNAL", "NO_SWEEP", "NO_RECLAIM", "NO_PULLBACK"):
                    self.done = True  # terminal for the session (filter, history, coverage)
                return None
            self.done = True
            if sig.signal_end < now:
                emit("EXECUTION_UNCERTAIN", code="SIGNAL_SEEN_LATE", minute=m.iso_et, note="Signal bar ended before this minute; a data gap delayed it.",
                     open=m.open, high=m.high, low=m.low, close=m.close)
            key = f"{m.session}|{sig.signal_end}"
            self.specs[key] = sig
            plan_stop = sig.stop(sig.plan_entry) if callable(sig.stop) else sig.stop
            return {"session": m.session, "contract": m.contract, "direction": sig.direction, "signal_time": iso(sig.signal_end),
                    "signal_close": ticks(sig.plan_entry - sig.direction * TICK), "limit": sig.plan_entry, "stop": plan_stop,
                    "setup": hid, "signal_eligible": True, "prior5_volume": sig.volume, "volatility_regime": None, "spec_key": key,
                    "signal_end_ns": sig.signal_end, "time_exit_ns": sig.time_exit, "detail": sig.detail}

        def structure_asof(self, _):
            return None

        hour = None
        builders: dict = {}

    return GoldSessionStrategy


class ExitPolicy:
    """Extension point for future, separately registered research (forecast-scaled, trailing, longer holds).

    on_fill sets the initial stop and target from the fill. on_minute runs after each closed minute while the position
    is open and may move the stop or target for later minutes only; it sees the engine state at the clock and nothing
    later. The default changes nothing, which is gold_batch_compat_v1.
    """

    name = "fixed_compat_v1"

    def on_fill(self, engine, signal, entry, stop, target):
        return stop, target

    def on_minute(self, engine, position, minute):
        return None


class EntryPolicy:
    """Extension point for selective entries (forecast-informed filters, fewer and better trades), each a future,
    separately registered research version.

    review runs after the risk sizing of a signal and before any order. It sees the engine state at the clock,
    including engine.current_forecast (None until the frozen forecast is emitted at 08:20 ET), and nothing later.
    Return None to allow, or a short reason string to skip the signal (recorded as ENTRY_FILTERED:<reason>).
    It may also lower the quantity through decision["planned_quantity"], never raise it. The default allows
    everything, which is gold_batch_compat_v1.
    """

    name = "allow_all_compat_v1"

    def review(self, engine, signal, decision):
        return None


class GoldReplayEngine(base.ReplayEngine):
    """Event-clock replay with gold_batch_compat_v1 execution. Evidence chain, events, stepping and the look-ahead
    guard come from replay_engine.ReplayEngine unchanged."""

    model = COMPAT_MODEL

    def __init__(self, data: GoldMinuteData, hid: str, evaluation: list[str], coverage_mode="causal", oracle=None,
                 flat_hhmm="16:55", retain_events=False, exit_policy: ExitPolicy | None = None, forecast_provider=None,
                 entry_policy: EntryPolicy | None = None, account_mode: str = "frozen_research_v1", rules=None,
                 strategy_id: str | None = None):
        if account_mode not in ACCOUNT_MODES:
            raise ValueError(f"account_mode must be one of {sorted(ACCOUNT_MODES)}")
        config = {"id": strategy_id or f"TF-GOLD-SESSION-{hid}-v1", "exit": "2R", "tf": 5, "reward_risk": 2, "model": COMPAT_MODEL, "coverage": coverage_mode}
        if account_mode != "frozen_research_v1":
            config["account_mode"] = account_mode   # only when non-default, so recorded evidence chains stay valid
        super().__init__(data, config, {"evaluation_sessions": evaluation, "roll_sessions": []}, product="MGC", slip=1,
                         strategy_cls=make_strategy(hid, coverage_mode, oracle, rules), retain_events=retain_events)
        self.account_mode, self.strategy_id = account_mode, config["id"]
        self.hid, self.flat_hhmm, self.coverage_mode = hid, flat_hhmm, coverage_mode
        self.exit_end_ns = None
        self.prev_bar = None
        self.exit_policy = exit_policy or ExitPolicy()
        self.entry_policy = entry_policy or EntryPolicy()
        self.forecast_provider, self.current_forecast, self._forecast_day = forecast_provider, None, None

    # --- clock --------------------------------------------------------------------------------------------------
    def _tick(self):
        m = self.data.bar(self.cursor)
        ts = self.data.ts_ns[self.cursor]
        if self.position is not None and (m.session != self.day or ts >= self.exit_end_ns):
            self._time_exit()
        if self.pending_order is not None and (m.session != self.pending_order["session"] or ts >= self.pending_order["end_ns"]):
            self._reject(self.pending_order, "ENTRY_MINUTE_MISSING", m)
        if m.session != self.day:
            self._open_session(m)
        if self.cursor in self.data.gaps:
            self.clock_iso, self.clock_utc = m.iso_et, m.start_utc
            self._emit("DATA_GAP", missing_minutes=self.data.gaps[self.cursor], resumed=m.iso_et, note="No bars were invented.")
        self.clock_iso, self.clock_utc = m.iso_et, m.start_utc
        if self.pending_order is not None:
            self._fill(m, ts)
        self.clock_iso, self.clock_utc = m.iso_end_et, m.start_utc + 60
        if self.position is not None:
            self._manage_compat(m, ts)
        self._maybe_forecast(m, ts)
        self.cursor += 1
        self.last_close, self.last_contract, self.prev_bar = m.close, m.contract, (m, ts)
        self._advance_chain(f"T|{m.start_utc}|{m.open!r}|{m.high!r}|{m.low!r}|{m.close!r}|{m.volume!r}|{self.pnl!r}")
        signal = self.strategy.on_minute(m, self._emit)
        if signal is not None:
            self._decide_compat(signal, m)

    def run(self):
        self.step(self.data.n)
        if self.position is not None:
            self._time_exit()
        if not self.day_closed:
            self._close_session()
        return self

    def _maybe_forecast(self, m, ts):
        """Emit the frozen forecast once per evaluation session when the clock reaches 08:20 ET. Off when no provider."""
        if self.forecast_provider is None or m.session not in self.evaluation or self._forecast_day == m.session:
            return
        if ts + MIN >= at(m.session, "08:20", ET):
            self._forecast_day = m.session
            self.current_forecast = self.forecast_provider(m.session)
            if self.current_forecast is not None:
                self._emit("FORECAST", **{**self.current_forecast, "session": m.session})

    # --- decisions and orders -------------------------------------------------------------------------------------
    def _decide_compat(self, signal, m):
        d = signal["direction"]
        reason = None
        decision = {k: v for k, v in signal.items() if k != "detail"} | {"hypothesis": self.hid}
        ledger = self.account_mode == "fixed_risk_ledger_v1"
        if not ledger and self.account.status != "SURVIVED":
            reason = "ACCOUNT_CLOSED"
        else:
            worst = d * (signal["limit"] - signal["stop"])
            if worst <= 0:
                reason = "NONPOSITIVE_STOP_DISTANCE"
            else:
                cap = 250.0 if ledger else min(250.0, 0.005 * (50000 + self.pnl), 500 + (self.pnl - self.day_start_pnl), self.pnl - self.account.floor - 1)
                per = (worst + 3 * self.tick) * self.point + self.fee
                qty = min(10, int(max(0.0, cap) // per)) if per > 0 else 0
                decision.update(risk_cap=cap, per_contract_risk=per, planned_quantity=qty)
                if qty < 1:
                    reason = "RISK_OR_LIQUIDITY_CAP"
                elif qty > int(signal["prior5_volume"] * 0.01):
                    reason = "LIQUIDITY_CAP_REJECTED"
                else:
                    sized = qty
                    skip = self.entry_policy.review(self, signal, decision)
                    if skip is not None:
                        reason = f"ENTRY_FILTERED:{skip}"
                    elif not isinstance(decision.get("planned_quantity"), int) or not 1 <= decision["planned_quantity"] <= sized:
                        raise ValueError("EntryPolicy may only lower planned_quantity to a whole number of at least 1")
        decision["disposition"] = reason or "ORDER_SUBMITTED"
        self.decisions.append(decision)
        self._emit("SIGNAL", direction=d, signal_time=signal["signal_time"], signal_close=signal["signal_close"], stop=signal["stop"],
                   limit=signal["limit"], setup=self.hid, contract=signal["contract"])
        self._emit("DECISION", disposition=decision["disposition"], signal_time=signal["signal_time"],
                   planned_quantity=decision.get("planned_quantity"), risk_cap=decision.get("risk_cap"))
        if reason is None:
            end = min(signal["time_exit_ns"], at(signal["session"], self.flat_hhmm, ET))
            self.pending_order = {"decision": decision, "signal": signal, "session": m.session, "quantity": decision["planned_quantity"], "end_ns": end}
            self._emit("ORDER_SUBMITTED", order_type="MARKET_FIRST_MINUTE_AT_OR_AFTER_SIGNAL", direction=d, quantity=decision["planned_quantity"],
                       eligible=m.iso_end_et, slip_ticks=1)

    def _reject(self, order, reason, m):
        self.pending_order = None
        order["decision"]["disposition"] = reason
        self._emit("ORDER_REJECTED", reason=reason, minute_open=None, limit=order["signal"]["limit"], stop=order["signal"]["stop"])

    def _fill(self, m, ts):
        order = self.pending_order
        sig = self.strategy.specs[order["signal"]["spec_key"]]
        d, qty = sig.direction, order["quantity"]
        entry = ticks(m.open + d * self.tick)
        stop = sig.stop(entry) if callable(sig.stop) else sig.stop
        if d * (entry - stop) <= 0:
            return self._reject(order, "GAP_INVALIDATED_STOP", m)
        target = sig.target(entry, stop)
        if target is None or d * (target - entry) <= 0:
            return self._reject(order, "TARGET_INVALID", m)
        stop, target = self.exit_policy.on_fill(self, order["signal"], entry, stop, target)
        self.pending_order = None
        order["decision"]["disposition"] = "FILLED"
        opening = (d * (entry - stop) + self.tick) * self.point * qty + self.fee * qty
        self.position = base.Position(d, entry, stop, target, d * (entry - stop), qty, opening, self.pnl, self.account.floor,
                                      self.day_start_pnl - 500, order["signal"], m.iso_et)
        self.position.worst_eq, self.position.entry_ts, self.position.planned = 0.0, ts, order["decision"]["per_contract_risk"] * qty
        self.position.mfe_full, self.position.mae_full = 0.0, 0.0
        self.exit_end_ns = order["end_ns"]
        self._emit("ORDER_FILLED", direction=d, quantity=qty, price=entry, minute_open=m.open, slip_ticks=1, stop=stop, target=target,
                   initial_risk_usd=opening, contract=order["signal"]["contract"], note="Market at the first minute at or after the signal, 1 adverse tick.")

    # --- position management (gold_batch_compat_v1) ---------------------------------------------------------------
    def _manage_compat(self, m, ts):
        p = self.position
        d, qty, entry, stop, target = p.direction, p.quantity, p.entry, p.stop, p.target
        adverse, favourable = (m.low, m.high) if d == 1 else (m.high, m.low)
        p.worst_eq = min(p.worst_eq, d * (adverse - entry) * self.point * qty - self.fee * qty)
        p.mfe_full = max(p.mfe_full, d * (favourable - entry))
        p.mae_full = max(p.mae_full, d * (entry - adverse))
        first = ts == p.entry_ts
        if not first and d * (m.open - stop) <= 0:
            return self._exit(m, m.open, "STOP_GAP")
        if d * (adverse - stop) <= 0:
            return self._exit(m, ticks(stop - d * self.tick), "STOP")
        if not first and d * (favourable - target) >= self.tick - 1e-9:
            return self._exit(m, target, "TARGET")
        self.exit_policy.on_minute(self, p, m)  # may move p.stop / p.target for later minutes only

    def _time_exit(self):
        m, _ = self.prev_bar
        reason = "TIME_EXIT" if self.exit_end_ns == self.position.signal["time_exit_ns"] else "FLAT_1655"
        saved_iso = self.clock_iso
        self.clock_iso = m.iso_end_et
        self._exit(m, ticks(m.close - self.position.direction * self.tick), reason)
        self.clock_iso = saved_iso

    def _exit(self, m, price, reason):
        p = self.position
        d, qty = p.direction, p.quantity
        gross = d * (price - p.entry) * self.point * qty
        net = gross - self.fee * qty
        self.account.observe(self.pnl + p.worst_eq, m.iso_et)
        self.pnl += net
        sig = p.signal
        trade = {"session": sig["session"], "hypothesis": self.hid, "contract": sig["contract"], "direction": d, "signal_time": sig["signal_time"],
                 "entry_time": p.entry_time, "exit_time": m.iso_et, "entry": p.entry, "initial_stop": p.stop, "target": p.target, "exit": price,
                 "exit_reason": reason, "quantity": qty, "gross_pnl": gross, "fees": self.fee * qty, "net_pnl": net, "initial_risk_usd": p.opening_risk,
                 "net_r": net / p.opening_risk, "planned_risk_usd": p.planned, "cumulative_net": self.pnl,
                 "replay_mfe_points": max(0.0, p.mfe_full), "replay_mae_points": max(0.0, p.mae_full)}
        self.trades.append(trade)
        self.day_trades += 1
        self.position = None
        self._emit("POSITION_EXIT", reason=reason, price=price, bar_start=m.iso_et, direction=d, quantity=qty, gross_pnl=gross, fees=self.fee * qty,
                   net_pnl=net, cumulative_net=self.pnl, account_status=self.account.status)

    def _close_session(self):
        if self.position is not None:
            self._time_exit()
        super()._close_session()

    def snapshot(self):
        p = self.position
        return {"clock_et": self.clock_iso, "cursor": self.cursor, "session": self.day, "contract": self.last_contract, "model": COMPAT_MODEL,
                "coverage_mode": self.coverage_mode, "entry_policy": self.entry_policy.name, "exit_policy": self.exit_policy.name,
                "account_mode": self.account_mode, "strategy_id": self.strategy_id,
                "position": None if p is None else {"direction": p.direction, "quantity": p.quantity, "entry": p.entry, "stop": p.stop, "target": p.target,
                                                    "entry_time": p.entry_time,
                                                    "unrealized_net": p.direction * (self.last_close - p.entry) * self.point * p.quantity - self.fee * p.quantity,
                                                    "mfe_points": p.mfe_full, "mae_points": p.mae_full},
                "pending_order": None if self.pending_order is None else {"direction": self.pending_order["signal"]["direction"], "quantity": self.pending_order["quantity"]},
                "closed_net": self.pnl, "session_net": self.pnl - self.day_start_pnl, "trades_total": len(self.trades),
                "account": {"status": self.account.status, "floor": self.account.floor}, "chain_hash": self.chain, "events": self.seq, "done": self.done}
