"""
Unified actionable scanner for ETFs and futures universes.

Consolidates logic previously duplicated across etf_scanner, tradovate_scanner,
and ninjatrader_scanner. Research / decision-support only.
"""

from __future__ import annotations

import os
import time
from datetime import datetime
from typing import Dict, List, Optional

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment

from src.data_fetchers.yahoo_fetcher import YahooDataFetcher
from src.processors.indicators import IndicatorEngine
from src.processors.patterns import PatternEngine
from src.processors.fvg_analyzer import FVGAnalyzer
from src.processors.htf_structure import HTFStructureAnalyzer
from src.scoring import get_legacy_scorer
from src.scanners.universe import (
    UNIVERSE_CHOICES,
    Instrument,
    UniverseConfig,
    get_universe_config,
    iter_instruments,
    resolve_universe,
)

# Re-export for CLI
__all__ = ["UnifiedScanner", "get_scanner", "UNIVERSE_CHOICES"]


class UnifiedScanner:
    """Scan a configured universe and export actionable setups only."""

    TIMEFRAMES = {
        "daily": {"period": "6mo", "interval": "1d"},
        "1h": {"period": "1mo", "interval": "1h"},
    }

    def __init__(self, universe: str = "etfs"):
        self.universe_key = resolve_universe(universe)
        self.config: UniverseConfig = get_universe_config(universe)
        self.fetcher = YahooDataFetcher()
        self.indicators = IndicatorEngine()
        self.patterns = PatternEngine()
        self.scorer = get_legacy_scorer()
        self.fvg = FVGAnalyzer()
        self.htf = HTFStructureAnalyzer()
        self.results: List[Dict] = []

    def analyze_instrument(self, instrument: Instrument) -> Optional[Dict]:
        """Run pipeline on one instrument; return None if not actionable."""
        yahoo = instrument.yahoo_symbol
        try:
            df_daily = self.fetcher.get_data(
                yahoo,
                self.TIMEFRAMES["daily"]["period"],
                self.TIMEFRAMES["daily"]["interval"],
            )
            df_1h = self.fetcher.get_data(
                yahoo,
                self.TIMEFRAMES["1h"]["period"],
                self.TIMEFRAMES["1h"]["interval"],
            )

            if df_daily.empty or len(df_daily) < 30:
                return None

            ind = self.indicators.calculate(df_daily, yahoo, "1D")
            detected_patterns = self.patterns.detect(df_daily, yahoo, "1D")
            pattern_names = [p.pattern for p in detected_patterns]

            fvg_daily = self.fvg.detect_fvg(df_daily, "1D")
            fvg_1h = self.fvg.detect_fvg(df_1h, "1H") if not df_1h.empty else []

            df_monthly = self.fetcher.get_data(yahoo, "2y", "1mo")
            df_weekly = self.fetcher.get_data(yahoo, "1y", "1wk")
            htf = self.htf.analyze(yahoo, df_monthly, df_weekly, df_daily)

            setup = self.scorer.score(yahoo, ind, detected_patterns, None, None, None)

            if setup.grade in ["A+", "A", "B"]:
                action = "LONG" if setup.direction == "long" else "SHORT"
            elif htf.recommendation in ["LONG", "SHORT"]:
                action = htf.recommendation
            else:
                action = "PASS"

            if action == "PASS" and setup.grade not in ["A+", "A", "B"]:
                return None

            price = ind.price
            active_fvgs = []
            for f in fvg_daily + fvg_1h:
                if not f.mitigated and f.bottom < price < f.top:
                    active_fvgs.append(
                        f"{f.timeframe} {f.fvg_type.value} FVG @ {f.bottom:.2f}-{f.top:.2f}"
                    )

            result = {
                "yahoo_symbol": yahoo,
                "symbol": instrument.display_symbol,
                "name": instrument.name,
                "price": price,
                "grade": setup.grade,
                "score": setup.score,
                "direction": setup.direction,
                "action": action,
                "trend": ind.trend,
                "rsi": ind.rsi,
                "vwap": ind.vwap,
                "atr": ind.atr,
                "support": ind.support,
                "resistance": ind.resistance,
                "patterns": pattern_names,
                "fvg_count": len(fvg_daily) + len(fvg_1h),
                "active_fvgs": active_fvgs,
                "htf_bias": htf.overall_bias,
                "premium_discount": htf.premium_discount,
                "dealing_range_high": htf.dealing_range_high,
                "dealing_range_low": htf.dealing_range_low,
                "nearest_support": htf.nearest_support,
                "nearest_resistance": htf.nearest_resistance,
                "entry": setup.entry_price,
                "stop": setup.stop_loss,
                "target": setup.target_1,
                "risk_reward": setup.risk_reward,
                "win_probability": setup.win_probability,
                "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "universe": self.config.key,
            }

            if self.universe_key in ("tradovate", "ninjatrader"):
                if self.universe_key == "tradovate":
                    result["tv_symbol"] = instrument.display_symbol
                else:
                    result["nt_symbol"] = instrument.display_symbol

            return result

        except Exception:
            return None

    def run(self) -> List[Dict]:
        instruments = list(iter_instruments(self.universe_key))
        print("\n" + "=" * 60)
        print(self.config.title)
        print("=" * 60)
        print(f"Scanning {len(instruments)} instruments...")
        print(self.config.filter_line)
        print("=" * 60 + "\n")

        self.results = []

        for instrument in instruments:
            result = self.analyze_instrument(instrument)
            if result:
                self.results.append(result)
                action_emoji = (
                    "🟢"
                    if result["action"] == "LONG"
                    else "🔴"
                    if result["action"] == "SHORT"
                    else "⚪"
                )
                print(
                    f"{action_emoji} [{len(self.results)}] "
                    f"{result['symbol']} ({result['name']})"
                )
                print(
                    f"   Grade: {result['grade']} | Score: {result['score']} | "
                    f"Action: {result['action']}"
                )
                print(
                    f"   Price: {result['price']:.2f} | VWAP: {result['vwap']:.2f} | "
                    f"ATR: {result['atr']:.2f}"
                )
                print(
                    f"   Entry: {result['entry']:.2f} | Stop: {result['stop']:.2f} | "
                    f"Target: {result['target']:.2f} | R/R: {result['risk_reward']}"
                )
                if result["patterns"]:
                    print(f"   Patterns: {', '.join(result['patterns'])}")
                if result["active_fvgs"]:
                    print(f"   Active FVGs: {len(result['active_fvgs'])}")
                print()
            time.sleep(1.0)

        longs = [r for r in self.results if r["action"] == "LONG"]
        shorts = [r for r in self.results if r["action"] == "SHORT"]

        print("=" * 60)
        print(f"ACTIONABLE SETUPS: {len(self.results)}")
        print(f"   LONG:  {len(longs)}")
        print(f"   SHORT: {len(shorts)}")
        print("=" * 60)

        if self.results:
            self._export_excel()
            self._export_text()
        else:
            print("\n⚠️  No actionable setups found today.")

        return self.results

    def _style_header(self, cell, color="1F4E78"):
        cell.font = Font(bold=True, color="FFFFFF", size=11)
        cell.fill = PatternFill(start_color=color, end_color=color, fill_type="solid")
        cell.alignment = Alignment(horizontal="center", vertical="center")

    def _get_grade_color(self, grade: str) -> str:
        return {
            "A+": "C6EFCE",
            "A": "D4EDDA",
            "B": "FFF3CD",
            "C": "F8D7DA",
            "D": "F5C6CB",
        }.get(grade, "FFFFFF")

    def _export_excel(self) -> None:
        if not self.results:
            return
        os.makedirs("reports", exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M")
        filename = f"reports/{self.config.excel_prefix}_{timestamp}.xlsx"

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = self.config.sheet_title

        headers = [
            self.config.symbol_column,
            "Name",
            "Action",
            "Grade",
            "Score",
            "Price",
            "Entry",
            "Stop",
            "Target",
            "R/R",
            "Win %",
            "Trend",
            "RSI",
            "VWAP",
            "ATR",
            "Support",
            "Resistance",
            "HTF Bias",
            "Premium/Discount",
            "Patterns",
            "Active FVGs",
            "Date",
        ]

        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=header)
            self._style_header(cell)

        for row_idx, r in enumerate(self.results, 2):
            values = [
                r["symbol"],
                r["name"],
                r["action"],
                r["grade"],
                r["score"],
                r["price"],
                r["entry"],
                r["stop"],
                r["target"],
                r["risk_reward"],
                r["win_probability"],
                r["trend"],
                r["rsi"],
                r["vwap"],
                r["atr"],
                r["support"],
                r["resistance"],
                r["htf_bias"],
                r["premium_discount"],
                ", ".join(r["patterns"]),
                ", ".join(r["active_fvgs"]),
                r["date"],
            ]
            for col, val in enumerate(values, 1):
                cell = ws.cell(row=row_idx, column=col, value=val)
                if col == 4:
                    color = self._get_grade_color(r["grade"])
                    cell.fill = PatternFill(start_color=color, end_color=color, fill_type="solid")
                if col == 3 and r["action"] == "LONG":
                    cell.font = Font(color="006100", bold=True)
                if col == 3 and r["action"] == "SHORT":
                    cell.font = Font(color="9C0006", bold=True)

        for col in ws.columns:
            max_length = 0
            column = col[0].column_letter
            for cell in col:
                try:
                    max_length = max(max_length, len(str(cell.value)))
                except Exception:
                    pass
            ws.column_dimensions[column].width = min(max_length + 2, 40)

        wb.save(filename)
        print(f"💾 Excel: {filename}")

    def _export_text(self) -> None:
        if not self.results:
            return
        os.makedirs("reports", exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M")
        filename = f"reports/{self.config.excel_prefix}_{timestamp}.txt"

        lines = [
            "=" * 60,
            self.config.text_title,
            f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M %Z')}",
            "=" * 60,
            "",
        ]

        for r in self.results:
            emoji = (
                "🟢 LONG"
                if r["action"] == "LONG"
                else "🔴 SHORT"
                if r["action"] == "SHORT"
                else "⚪"
            )
            lines.append(f"{emoji} {r['symbol']} — {r['name']}")
            lines.append(
                f"   Grade: {r['grade']} | Score: {r['score']} | "
                f"Probability: {r['win_probability']:.0%}"
            )
            lines.append(f"   Entry:   {r['entry']:.2f}")
            lines.append(f"   Stop:    {r['stop']:.2f}")
            lines.append(f"   Target:  {r['target']:.2f}")
            lines.append(f"   R/R:     {r['risk_reward']}")
            lines.append(f"   Current: {r['price']:.2f}")
            if r["patterns"]:
                lines.append(f"   Patterns: {', '.join(r['patterns'])}")
            if r.get("active_fvgs"):
                lines.append(f"   FVGs: {len(r['active_fvgs'])} active")
            lines.append("")

        longs = sum(1 for r in self.results if r["action"] == "LONG")
        shorts = sum(1 for r in self.results if r["action"] == "SHORT")
        lines.append(f"LONG: {longs} | SHORT: {shorts} | Total: {len(self.results)}")
        lines.append("=" * 60)

        with open(filename, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        print(f"💾 Text:  {filename}")


def get_scanner(universe: str) -> UnifiedScanner:
    """Factory for universe-specific scanner."""
    return UnifiedScanner(universe=universe)
