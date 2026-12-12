import pandas as pd

from src.backtest.tradingview_indicator_interactions import _metrics


def test_metrics_preserve_chronological_drawdown_and_costed_pnl():
    frame = pd.DataFrame({"net_pnl_usd": [100.0, -150.0, 50.0], "net_r": [.5, -1.0, .25]})
    result = _metrics(frame)
    assert result["trades"] == 3
    assert result["net_pnl_usd"] == 0.0
    assert result["max_drawdown_usd"] == 150.0
    assert result["profit_factor"] == 1.0
