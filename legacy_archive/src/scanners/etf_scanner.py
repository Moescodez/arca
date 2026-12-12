"""
ETF / Index Scanner — thin wrapper over UnifiedScanner (Phase 4).

Prefer: ``python main.py universe-scan etfs`` or ``python main.py etfs``
"""

from typing import Dict, List, Optional

from src.scanners import UnifiedScanner


class ETFScanner:
    """Backward-compatible ETF scanner delegating to UnifiedScanner."""

    def __init__(self, tickers: Optional[Dict[str, str]] = None):
        self._scanner = UnifiedScanner(universe="etfs")
        self._custom_tickers = tickers

    def analyze_etf(self, symbol: str, name: str):
        from src.scanners.universe import Instrument

        return self._scanner.analyze_instrument(
            Instrument(yahoo_symbol=symbol, display_symbol=symbol, name=name)
        )

    def run(self) -> List[Dict]:
        if self._custom_tickers:
            from src.scanners.universe import Instrument

            self._scanner.results = []
            for symbol, name in self._custom_tickers.items():
                result = self.analyze_etf(symbol, name)
                if result:
                    self._scanner.results.append(result)
            if self._scanner.results:
                self._scanner._export_excel()
                self._scanner._export_text()
            return self._scanner.results
        return self._scanner.run()


def main():
    ETFScanner().run()


if __name__ == "__main__":
    main()
