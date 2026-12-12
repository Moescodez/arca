"""TERMINAL-2 — demo and screenshot route checklist."""

from __future__ import annotations

from typing import List, Tuple

SCREENSHOT_ROUTES: List[Tuple[str, str]] = [
    ("/research", "Research Command Center — stats, cards, full table, ticker jump"),
    ("/research/supervisor", "Supervisor dashboard — daily plan and queue"),
    ("/research/ticker/AMD?tab=overview", "Ticker overview — chart panel, summary, grades"),
    ("/research/ticker/AMD?tab=technicals", "Technicals tab — multi-timeframe structure"),
    ("/research/ticker/AMD?tab=patterns", "Patterns tab — detected + manual annotations + chart"),
    ("/research/ticker/AMD?tab=overview", "Chart panel — candlesticks, volume, EMA, levels"),
    ("/research/ticker/AMD?tab=strategy_backtest", "Strategy backtest tab — match score and rules"),
    ("/research/ticker/AMD?tab=risk_plan", "Risk plan tab — target, invalidation, research zone"),
    ("/research/ticker/AMD?tab=news_catalysts", "News & catalysts — impact labels and thesis effect"),
    ("/research/ticker/AMD?tab=earnings_intel", "Earnings intelligence tab"),
    ("/research/ticker/AMD?tab=ai_thesis", "AI thesis tab — bull/bear and confirm/invalidate"),
]


def print_screenshot_checklist() -> None:
    print("📸 ThesisIQ Screenshot Checklist (TERMINAL-2)")
    print("=" * 56)
    for i, (route, desc) in enumerate(SCREENSHOT_ROUTES, 1):
        print(f"  {i:2}. {route}")
        print(f"      → {desc}")
    print("")
    print("Prep commands (safe mode):")
    print("  python main.py ticker-refresh --ticker AMD --safe")
    print("  python main.py pattern-add --ticker AMD --type falling_wedge ...")
    print("  python main.py news-impact-report --ticker AMD")
    print("  python main.py server   # then open routes above")
    print("")
    print("See docs/SCREENSHOT_GUIDE.md for full checklist.")
