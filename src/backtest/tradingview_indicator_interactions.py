"""Development-only interaction audit for frozen ES/NQ futures strategies.

Indicators are explanatory labels evaluated at each frozen trade's signal time.
They never alter entries, exits, stops, targets, or account-risk behavior.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import NORMALIZED_ROOT, ROOT
from src.research.tradingview_reproducible_indicators import (
    confirmed_pivot_zones,
    confirmed_rsi_divergence,
    session_vwap,
    sma_close,
)

OUT = ROOT / "reports" / "futures" / "tradingview_indicator_interactions"


def _trade_source() -> pd.DataFrame:
    frozen = pd.read_csv(ROOT / "reports/futures/futures_candidate_trades_development_validation.csv")
    frozen = frozen[frozen["split"].eq("development")].copy()
    exploratory = pd.read_csv(ROOT / "reports/futures/exploratory_next_generation/development_trades.csv")
    exploratory["split"] = "development"
    columns = sorted(set(frozen.columns) & set(exploratory.columns) | {"split", "regime"})
    for frame in (frozen, exploratory):
        for column in columns:
            if column not in frame:
                frame[column] = None
    return pd.concat([frozen[columns], exploratory[columns]], ignore_index=True)


def _bars(product: str) -> pd.DataFrame:
    raw = pd.read_csv(NORMALIZED_ROOT / f"{product}_continuous_unadjusted_1min.csv.gz")
    raw["timestamp_utc"] = pd.to_datetime(raw.timestamp_utc, utc=True)
    raw["timestamp_et"] = raw.timestamp_utc.dt.tz_convert("America/New_York")
    clock = raw.timestamp_et.dt.time
    raw = raw[(clock >= pd.Timestamp("09:30").time()) & (clock < pd.Timestamp("16:00").time())].copy()
    raw = raw.sort_values("timestamp_utc")
    rows = []
    for day, minute in raw.groupby("session_end_date", sort=False):
        contract = str(minute.selected_contract.iloc[0])
        work = minute.set_index("timestamp_et")
        five = work.resample("5min", origin="start_day").agg(
            open=("open", "first"), high=("high", "max"), low=("low", "min"),
            close=("close", "last"), volume=("volume", "sum"),
        ).dropna()
        five["timestamp_utc"] = (five.index + pd.Timedelta(minutes=5)).tz_convert("UTC")
        five["session_end_date"] = str(day)
        five["contract"] = contract
        five["vwap"] = session_vwap(five, pd.Series(str(day), index=five.index))
        five["sma20"] = sma_close(five, 20)
        divergence = confirmed_rsi_divergence(five, 14, 2, 2)
        five[["rsi_bull", "rsi_bear"]] = divergence[["bullish", "bearish"]].to_numpy()
        zones = confirmed_pivot_zones(five, 2, 2)
        for stamp, row in five.iterrows():
            known = zones[zones.confirmed_time <= stamp]
            distance = np.nan if known.empty else float((known.price - row.close).abs().min())
            rows.append({**row.to_dict(), "timestamp_et": stamp, "zone_distance": distance})
    bars = pd.DataFrame(rows).sort_values("timestamp_utc")
    # TradingView's RTH chart indicators continue across session boundaries;
    # only VWAP resets. Recompute these studies across each contract here.
    bars["sma20"] = bars.groupby("contract", sort=False).close.transform(
        lambda value: value.rolling(20, min_periods=20).mean()
    )
    bars[["rsi_bull", "rsi_bear"]] = False
    bars["zone_distance"] = np.nan
    for _, positions in bars.groupby("contract", sort=False).groups.items():
        sorted_positions = bars.loc[positions].sort_values("timestamp_utc").index
        ordered = bars.loc[sorted_positions].copy().set_index("timestamp_et")
        divergence = confirmed_rsi_divergence(ordered, 14, 2, 2)
        bars.loc[sorted_positions, ["rsi_bull", "rsi_bear"]] = divergence[["bullish", "bearish"]].to_numpy()
        zones = confirmed_pivot_zones(ordered, 2, 2)
        for original_index, row in bars.loc[positions].sort_values("timestamp_utc").iterrows():
            known = zones[zones.confirmed_time <= row.timestamp_et]
            if not known.empty:
                bars.loc[original_index, "zone_distance"] = float((known.price - row.close).abs().min())
    bars["clock"] = bars.timestamp_et.dt.strftime("%H:%M")
    bars["range"] = bars.high - bars.low
    # Same-contract, same-clock volume baseline. shift(1) excludes the current observation.
    bars["volume_baseline"] = bars.groupby(["contract", "clock"], sort=False).volume.transform(
        lambda value: value.shift(1).rolling(20, min_periods=20).median()
    )
    bars["relative_volume"] = bars.volume / bars.volume_baseline
    session_range = bars.groupby("session_end_date").agg(high=("high", "max"), low=("low", "min"))
    session_range["daily_range"] = session_range.high - session_range.low
    session_range["prior_range"] = session_range.daily_range.shift(1)
    session_range["prior20_median"] = session_range.daily_range.shift(2).rolling(20, min_periods=20).median()
    bars = bars.merge(session_range[["prior_range", "prior20_median"]], left_on="session_end_date", right_index=True)
    return bars


def _label(trades: pd.DataFrame, product: str) -> list[dict[str, Any]]:
    bars = _bars(product)
    output = []
    for trade in trades[trades["product"].eq(product)].itertuples(index=False):
        signal = pd.Timestamp(trade.signal_time)
        eligible = bars[(bars.timestamp_utc <= signal) & bars["contract"].eq(trade.contract)]
        if eligible.empty:
            output.append({**trade._asdict(), "indicator_status": "unavailable_before_signal"})
            continue
        bar = eligible.iloc[-1]
        tolerance = max(.25, float(bar.range) * .25)
        output.append({**trade._asdict(), "indicator_status": "available",
                       "indicator_timestamp": bar.timestamp_utc.isoformat(),
                       "above_vwap": bool(bar.close > bar.vwap),
                       "above_sma20": None if pd.isna(bar.sma20) else bool(bar.close > bar.sma20),
                       "relative_volume_elevated": None if pd.isna(bar.relative_volume) else bool(bar.relative_volume >= 1.5),
                       "relative_volume": None if pd.isna(bar.relative_volume) else float(bar.relative_volume),
                       "confirmed_rsi_divergence": bool(bar.rsi_bull or bar.rsi_bear),
                       "near_confirmed_zone": None if pd.isna(bar.zone_distance) else bool(bar.zone_distance <= tolerance),
                       "volatility_high": None if pd.isna(bar.prior20_median) else bool(bar.prior_range > bar.prior20_median),
                       "market_mode": ("trending" if pd.notna(bar.sma20) and abs(bar.close - bar.sma20) > bar.range else "ranging"),
                       "session_bucket": "opening" if bar.timestamp_et.time() < pd.Timestamp("10:30").time() else "midday",
                       "weekday": bar.timestamp_et.day_name(), "contract_period": trade.contract})
    return output


def _metrics(frame: pd.DataFrame) -> dict[str, Any]:
    if frame.empty:
        return {"trades": 0, "win_rate": None, "expectancy_r": None, "profit_factor": None,
                "max_drawdown_usd": None, "net_pnl_usd": 0.0}
    pnl = frame.net_pnl_usd.astype(float).to_numpy()
    equity = np.r_[0.0, pnl.cumsum()]
    losses = abs(pnl[pnl < 0].sum())
    return {"trades": len(frame), "win_rate": round(float((pnl > 0).mean()), 4),
            "expectancy_r": round(float(frame.net_r.astype(float).mean()), 4),
            "profit_factor": round(float(pnl[pnl > 0].sum() / losses), 4) if losses else None,
            "max_drawdown_usd": round(abs(float((equity - np.maximum.accumulate(equity)).min())), 2),
            "net_pnl_usd": round(float(pnl.sum()), 2)}


def run_indicator_interactions() -> dict[str, Any]:
    trades = _trade_source()
    labelled = pd.DataFrame(_label(trades, "ES") + _label(trades, "NQ"))
    dimensions = ["above_vwap", "above_sma20", "relative_volume_elevated", "confirmed_rsi_divergence",
                  "near_confirmed_zone", "volatility_high", "market_mode", "session_bucket", "weekday",
                  "contract_period"]
    matrix: dict[str, Any] = {}
    for (strategy, product), group in labelled.groupby(["candidate_id", "product"], sort=True):
        key = f"{strategy}|{product}"
        matrix[key] = {"baseline": _metrics(group), "subgroups": {}}
        for dimension in dimensions:
            available = group[group[dimension].notna()] if dimension in group else group.iloc[0:0]
            matrix[key]["subgroups"][dimension] = {
                str(value): _metrics(rows) for value, rows in available.groupby(dimension, sort=True)
            }
    OUT.mkdir(parents=True, exist_ok=True)
    ledger = OUT / "development_trades_with_indicators.csv"
    labelled.to_csv(ledger, index=False)
    payload = {
        "schema_version": "tradingview_indicator_interactions_v1",
        "partition": "development_only", "validation": "SEALED_NOT_EVALUATED",
        "holdout": "SEALED_NOT_EVALUATED", "strategy_rules_changed": False,
        "broker_execution_enabled": False, "relative_volume_threshold": 1.5,
        "multiple_comparison_warning": "Exploratory descriptive slices; no subgroup is selection-qualified.",
        "matrix": matrix, "ledger": str(ledger.relative_to(ROOT)),
    }
    report = OUT / "interaction_report.json"
    report.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    payload["report_path"] = str(report.relative_to(ROOT))
    return payload


if __name__ == "__main__":
    print(json.dumps(run_indicator_interactions(), indent=2))
