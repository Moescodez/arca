"""Storage-light TradingView pipeline on an explicitly labelled TEST FIXTURE (not a real backtest)."""
import json

import pytest

from src.research import tv_research as tv

PKG = {"package_id": "fixture_pkg", "strategy_id": "FIXTURE", "version": "1", "hypothesis": "fixture", "rules": "fixture",
       "pine_path": "tradingview/pine/arca_bench_long_rth_v1.pine", "symbol": "CME_MINI:MNQ1!", "market": "MNQ", "timeframe": "1",
       "start": "2025-04-14", "end": "2026-01-02", "session": "ETH", "timezone": "America/New_York", "rollover": "none", "warmup": "none",
       "commission_per_contract_per_side": .61, "slippage_ticks": 1, "limit_verify_ticks": 1, "order_size": "1", "tick_value": .5,
       "deep_backtesting": True, "bar_magnifier": False, "partition": "fixture"}


def test_protected_windows_and_explicit_dates_are_enforced():
    for start, end in (("2024-06-01", "2025-01-01"), ("2023-01-01", "2023-02-01"), ("2026-08-01", "2026-09-01")):
        with pytest.raises(tv.ResearchRefused):
            tv.check_window("NQ", start, end)
    tv.check_window("GC", "2024-01-01", "2024-02-01")                 # gold has no index-futures reservation
    with pytest.raises(tv.ResearchRefused):
        tv.make_package({**PKG, "end": ""}, write=False)


def test_fingerprint_changes_with_any_execution_setting():
    a = tv.make_package(PKG, write=False)["fingerprint"]
    assert a != tv.make_package({**PKG, "slippage_ticks": 3}, write=False)["fingerprint"]
    assert a == tv.make_package(dict(PKG), write=False)["fingerprint"]


def test_fixture_import_reconstructs_the_trade_list(tmp_path):
    pkg = tv.make_package(PKG, write=False)
    path = tmp_path / "pkg.json"
    path.write_text(json.dumps(pkg))
    r = tv.import_run(path, ["tests/fixtures/tv_list_of_trades_FIXTURE.csv"], {"exported_by": "fixture"}, record=False, fixture=True)
    m = r["metrics"]
    assert r["label"].startswith("TEST FIXTURE") and m["trades"] == 3
    assert abs(m["net_usd"] - (-63.66)) < 1e-6 and abs(m["fees_usd"] - 3.66) < 1e-9 and abs(m["gross_usd"] - (-60.0)) < 1e-6
    assert m["worst_losing_streak"] == 1 and abs(m["max_closed_drawdown_usd"] - 281.22) < 1e-6
    assert m["checks"]["cumulative_matches_running_sum_per_export"] == {"tv_list_of_trades_FIXTURE.csv": True}
    assert abs(m["net_with_extra_ticks_each_side"][1] - (-63.66 - 3 * 2 * .5)) < 1e-9
    assert "intraday equity path" in m["not_verifiable_from_exports"][0]
