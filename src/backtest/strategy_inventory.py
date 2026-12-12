"""Machine-readable inventory of implemented research strategies.

This module is intentionally descriptive.  It does not create strategies or
infer that a dashboard-visible setup has passed historical validation.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List


_STRATEGIES: List[Dict[str, Any]] = [
    {
        "id": "legacy-a-plus-portfolio",
        "name": "Legacy A+ portfolio strategy",
        "source": ["src/backtest/engine.py", "src/processors/setup_scorer.py"],
        "implementation_status": "implemented_backtest",
        "entry": "Prior completed daily-bar A+ grade and directional trend; enter next session open.",
        "exit": "2 ATR stop, 3 ATR target, five-session timeout, or end of data; trailing stop activates after +10%.",
        "indicators": ["setup scorer", "ATR", "trend", "detected chart patterns"],
        "markets": "Configured SOXL equity/ETF universe; NVDA is explicitly excluded.",
        "timeframes": ["1d"],
        "required_data": ["adjusted daily OHLCV with at least 201 bars"],
        "position_sizing": "20% of marked equity, shared capital, maximum two concurrent positions.",
        "deterministic": True,
        "independently_testable": True,
        "qualification_status": "not_qualified",
        "blockers": [
            "No sealed cross-strategy holdout comparison receipt.",
            "Cost is an assumed 10 bps per side; short borrow and dividends are not modeled.",
        ],
    },
    {
        "id": "pattern-policy",
        "name": "Pattern and indicator policy library",
        "source": ["src/backtest/pattern_backtester.py", "src/processors/patterns.py"],
        "implementation_status": "implemented_backtest",
        "entry": "Detected configured pattern at a completed bar; default fill is next session open.",
        "exit": "Pattern or configured stop/target, conservative stop-first same-bar resolution, or 20-bar timeout.",
        "indicators": ["EMA20/EMA200", "RSI", "volume regime", "OBV", "pattern geometry"],
        "markets": "Stocks and ETFs supported by the Yahoo OHLCV adapter.",
        "timeframes": ["1d", "1h", "4h", "30m", "15m"],
        "required_data": ["OHLCV", "completed-bar timestamps", "minimum warmup window"],
        "position_sizing": "One non-overlapping unit-risk trade per instrument replay; no portfolio allocator.",
        "deterministic": True,
        "independently_testable": True,
        "qualification_status": "not_qualified",
        "blockers": [
            "Individual patterns must pass chronological validation and untouched holdout gates.",
            "Short-side borrow, locate, and dividend costs are incomplete.",
        ],
    },
    {
        "id": "manifest-support-resistance",
        "name": "Manifest support/resistance continuation",
        "source": ["src/backtest/manifest_sr_backtest.py"],
        "implementation_status": "implemented_backtest_prototype",
        "entry": "SMA50 above SMA200, close above SMA200, buyer proxy above 55%, volume ratio at least 1.05, and price within 1.5% of support; fill next open.",
        "exit": "Support-derived stop, nearest resistance target with minimum 2R, conservative stop-first fills, and 10% trailing activation.",
        "indicators": ["SMA50", "SMA200", "support/resistance", "volume delta proxy", "volume ratio"],
        "markets": "Single stocks and ETFs with daily OHLCV.",
        "timeframes": ["1d", "completed weekly levels derived from daily bars"],
        "required_data": ["at least 201 daily OHLCV bars"],
        "position_sizing": "Sequential compounded unit allocation; not a multi-asset portfolio model.",
        "deterministic": True,
        "independently_testable": True,
        "qualification_status": "not_qualified",
        "blockers": [
            "Only a 250-bar evaluation window is implemented.",
            "No sealed walk-forward or independent-reimplementation receipt.",
        ],
    },
    {
        "id": "orb-fvg",
        "name": "Opening-range breakout plus fair-value-gap confluence",
        "source": ["src/strategies/orb_fvg_strategy.py"],
        "implementation_status": "signal_prototype_not_backtest_ready",
        "entry": "First 15-minute range bias plus FVG, higher-timeframe alignment, volume, kill-zone, and premium/discount score.",
        "exit": "Opening-range stop with 1.5x and 2.5x range targets in the signal object.",
        "indicators": ["opening range", "FVG", "higher-timeframe structure", "volume ratio", "premium/discount"],
        "markets": "Intended for liquid intraday instruments; currently wired mainly to the SOXL watchlist.",
        "timeframes": ["15m", "1h", "1d"],
        "required_data": ["session-aware intraday OHLCV", "daily OHLCV", "reliable exchange calendar"],
        "position_sizing": "Not implemented.",
        "deterministic": False,
        "independently_testable": False,
        "qualification_status": "not_qualified",
        "blockers": [
            "Uses wall-clock time inside signal generation.",
            "No session-aware historical execution engine, portfolio sizing, or costed trade log.",
            "Documented pullback entry differs from the returned breakout entry price.",
        ],
    },
]


def build_strategy_inventory() -> Dict[str, Any]:
    """Return a stable inventory and a fail-closed selection decision."""
    strategies = deepcopy(_STRATEGIES)
    qualifying = [row["id"] for row in strategies if row["qualification_status"] == "qualified"]
    return {
        "schema_version": "strategy_inventory_v1",
        "research_only": True,
        "strategy_count": len(strategies),
        "strategies": strategies,
        "qualifying_strategies": qualifying[:3],
        "selection_decision": "NO_STRATEGY_QUALIFIES" if not qualifying else "QUALIFIED_STRATEGIES_AVAILABLE",
        "excluded_concepts": [
            "strategy-match scores and analyst confidence labels are research ranking aids, not executable strategies",
            "research-board classifiers and ML candidates are not trade policies",
        ],
    }
