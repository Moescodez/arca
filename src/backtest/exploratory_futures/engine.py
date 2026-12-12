"""Development-only replay for frozen next-generation futures hypotheses."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import NORMALIZED_ROOT, ROOT
from src.backtest.futures_admission import REPORT_ROOT
from src.backtest.exploratory_futures.specs import build_exploratory_specs


OUT = REPORT_ROOT / "exploratory_next_generation"
TICK = 0.25
POINT_VALUE = {"ES": 50.0, "NQ": 20.0}


@dataclass
class ExploratoryTrade:
    candidate_id: str
    spec_sha256: str
    product: str
    contract: str
    session_end_date: str
    regime: str
    direction: str
    signal_time: str
    entry_time: str
    entry_price: float
    stop_price: float
    target_price: float
    exit_time: str
    exit_price: float
    exit_reason: str
    initial_risk_usd: float
    net_pnl_usd: float
    net_r: float


def _load_development(product: str) -> tuple[pd.DataFrame, list[str], set[str]]:
    quality = pd.read_csv(REPORT_ROOT / f"{product}_session_quality.csv")
    admitted = quality.loc[quality.admitted.astype(bool), "session_end_date"].astype(str).tolist()
    development = admitted[: int(len(admitted) * .50)]
    rolls = pd.read_csv(NORMALIZED_ROOT / f"{product}_roll_calendar.csv")
    roll_days = set(rolls.loc[rolls.rolled.astype(bool), "session_end_date"].astype(str))
    frame = pd.read_csv(NORMALIZED_ROOT / f"{product}_continuous_unadjusted_1min.csv.gz")
    frame = frame[frame.session_end_date.astype(str).isin(set(development))].copy()
    frame["timestamp_utc"] = pd.to_datetime(frame.timestamp_utc, utc=True)
    frame["timestamp_et"] = frame.timestamp_utc.dt.tz_convert("America/New_York")
    local_day = frame.timestamp_et.dt.date.astype(str)
    clock = frame.timestamp_et.dt.time
    frame = frame[(local_day == frame.session_end_date.astype(str)) &
                  (clock >= pd.Timestamp("09:30").time()) & (clock < pd.Timestamp("16:00").time())]
    return frame, development, roll_days


def _bars5(minutes: pd.DataFrame) -> pd.DataFrame:
    work = minutes.copy()
    work["pv"] = ((work.high + work.low + work.close) / 3.0) * work.volume
    bars = work.set_index("timestamp_et").resample("5min", origin="start_day").agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), volume=("volume", "sum"), pv=("pv", "sum"),
    ).dropna()
    bars["end"] = bars.index + pd.Timedelta(minutes=5)
    bars["vwap"] = bars.pv.cumsum() / bars.volume.cumsum()
    return bars


def _summary(minutes: pd.DataFrame, bars: pd.DataFrame) -> dict[str, Any]:
    return {"session": str(minutes.session_end_date.iloc[0]), "contract": str(minutes.selected_contract.iloc[0]),
            "high": float(minutes.high.max()), "low": float(minutes.low.min()), "close": float(minutes.close.iloc[-1]),
            "range": float(minutes.high.max() - minutes.low.min()),
            "slots": {stamp.strftime("%H:%M"): float(row.volume) for stamp, row in bars.iterrows()}}


def _regime(history: list[dict[str, Any]]) -> str:
    if len(history) < 20:
        return "insufficient_history"
    recent = history[-20:]
    if len(history) >= 100 and np.mean([row["range"] for row in recent]) > np.median([row["range"] for row in history[-100:]]):
        return "high_volatility"
    closes = np.array([row["close"] for row in recent])
    if closes[-1] > closes.mean() and closes[-1] > closes[-5]:
        return "bull"
    if closes[-1] < closes.mean() and closes[-1] < closes[-5]:
        return "bear"
    return "sideways"


def _volume_baseline(history: list[dict[str, Any]], contract: str, slot: str) -> float | None:
    values = [row["slots"][slot] for row in history if row["contract"] == contract and slot in row["slots"]]
    return float(np.median(values[-20:])) if len(values) >= 20 else None


def _signal(candidate: str, bars: pd.DataFrame, history: list[dict[str, Any]], contract: str) -> tuple[dict[str, Any] | None, str]:
    opening = bars[(bars.index.time >= pd.Timestamp("09:30").time()) &
                   (bars.index.time < pd.Timestamp("10:00").time())]
    if candidate != "explore-prior-session-liquidity-sweep-v1" and len(opening) != 6:
        return None, "incomplete_opening_range"
    if candidate == "explore-prior-session-liquidity-sweep-v1":
        prior = history[-1] if history and history[-1]["contract"] == contract else None
        if prior is None:
            return None, "missing_immediate_same_contract_reference"
        window = bars[(bars.end.dt.time >= pd.Timestamp("09:40").time()) &
                      (bars.end.dt.time <= pd.Timestamp("11:30").time())]
        for _, bar in window.iterrows():
            long = float(bar.low) <= prior["low"] - TICK and float(bar.close) >= prior["low"] + TICK
            short = float(bar.high) >= prior["high"] + TICK and float(bar.close) <= prior["high"] - TICK
            if long != short:
                direction = "long" if long else "short"
                return {"direction": direction, "time": bar.end,
                        "stop_extreme": float(bar.low if long else bar.high), "target": None}, "signal"
        return None, "no_liquidity_sweep_failure"
    if candidate == "explore-opening-range-continuation-v1":
        high, low = float(opening.high.max()), float(opening.low.min())
        window = bars[(bars.end.dt.time >= pd.Timestamp("10:05").time()) &
                      (bars.end.dt.time <= pd.Timestamp("11:30").time())]
        saw_breakout = False
        for stamp, bar in window.iterrows():
            long, short = float(bar.close) >= high + TICK, float(bar.close) <= low - TICK
            if long == short:
                continue
            saw_breakout = True
            baseline = _volume_baseline(history, contract, stamp.strftime("%H:%M"))
            if baseline is None:
                continue
            if float(bar.volume) >= baseline:
                direction = "long" if long else "short"
                return {"direction": direction, "time": bar.end,
                        "stop_extreme": float(bar.low if long else bar.high), "target": None}, "signal"
        return None, "same_contract_volume_warmup" if saw_breakout else "no_opening_range_breakout"
    width = float(opening.high.max() - opening.low.min())
    if width <= 0:
        return None, "nonpositive_opening_range"
    window = bars[(bars.end.dt.time >= pd.Timestamp("10:05").time()) &
                  (bars.end.dt.time <= pd.Timestamp("12:00").time())]
    for _, bar in window.iterrows():
        long = float(bar.low) <= float(bar.vwap) - .50 * width and float(bar.close) > float(bar.open)
        short = float(bar.high) >= float(bar.vwap) + .50 * width and float(bar.close) < float(bar.open)
        if long != short:
            direction = "long" if long else "short"
            target = math.floor(float(bar.vwap) / TICK) * TICK if long else math.ceil(float(bar.vwap) / TICK) * TICK
            return {"direction": direction, "time": bar.end,
                    "stop_extreme": float(bar.low if long else bar.high), "target": target}, "signal"
    return None, "no_vwap_deviation_reversal"


def _execute(spec: dict[str, Any], product: str, minutes: pd.DataFrame, signal: dict[str, Any], regime: str,
             *, slippage: int = 1, commission: float = 5.0) -> tuple[ExploratoryTrade | None, str]:
    direction, when = signal["direction"], signal["time"]
    sign = 1 if direction == "long" else -1
    after = minutes[minutes.timestamp_et >= when]
    if after.empty:
        return None, "entry_data_unavailable"
    entry_row = after.iloc[0]
    entry = float(entry_row.open) + sign * TICK * slippage
    extreme = float(signal["stop_extreme"])
    stop = math.floor((extreme - TICK + 1e-9) / TICK) * TICK if sign == 1 else math.ceil((extreme + TICK - 1e-9) / TICK) * TICK
    risk_points = sign * (entry - stop)
    stop_fill = stop - sign * TICK * slippage
    risk_usd = abs(entry - stop_fill) * POINT_VALUE[product] + commission
    if risk_points <= 0:
        return None, "nonpositive_risk"
    if risk_usd > 500:
        return None, "risk_cap"
    if signal["target"] is None:
        raw = entry + sign * 2.0 * risk_points
        target = math.floor((raw + 1e-9) / TICK) * TICK if sign == 1 else math.ceil((raw - 1e-9) / TICK) * TICK
    else:
        target = float(signal["target"])
        if sign * (target - entry) <= 0:
            return None, "target_not_beyond_entry"
    exit_price = exit_time = exit_reason = None
    for row in after.itertuples():
        if row.timestamp_et.time() >= pd.Timestamp("15:55").time():
            exit_price, exit_time, exit_reason = float(row.open) - sign * TICK * slippage, row.timestamp_utc, "session_exit"
            break
        if sign == 1:
            if float(row.open) <= stop:
                exit_price, exit_reason = float(row.open) - TICK * slippage, "gap_stop"
            elif float(row.low) <= stop:
                exit_price, exit_reason = stop - TICK * slippage, "stop"
            elif float(row.high) >= target:
                exit_price, exit_reason = target - TICK * slippage, "target"
        else:
            if float(row.open) >= stop:
                exit_price, exit_reason = float(row.open) + TICK * slippage, "gap_stop"
            elif float(row.high) >= stop:
                exit_price, exit_reason = stop + TICK * slippage, "stop"
            elif float(row.low) <= target:
                exit_price, exit_reason = target + TICK * slippage, "target"
        if exit_price is not None:
            exit_time = row.timestamp_utc
            break
    if exit_price is None:
        return None, "exit_data_unavailable"
    net = sign * (float(exit_price) - entry) * POINT_VALUE[product] - commission
    return ExploratoryTrade(spec["candidate_id"], spec["spec_sha256"], product,
                            str(entry_row.selected_contract), str(entry_row.session_end_date), regime,
                            direction, when.tz_convert("UTC").isoformat(), entry_row.timestamp_utc.isoformat(),
                            entry, stop, target, exit_time.isoformat(), float(exit_price), str(exit_reason),
                            risk_usd, net, net / risk_usd), "trade_closed"


def _metrics(trades: list[ExploratoryTrade]) -> dict[str, Any]:
    if not trades:
        return {"trades": 0, "win_rate": None, "expectancy_r": None, "profit_factor": None,
                "max_drawdown_usd": None, "net_pnl_usd": 0.0}
    pnl = np.array([row.net_pnl_usd for row in trades])
    rr = np.array([row.net_r for row in trades])
    equity = np.r_[0.0, pnl.cumsum()]
    dd = equity - np.maximum.accumulate(equity)
    loss = abs(float(pnl[pnl < 0].sum()))
    return {"trades": len(trades), "win_rate": round(float((pnl > 0).mean()), 4),
            "expectancy_r": round(float(rr.mean()), 4),
            "profit_factor": round(float(pnl[pnl > 0].sum()) / loss, 4) if loss else None,
            "max_drawdown_usd": round(abs(float(dd.min())), 2), "net_pnl_usd": round(float(pnl.sum()), 2)}


def _run(spec: dict[str, Any], product: str, *, slippage: int = 1, commission: float = 5.0) -> tuple[list[ExploratoryTrade], dict[str, int], list[dict[str, Any]]]:
    frame, sessions, rolls = _load_development(product)
    history: list[dict[str, Any]] = []
    trades: list[ExploratoryTrade] = []
    decisions = []
    equity = peak = 0.0
    breached = False
    funnel = {key: 0 for key in ("development_sessions", "roll_exclusions", "signals", "risk_rejections",
                                  "account_blocked", "trades_closed")}
    for day in sessions:
        minutes = frame[frame.session_end_date.astype(str) == day].sort_values("timestamp_utc")
        if minutes.empty:
            continue
        bars = _bars5(minutes)
        summary = _summary(minutes, bars)
        if day in rolls:
            funnel["roll_exclusions"] += 1
            decisions.append({"candidate_id": spec["candidate_id"], "product": product, "session": day,
                              "status": "excluded", "reason": "roll_session"})
            continue
        funnel["development_sessions"] += 1
        signal, reason = _signal(spec["candidate_id"], bars, history, summary["contract"])
        if signal is None:
            decisions.append({"candidate_id": spec["candidate_id"], "product": product, "session": day,
                              "status": "no_signal", "reason": reason})
            history.append(summary)
            continue
        funnel["signals"] += 1
        if breached:
            funnel["account_blocked"] += 1
            decisions.append({"candidate_id": spec["candidate_id"], "product": product, "session": day,
                              "status": "rejected", "reason": "trailing_drawdown_account_closed"})
            history.append(summary)
            continue
        trade, status = _execute(spec, product, minutes, signal, _regime(history), slippage=slippage, commission=commission)
        if trade is None:
            funnel["risk_rejections"] += 1
        else:
            trades.append(trade)
            funnel["trades_closed"] += 1
            equity += trade.net_pnl_usd
            peak = max(peak, equity)
            breached = peak - equity > 2000.0
        decisions.append({"candidate_id": spec["candidate_id"], "product": product, "session": day,
                          "status": status, "reason": None if trade else status,
                          "signal_time": signal["time"].tz_convert("UTC").isoformat()})
        history.append(summary)
    return trades, funnel, decisions


def run_development_research() -> dict[str, Any]:
    specs = build_exploratory_specs()
    all_trades: list[ExploratoryTrade] = []
    all_decisions = []
    results = {}
    for spec in specs:
        products = {}
        for product in ("ES", "NQ"):
            trades, funnel, decisions = _run(spec, product)
            stressed, _, _ = _run(spec, product, slippage=2, commission=7.50)
            all_trades.extend(trades)
            all_decisions.extend(decisions)
            products[product] = {
                "funnel": funnel, "baseline": _metrics(trades), "stress": _metrics(stressed),
                "by_regime": {regime: _metrics([row for row in trades if row.regime == regime])
                              for regime in sorted({row.regime for row in trades})},
            }
        results[spec["candidate_id"]] = {"spec_sha256": spec["spec_sha256"], "products": products}
    OUT.mkdir(parents=True, exist_ok=True)
    ledger = OUT / "development_trades.csv"
    decisions = OUT / "development_session_decisions.csv"
    pd.DataFrame([asdict(row) for row in all_trades]).to_csv(ledger, index=False)
    pd.DataFrame(all_decisions).to_csv(decisions, index=False)
    payload = {"schema_version": "exploratory_futures_development_v1",
               "partition": "development_only", "validation_status": "SEALED_NOT_EVALUATED",
               "holdout_status": "SEALED_NOT_EVALUATED", "parameters_optimized": False,
               "results": results, "ledger": str(ledger.relative_to(ROOT)),
               "decisions": str(decisions.relative_to(ROOT)), "broker_execution_enabled": False}
    output = OUT / "development_report.json"
    output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    payload["report_path"] = str(output.relative_to(ROOT))
    return payload


if __name__ == "__main__":
    print(json.dumps(run_development_research(), indent=2))
