"""
Tradovate Futures Scanner — thin wrapper over UnifiedScanner (Phase 4).

Prefer: ``python main.py universe-scan tradovate`` or ``python main.py tradovate``
"""

from typing import Dict, List, Optional, Tuple

from configs.settings import TRADOVATE_FUTURES
from src.scanners import UnifiedScanner


class TradovateScanner:
    """Backward-compatible Tradovate scanner delegating to UnifiedScanner."""

    def __init__(self, tickers: Optional[Dict[str, Tuple[str, str]]] = None):
        self._scanner = UnifiedScanner(universe="tradovate")
        self._custom_tickers = tickers

    def analyze_contract(self, yahoo_symbol: str, tv_symbol: str, name: str):
        from src.scanners.universe import Instrument

        return self._scanner.analyze_instrument(
            Instrument(
                yahoo_symbol=yahoo_symbol,
                display_symbol=tv_symbol,
                name=name,
            )
        )

    def run(self) -> List[Dict]:
        if self._custom_tickers:
            return self._run_custom(self._custom_tickers)
        return self._scanner.run()

    def _run_custom(self, tickers: Dict[str, Tuple[str, str]]) -> List[Dict]:
        from src.scanners.universe import Instrument

        self._scanner.results = []
        for yahoo, (tv_symbol, name) in tickers.items():
            result = self._scanner.analyze_instrument(
                Instrument(yahoo_symbol=yahoo, display_symbol=tv_symbol, name=name)
            )
            if result:
                self._scanner.results.append(result)
        if self._scanner.results:
            self._scanner._export_excel()
            self._scanner._export_text()
        return self._scanner.results


def main():
    TradovateScanner().run()


if __name__ == "__main__":
    main()
