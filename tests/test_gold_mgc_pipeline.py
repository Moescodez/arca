"""Synthetic tests for the MGC data path. No provider calls, no real bars."""

from datetime import date

import pandas as pd
import pytest

from src.backtest.gold import contracts, quality, sessions, specs


def test_first_notice_is_last_business_day_of_prior_month():
    assert contracts.first_notice_day(2025, 2) == date(2025, 1, 31)   # Friday
    assert contracts.first_notice_day(2025, 6) == date(2025, 5, 30)   # 31st is Saturday
    assert contracts.first_notice_day(2026, 1, holidays=[date(2025, 12, 31)]) == date(2025, 12, 30)


def test_parse_outright_and_drop_spreads_and_thin_months():
    meta = [{"ticker": "MGCZ4", "last_trade_date": "2024-12-27"}, {"ticker": "MGCZ4-MGCG5", "last_trade_date": "2024-12-27"},
            {"ticker": "MGCG5", "last_trade_date": "2025-02-26"}, {"ticker": "MGCH5", "last_trade_date": "2025-03-27"},
            {"ticker": "MGCJ5", "last_trade_date": "2025-04-28"}]
    got = [c.ticker for c in contracts.liquid_contracts(meta, date(2024, 11, 7), date(2025, 1, 31))]
    assert got == ["MGCZ4", "MGCG5", "MGCJ5"]
    meta.append({"ticker": "MGCV5", "last_trade_date": "2025-10-29"})
    assert "MGCV5" not in [c.ticker for c in contracts.liquid_contracts(meta, date(2025, 8, 1), date(2025, 9, 30))]
    assert contracts.parse_outright("MGCZ4", 2024) == (2024, 12)
    assert contracts.parse_outright("MGCG5", 2024) == (2025, 2)


def test_roll_by_prior_session_volume_then_forced_before_fnd():
    z4 = contracts.Contract("MGCZ4", 2024, 12, date(2024, 11, 29))
    g5 = contracts.Contract("MGCG5", 2025, 2, date(2025, 1, 31))
    days = ["2024-11-20", "2024-11-21", "2024-11-22", "2024-11-25", "2024-11-26", "2024-11-27"]
    vol = {(d, "MGCZ4"): 100.0 for d in days} | {(d, "MGCG5"): 10.0 for d in days}
    rows = contracts.select_front(days, vol, [z4, g5])
    # No volume crossover: forced off Z4 three business days before FND 2024-11-29 -> last Z4 day 2024-11-26
    assert [r["contract"] for r in rows] == ["MGCZ4"] * 5 + ["MGCG5"]
    assert rows[-1]["roll_event"] and rows[-1]["reason"] == "forced_before_fnd"
    vol[("2024-11-21", "MGCG5")] = 500.0
    rows = contracts.select_front(days, vol, [z4, g5])
    assert [r["contract"] for r in rows][:3] == ["MGCZ4", "MGCZ4", "MGCG5"]
    assert rows[2]["reason"] == "prior_session_volume"


def test_holdout_guard_refuses_sealed_and_unpermitted():
    specs.assert_permitted("2024-11-07", "2025-12-31", ("warmup", "development"))
    with pytest.raises(specs.SealedPartitionError, match="sealed"):
        specs.assert_permitted("2026-06-15", "2026-07-02", ("validation",))
    with pytest.raises(specs.SealedPartitionError, match="unpermitted"):
        specs.assert_permitted("2025-12-01", "2026-01-05", ("development",))
    assert specs.partition_of("2026-07-01") == "sealed_holdout"
    assert specs.partition_of("2026-01-01") is None  # holiday gap between partitions


def test_session_table_marks_window_eligibility():
    ev = [{"session_end_date": "2025-03-05", "event": "open", "timestamp": "2025-03-04T23:00:00+00:00"},
          {"session_end_date": "2025-03-05", "event": "close", "timestamp": "2025-03-05T22:00:00+00:00"},
          {"session_end_date": "2025-03-05", "event": "close", "timestamp": "2025-03-05T22:00:00+00:00"},
          {"session_end_date": "2025-11-28", "event": "open", "timestamp": "2025-11-27T23:00:00+00:00"},
          {"session_end_date": "2025-11-28", "event": "close", "timestamp": "2025-11-28T18:45:00+00:00"}]
    t = sessions.session_table(ev).set_index("session")
    assert bool(t.loc["2025-03-05", "window_eligible"]) and t.loc["2025-03-05", "hours"] == 23.0
    assert not bool(t.loc["2025-11-28", "window_eligible"]) and bool(t.loc["2025-11-28", "early_close"])


