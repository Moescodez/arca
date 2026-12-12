from datetime import date

from src.backtest.futures_acquisition import contract_windows, third_friday


def test_third_friday_and_contract_windows_cover_roll_overlap():
    assert third_friday(2025, 3) == date(2025, 3, 21)
    rows = contract_windows("ES", date(2025, 3, 17), date(2025, 10, 1))
    tickers = [row.ticker for row in rows]
    assert tickers[:3] == ["ESH5", "ESM5", "ESU5"]
    assert "ESZ5" in tickers


def test_contract_windows_are_bounded_and_include_one_deferred_contract():
    end = date(2026, 10, 23)
    rows = contract_windows("NQ", date(2025, 3, 17), end)
    assert rows[-1].expiry > end
    assert sum(row.expiry > end for row in rows) == 2
    assert all(row.start <= row.end for row in rows)


def test_russell_mini_and_micro_contract_windows_are_supported():
    for product in ("RTY", "M2K"):
        rows = contract_windows(product, date(2025, 3, 17), date(2026, 1, 2))
        assert rows[0].ticker == f"{product}H5"
        assert rows[-1].expiry > date(2026, 1, 2)
