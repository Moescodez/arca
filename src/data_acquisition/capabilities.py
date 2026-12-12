"""What each admitted dataset actually contains, and the uses that need fields it lacks.

Models and views must ask before assuming. `require(capabilities, use)` raises `Unsupported` when a use needs a
field the source does not have. For example: spread costs on quote-less bars, queue-position fills without depth, or
a volume filter on indicative spot bars. Nothing is filled in or approximated.
"""
from __future__ import annotations

NEEDS = {
    "bar_replay": {"ohlc"},
    "exchange_volume_filter": {"ohlc", "exchange_volume"},
    "futures_fill_simulation": {"ohlc", "exchange_trades"},
    "spread_cost": {"quotes"},
    "bid_ask_fill_simulation": {"quotes"},
    "queue_position_fill": {"quotes", "depth"},
}

FUTURES_TRADE_BARS = {"ohlc": True, "exchange_volume": True, "exchange_trades": True, "quotes": False, "depth": False,
                      "kind": "1-minute exchange trade bars of the front contract (Databento GLBX.MDP3 ohlcv-1m)"}
SPOT_INDICATIVE = {"ohlc": True, "exchange_volume": False, "exchange_trades": False, "quotes": False, "depth": False,
                   "kind": "1-minute indicative bars built from quoted bid/ask (basis undocumented); v and n count quotes"}


class Unsupported(ValueError):
    """The dataset lacks a field this use needs. Nothing was approximated."""


def missing(capabilities: dict, use: str) -> list[str]:
    return sorted(f for f in NEEDS[use] if not capabilities.get(f))


def require(capabilities: dict, use: str) -> None:
    gap = missing(capabilities, use)
    if gap:
        raise Unsupported(f"{use} needs {', '.join(gap)}, which this source does not contain ({capabilities.get('kind')})")


def supported_uses(capabilities: dict) -> dict[str, bool]:
    return {use: not missing(capabilities, use) for use in NEEDS}
