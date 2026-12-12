"""Independent reference audit for TradingView-observable calculations."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import NORMALIZED_ROOT, ROOT
from src.research.tradingview_reproducible_indicators import session_vwap, sma_close, wilder_rsi

OUT = ROOT / "reports" / "futures" / "indicator_parity"


def _reference_sma(values: list[float], length: int) -> list[float]:
    return [np.nan if i + 1 < length else sum(values[i - length + 1:i + 1]) / length for i in range(len(values))]


def _reference_vwap(frame: pd.DataFrame) -> list[float]:
    weighted = total_volume = 0.0
    output = []
    for row in frame.itertuples():
        total_volume += float(row.volume)
        weighted += ((float(row.high) + float(row.low) + float(row.close)) / 3.0) * float(row.volume)
        output.append(weighted / total_volume if total_volume else np.nan)
    return output


def _reference_rsi(values: list[float], length: int) -> list[float]:
    output = [np.nan] * len(values)
    if len(values) <= length:
        return output
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gain = sum(max(value, 0.0) for value in changes[:length]) / length
    loss = sum(max(-value, 0.0) for value in changes[:length]) / length
    output[length] = 100.0 if loss == 0 else 100.0 - 100.0 / (1.0 + gain / loss)
    for position in range(length + 1, len(values)):
        change = values[position] - values[position - 1]
        gain = (gain * (length - 1) + max(change, 0.0)) / length
        loss = (loss * (length - 1) + max(-change, 0.0)) / length
        output[position] = 100.0 if loss == 0 else 100.0 - 100.0 / (1.0 + gain / loss)
    return output


def _sample(product: str) -> pd.DataFrame:
    raw = pd.read_csv(NORMALIZED_ROOT / f"{product}_continuous_unadjusted_1min.csv.gz")
    raw = raw[raw.session_end_date.astype(str).eq("2026-10-22")].copy()
    raw["timestamp_utc"] = pd.to_datetime(raw.timestamp_utc, utc=True)
    raw["timestamp_et"] = raw.timestamp_utc.dt.tz_convert("America/New_York")
    clock = raw.timestamp_et.dt.time
    raw = raw[(clock >= pd.Timestamp("09:30").time()) & (clock < pd.Timestamp("16:00").time())]
    contract = str(raw.selected_contract.iloc[0])
    bars = raw.set_index("timestamp_et").resample("5min", origin="start_day").agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), volume=("volume", "sum"),
    ).dropna()
    bars.attrs["contract"] = contract
    return bars


def _relative_volume_errors(product: str, ledger: pd.DataFrame) -> tuple[int, float]:
    raw = pd.read_csv(NORMALIZED_ROOT / f"{product}_continuous_unadjusted_1min.csv.gz")
    raw["timestamp_utc"] = pd.to_datetime(raw.timestamp_utc, utc=True)
    raw["timestamp_et"] = raw.timestamp_utc.dt.tz_convert("America/New_York")
    clock = raw.timestamp_et.dt.time
    raw = raw[(clock >= pd.Timestamp("09:30").time()) & (clock < pd.Timestamp("16:00").time())]
    chunks = []
    for (session, contract), minute in raw.groupby(["session_end_date", "selected_contract"], sort=False):
        bars = minute.set_index("timestamp_et").resample("5min", origin="start_day").volume.sum().to_frame()
        bars["timestamp_utc"] = (bars.index + pd.Timedelta(minutes=5)).tz_convert("UTC")
        bars["session"] = str(session)
        bars["contract"] = str(contract)
        bars["clock"] = bars.index.strftime("%H:%M")
        chunks.append(bars.reset_index(drop=True))
    volume = pd.concat(chunks, ignore_index=True).sort_values("timestamp_utc")
    errors = []
    selected = ledger[(ledger["product"] == product) & ledger.relative_volume.notna()]
    for trade in selected.itertuples(index=False):
        stamp = pd.Timestamp(trade.indicator_timestamp)
        current = volume[(volume.timestamp_utc == stamp) & (volume.contract == trade.contract)]
        if current.empty:
            continue
        row = current.iloc[-1]
        prior = volume[(volume.contract == trade.contract) & (volume.clock == row.clock) &
                       (volume.timestamp_utc < stamp)].volume.tail(20)
        if len(prior) == 20:
            errors.append(abs(float(trade.relative_volume) - float(row.volume / np.median(prior))))
    return len(errors), max(errors, default=0.0)


def run_parity_audit() -> dict[str, object]:
    products = {}
    for product in ("ES", "NQ"):
        frame = _sample(product)
        local_sma = sma_close(frame, 20).to_numpy()
        local_vwap = session_vwap(frame, pd.Series("2026-10-22", index=frame.index)).to_numpy()
        local_rsi = wilder_rsi(frame.close, 14).to_numpy()
        products[product] = {
            "contract": frame.attrs["contract"],
            "timeframe": "5 minutes, ET-aligned, close timestamp is bar start plus five minutes",
            "session": "RTH 09:30-16:00 America/New_York",
            "sample_session": "2026-10-22",
            "bars": len(frame),
            "sma20_max_abs_error": float(np.nanmax(np.abs(local_sma - np.array(_reference_sma(frame.close.tolist(), 20))))),
            "vwap_max_abs_error": float(np.nanmax(np.abs(local_vwap - np.array(_reference_vwap(frame))))),
            "rsi14_max_abs_error": float(np.nanmax(np.abs(local_rsi - np.array(_reference_rsi(frame.close.tolist(), 14))))),
        }
    ledger = pd.read_csv(ROOT / "reports/futures/tradingview_indicator_interactions/development_trades_with_indicators.csv")
    mask = ledger.indicator_timestamp.notna()
    timestamps_causal = bool((pd.to_datetime(ledger.loc[mask, "indicator_timestamp"], utc=True) <=
                              pd.to_datetime(ledger.loc[mask, "signal_time"], utc=True)).all())
    for product in ("ES", "NQ"):
        checks, error = _relative_volume_errors(product, ledger)
        products[product]["relative_volume_reference_checks"] = checks
        products[product]["relative_volume_max_abs_error"] = error
    payload = {
        "schema_version": "indicator_parity_audit_v1",
        "reference_type": "independent_local_reference",
        "tradingview_export_found": False,
        "tradingview_numeric_parity": "UNVERIFIED",
        "products": products,
        "ledger": {"rows": len(ledger), "development_only": set(ledger["split"]) == {"development"},
                   "indicator_timestamps_causal": timestamps_causal,
                   "rsi_divergence_status": "STALE_UNVERIFIED_AFTER_RMA_INITIALIZATION_DEFECT_FOUND"},
        "protected_indicators": {"X Trend": "observable_only", "Area of Interest Identifier": "observable_only"},
        "validation": "SEALED_NOT_EVALUATED", "holdout": "SEALED_NOT_EVALUATED",
        "broker_execution_enabled": False,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "parity_audit.json"
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


if __name__ == "__main__":
    print(json.dumps(run_parity_audit(), indent=2))
