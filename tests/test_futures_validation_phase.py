from datetime import date

import pandas as pd

from src.backtest.futures_data_audit import (
    audit_futures_data,
    quarterly_contract,
    validate_futures_bars,
)
from src.backtest.orb_fvg_spec import build_orb_fvg_spec


def _bars(ticker="ESZ6"):
    ts = pd.date_range("2026-10-23 13:30:00Z", periods=3, freq="min")
    return pd.DataFrame({
        "open": [5800.00, 5800.25, 5800.50],
        "high": [5800.50, 5800.75, 5801.00],
        "low": [5799.75, 5800.00, 5800.25],
        "close": [5800.25, 5800.50, 5800.75],
        "volume": [10, 12, 9],
        "window_start": ts.astype("int64"),
        "session_end_date": ["2026-10-23"] * 3,
        "ticker": [ticker] * 3,
    })


def test_quarterly_probe_symbol_is_exact_contract():
    assert quarterly_contract("ES", date(2026, 10, 25)) == "ESZ6"
    assert quarterly_contract("NQ", date(2026, 1, 2)) == "NQH6"


def test_contract_bar_admission_rejects_continuous_or_wrong_contract():
    assert validate_futures_bars(_bars(), "ESZ6")["admitted"] is True
    assert "exact_contract_ticker_required" in validate_futures_bars(_bars("ES=F"), "ES=F")["errors"]
    mixed = _bars()
    mixed.loc[2, "ticker"] = "ESH7"
    assert "mixed_or_wrong_contract" in validate_futures_bars(mixed, "ESZ6")["errors"]


def test_contract_bar_admission_rejects_off_tick_and_duplicates():
    off_tick = _bars()
    off_tick.loc[1, "close"] = 5800.30
    assert "off_tick_price" in validate_futures_bars(off_tick, "ESZ6")["errors"]
    duplicate = _bars()
    duplicate.loc[1, "window_start"] = duplicate.loc[0, "window_start"]
    assert "unordered_or_duplicate_timestamps" in validate_futures_bars(duplicate, "ESZ6")["errors"]


def test_rty_and_m2k_use_their_native_tenth_point_tick():
    for ticker in ("RTYZ5", "M2KZ5"):
        native = _bars(ticker)
        native[["open", "high", "low", "close"]] = [
            [2000.1, 2000.2, 2000.0, 2000.1],
            [2000.1, 2000.3, 2000.1, 2000.2],
            [2000.2, 2000.4, 2000.2, 2000.3],
        ]
        assert validate_futures_bars(native, ticker)["admitted"] is True
        native.loc[0, "close"] = 2000.15
        assert "off_tick_price" in validate_futures_bars(native, ticker)["errors"]


def test_audit_does_not_treat_configured_key_as_historical_data(monkeypatch, tmp_path):
    import src.backtest.futures_data_audit as audit_module

    monkeypatch.setenv("MASSIVE_API_KEY", "configured-key")
    monkeypatch.setattr(audit_module, "ROOT", tmp_path)
    result = audit_futures_data(probe_provider=False)
    assert result["provider_configuration"]["massive_or_polygon"] is True
    assert result["historical_backtest_ready"] is False
    assert result["decision"] == "DATA_NOT_ADMITTED"


def test_orb_spec_is_frozen_deterministic_and_execution_disabled():
    first = build_orb_fvg_spec()
    second = build_orb_fvg_spec()
    assert first == second
    assert len(first["spec_sha256"]) == 64
    assert first["broker_execution_enabled"] is False
    assert first["opening_range"]["bars"].endswith("09:44 ET")
    assert first["entry"]["expiry"] == "cancel at 11:00 ET"
    assert first["validation"]["minimum_holdout_trades"] == 30