def test_halt_marked_only_by_pre_open_makes_window_ineligible():
    ev = [{"session_end_date": "2026-02-25", "event": "open", "timestamp": "2026-02-24T23:00:00+00:00"},
          {"session_end_date": "2026-02-25", "event": "pre_open", "timestamp": "2026-02-25T19:31:00+00:00"},
          {"session_end_date": "2026-02-25", "event": "open", "timestamp": "2026-02-25T19:45:00+00:00"},
          {"session_end_date": "2026-02-25", "event": "close", "timestamp": "2026-02-25T22:00:00+00:00"},
          {"session_end_date": "2025-05-27", "event": "open", "timestamp": "2025-05-25T22:00:00+00:00"},
          {"session_end_date": "2025-05-27", "event": "pre_open", "timestamp": "2025-05-26T18:30:00+00:00"},
          {"session_end_date": "2025-05-27", "event": "open", "timestamp": "2025-05-26T22:00:00+00:00"},
          {"session_end_date": "2025-05-27", "event": "close", "timestamp": "2025-05-27T21:00:00+00:00"}]
    t = sessions.session_table(ev).set_index("session")
    assert not bool(t.loc["2026-02-25", "window_eligible"])   # halted 14:31 ET inside the window
    assert bool(t.loc["2025-05-27", "window_eligible"])       # holiday halt was the day before


def _bars(ticker="MGCJ5", n=3, price=2900.0):
    start = pd.Timestamp("2025-03-05 14:30", tz="UTC")  # 09:30 ET
    ts = [int((start + pd.Timedelta(minutes=i)).value) for i in range(n)]
    return pd.DataFrame({"window_start": ts, "open": price, "high": price + 0.3, "low": price - 0.2, "close": price + 0.1,
                         "volume": [5, 0, 7][:n], "session_end_date": "2025-03-05", "ticker": ticker})


def test_validate_bars_catches_geometry_ticks_and_contract():
    assert quality.validate_bars(_bars(), "MGCJ5")["admitted"]
    bad = _bars(); bad.loc[1, "close"] = 2900.05
    assert "off_tick_price" in quality.validate_bars(bad, "MGCJ5")["errors"]
    bad = _bars(); bad.loc[0, "high"] = 2899.0
    assert "invalid_ohlc_geometry" in quality.validate_bars(bad, "MGCJ5")["errors"]
    assert "exact_outright_ticker_required" in quality.validate_bars(_bars("MGCJ5-MGCM5"), "MGCJ5-MGCM5")["errors"]


def test_session_coverage_counts_window_minutes():
    cov = quality.session_coverage(_bars()).set_index("session")
    assert cov.loc["2025-03-05", "window_minutes"] == 3 and cov.loc["2025-03-05", "zero_volume_minutes"] == 1
    assert not bool(cov.loc["2025-03-05", "window_complete"])


def test_plan_hash_is_stable_and_xauusd_kept_separate():
    assert specs.plan_sha256() == specs.plan_sha256()
    assert specs.XAUUSD_LANE["status"] == "NOT_BUILT"
    assert "MGC results are never reported as XAUUSD results" in specs.partition_plan()["rules"]


def test_resting_v2_engine_runs_on_synthetic_mgc_bars(tmp_path):
    """Format and tick-size smoke test on random-walk bars. No real data."""
    import importlib.util
    import numpy as np
    from src.backtest import replay_engine as engine, replay_resting_limit as resting, research_execution as execution
    spec = importlib.util.spec_from_file_location("phase1", "scripts/gold/run_mgc_phase1.py")
    phase1 = importlib.util.module_from_spec(spec); spec.loader.exec_module(phase1)
    rng = np.random.default_rng(7)
    days = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2025-01-06", periods=30)]
    rows, price = [], 2650.0
    for d in days:
        start = pd.Timestamp(f"{d} 09:30", tz="America/New_York")
        for i in range(390):
            o = price; c = round(o + rng.choice([-0.3, -0.1, 0.0, 0.1, 0.3]), 1)
            h, l = max(o, c) + 0.1, min(o, c) - 0.1
            price = c
            t = start + pd.Timedelta(minutes=i)
            rows.append({"open": o, "high": round(h, 1), "low": round(l, 1), "close": c, "volume": 50, "session_end_date": d,
                         "selected_contract": "MGCG5", "roll_event": False, "bar_start_utc": t.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "bar_start_et": t.isoformat(), "instrument": "MGC"})
    path = tmp_path / "s.csv.gz"
    pd.DataFrame(rows).to_csv(path, index=False, compression="gzip")
    frame = phase1.load_frame(path)
    data = engine.MinuteData(frame)
    execution.PRODUCTS["MGC"] = phase1.PRODUCT
    info = {"warmup_sessions": days[:20], "evaluation_sessions": days[20:], "roll_sessions": []}
    counts = []
    for config in phase1.presets():
        result = resting.RestingLimitV2Engine(data, config, info, product="MGC").run()
        counts.append(len(result.trades))
        for t in result.trades:
            assert abs(t["entry"] * 10 - round(t["entry"] * 10)) < 1e-6 and t["fees"] == phase1.PRODUCT["fee"] * t["quantity"]
            assert t["initial_risk_usd"] <= 250 + 1e-6
    assert sum(counts) > 0, "synthetic run produced no trades, so it checks nothing"
