"""
Instrument universes for the unified actionable scanner.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterator, List

from configs.settings import ETF_WATCHLIST, NINJATRADER_FUTURES, TRADOVATE_FUTURES

UNIVERSE_CHOICES = ("etfs", "tradovate", "ninjatrader", "futures")


@dataclass(frozen=True)
class Instrument:
    """One scannable symbol."""

    yahoo_symbol: str
    display_symbol: str
    name: str


@dataclass(frozen=True)
class UniverseConfig:
    """Display and export settings for a scan universe."""

    key: str
    title: str
    filter_line: str
    symbol_column: str
    excel_prefix: str
    text_title: str
    sheet_title: str


UNIVERSE_CONFIG: Dict[str, UniverseConfig] = {
    "etfs": UniverseConfig(
        key="etfs",
        title="ETF / INDEX SCANNER — ACTIONABLE SETUPS ONLY",
        filter_line="Filtering: A+/A/B grade OR clear HTF LONG/SHORT signal",
        symbol_column="Symbol",
        excel_prefix="ETF_Trades",
        text_title="ETF / INDEX ACTIONABLE TRADE PLANS",
        sheet_title="ETF Trades",
    ),
    "tradovate": UniverseConfig(
        key="tradovate",
        title="TRADOVATE FUTURES — ACTIONABLE SETUPS ONLY",
        filter_line="Filtering: A+/A/B grade OR clear HTF LONG/SHORT signal",
        symbol_column="Tradovate",
        excel_prefix="Tradovate_Trades",
        text_title="TRADOVATE ACTIONABLE TRADE PLANS",
        sheet_title="Tradovate Trades",
    ),
    "ninjatrader": UniverseConfig(
        key="ninjatrader",
        title="NINJATRADER FUTURES — ACTIONABLE SETUPS ONLY",
        filter_line="Filtering: A+/A/B grade OR clear HTF LONG/SHORT signal",
        symbol_column="NinjaTrader",
        excel_prefix="NinjaTrader_Trades",
        text_title="NINJATRADER ACTIONABLE TRADE PLANS",
        sheet_title="NinjaTrader Trades",
    ),
    "futures": UniverseConfig(
        key="futures",
        title="FUTURES — ACTIONABLE SETUPS ONLY (Tradovate universe)",
        filter_line="Filtering: A+/A/B grade OR clear HTF LONG/SHORT signal",
        symbol_column="Tradovate",
        excel_prefix="Futures_Trades",
        text_title="FUTURES ACTIONABLE TRADE PLANS",
        sheet_title="Futures Trades",
    ),
}


def resolve_universe(name: str) -> str:
    key = name.lower().strip()
    if key == "futures":
        return "tradovate"
    if key not in ("etfs", "tradovate", "ninjatrader"):
        raise ValueError(f"Unknown universe: {name}. Choose: {', '.join(UNIVERSE_CHOICES)}")
    return key


def get_universe_config(name: str) -> UniverseConfig:
    key = resolve_universe(name)
    if name.lower().strip() == "futures":
        return UNIVERSE_CONFIG["futures"]
    return UNIVERSE_CONFIG[key]


def iter_instruments(universe: str) -> Iterator[Instrument]:
    key = resolve_universe(universe)

    if key == "etfs":
        for yahoo, name in ETF_WATCHLIST.items():
            yield Instrument(yahoo_symbol=yahoo, display_symbol=yahoo, name=name)
        return

    futures_map = NINJATRADER_FUTURES if key == "ninjatrader" else TRADOVATE_FUTURES
    for yahoo, (broker_symbol, name) in futures_map.items():
        yield Instrument(
            yahoo_symbol=yahoo,
            display_symbol=broker_symbol,
            name=name,
        )


def instrument_count(universe: str) -> int:
    return sum(1 for _ in iter_instruments(universe))
