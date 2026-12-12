from src.backtest.tradingview_orb15_verify import verify_export


def test_native_exports_reconcile_with_tradingview_key_stats():
    es = verify_export("reports/futures/tradingview_orb15/native_exports/ES1_1m_confirmed_breakout_2R_baseline.csv")
    assert es["trades"] == 21
    assert es["winners"] == 6
    assert es["net_pnl_usd"] == -1880.0
    assert round(es["profit_factor"], 3) == 0.721

    rty = verify_export("reports/futures/tradingview_orb15/native_exports/RTY1_1m_confirmed_breakout_2R_baseline.csv")
    assert rty["trades"] == 44
    assert rty["winners"] == 19
    assert rty["net_pnl_usd"] == 1815.0
    assert round(rty["profit_factor"], 3) == 1.185

