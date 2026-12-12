import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.chart import PieChart, BarChart, Reference
from openpyxl.chart.label import DataLabelList
from datetime import datetime
from typing import List, Dict, Optional
from src.processors.setup_scorer import SetupScore
import os

from configs.branding import CATEGORY_REPORT_PREFIX, DASHBOARD_REPORT_PREFIX, ENGINE_NAME

"""
Professional Excel Dashboard Generator
10-sheet report with charts, conditional formatting, and full data
"""


def _truncate(text: Optional[str], max_len: int) -> str:
    if not text:
        return ""
    s = str(text)
    return s if len(s) <= max_len else s[: max_len - 1] + "…"


class SOXLExcelReporter:
    def __init__(self):
        from src.app.storage import runtime_path

        self.output_dir = str(runtime_path("reports"))  # "reports" unless THESIQ_REPORTS_DIR is set
        os.makedirs(self.output_dir, exist_ok=True)

    def _style_header(self, cell, color="#1F4E78"):
        cell.font = Font(bold=True, color="FFFFFF", size=11, name='Calibri')
        cell.fill = PatternFill(start_color=color, end_color=color, fill_type="solid")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(
            left=Side(style='thin', color='CCCCCC'),
            right=Side(style='thin', color='CCCCCC'),
            top=Side(style='thin', color='CCCCCC'),
            bottom=Side(style='thin', color='CCCCCC')
        )

    def _style_data_cell(self, cell, is_alt_row=False):
        if is_alt_row:
            cell.fill = PatternFill(start_color="F8F9FA", end_color="F8F9FA", fill_type="solid")
        cell.alignment = Alignment(horizontal="left", vertical="center")
        cell.border = Border(
            left=Side(style='thin', color='E0E0E0'),
            right=Side(style='thin', color='E0E0E0'),
            top=Side(style='thin', color='E0E0E0'),
            bottom=Side(style='thin', color='E0E0E0')
        )

    def _get_grade_color(self, grade):
        colors = {
            "A+": "C6EFCE",
            "A": "D4EDDA",
            "B": "FFF3CD",
            "C": "F8D7DA",
            "D": "F5C6CB",
        }
        return colors.get(grade, "FFFFFF")

    def generate(self, setups: List[SetupScore], vix: float, macro_ctx: Optional[dict] = None,
                 ml_results: Optional[dict] = None, indicators_data: Optional[dict] = None,
                 sentiment_data: Optional[dict] = None,
                 source_health: Optional[dict] = None,
                 journal_records: Optional[list] = None) -> str:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M")
        filename = f"{self.output_dir}/{DASHBOARD_REPORT_PREFIX}_{timestamp}.xlsx"

        wb = openpyxl.Workbook()
        wb.remove(wb.active)

        journal_records = journal_records or []
        self._create_rules_dashboard_sheet(wb, journal_records)
        self._create_legacy_scores_sheet(wb, setups)
        self._create_summary_sheet(wb, setups, vix, macro_ctx, ml_results)
        self._create_setups_sheet(wb, setups, ml_results, sentiment_data)
        self._create_holdings_sheet(wb, setups, indicators_data, sentiment_data)
        self._create_technical_sheet(wb, setups, indicators_data)
        self._create_impact_sheet(wb, setups)
        self._create_pattern_sheet(wb, setups)
        self._create_macro_sheet(wb, macro_ctx)
        self._create_journal_sheet(wb)
        self._create_checklist_sheet(wb, setups, vix)
        self._create_risk_sheet(wb, setups)
        self._create_weekly_summary_sheet(wb)
        self._create_model_performance_sheet(wb)
        self._create_source_health_sheet(wb, source_health)

        wb.save(filename)
        return filename

    def _create_rules_dashboard_sheet(self, wb, journal_records: list):
        ws = wb.create_sheet("Rules Dashboard", 0)
        ws.sheet_properties.tabColor = "1F4E78"

        headers = [
            "ticker", "group", "rules_grade", "bias", "phase",
            "data_status", "risk_status", "trade_allowed",
            "rr", "rr_quality",
            "invalidation", "invalidation_source", "invalidation_quality",
            "target", "target_source", "target_quality",
            "block_reasons", "confidence",
            "company_label", "company_score", "business_quality", "growth_story",
            "financial_risk", "market_behavior", "company_warnings",
            "catalyst_type", "move_quality", "catalyst_score", "earnings_reaction",
            "last_earnings", "next_earnings",             "catalyst_summary",
            "quartr_available", "quartr_tone", "quartr_quality", "quartr_summary",
            "move_driver", "move_start", "move_pct", "volume_confirm",
            "move_earnings_event", "move_news_event", "sector_aligned", "market_aligned",
            "move_attribution_summary",
        ]
        ws.append(headers)
        for h in ws[1]:
            self._style_header(h, "1F4E78")

        for i, record in enumerate(journal_records, 2):
            rp = record.get("risk_plan") or {}
            block_reasons = record.get("block_reasons") or []
            row = [
                record.get("ticker"),
                record.get("scan_group"),
                record.get("setup_label"),
                record.get("trade_bias"),
                record.get("market_phase"),
                record.get("data_status"),
                record.get("risk_status"),
                "YES" if record.get("trade_allowed") else "NO",
                rp.get("risk_reward_ratio"),
                rp.get("rr_quality") or record.get("rr_quality"),
                rp.get("invalidation_price"),
                rp.get("invalidation_source") or record.get("invalidation_source"),
                rp.get("invalidation_quality") or record.get("invalidation_quality"),
                rp.get("target_price"),
                rp.get("target_source") or record.get("target_source"),
                rp.get("target_quality") or record.get("target_quality"),
                "; ".join(block_reasons) if block_reasons else record.get("trade_block_reason", ""),
                record.get("data_confidence_score"),
                record.get("company_evaluation_label"),
                record.get("company_evaluation_score"),
                record.get("business_quality_score"),
                record.get("growth_story_score"),
                record.get("financial_risk_score"),
                record.get("market_behavior_score"),
                "; ".join(record.get("company_warnings") or []),
                record.get("catalyst_type"),
                record.get("move_quality"),
                record.get("catalyst_score"),
                record.get("earnings_reaction_label"),
                record.get("last_earnings_date"),
                record.get("next_earnings_date"),
                record.get("catalyst_summary"),
                "YES" if record.get("quartr_summary_available") else "NO",
                record.get("management_tone_label"),
                record.get("earnings_quality_label"),
                record.get("quartr_research_summary"),
                record.get("likely_move_driver"),
                record.get("move_start_date"),
                record.get("move_pct_since_start"),
                record.get("volume_confirmation"),
                record.get("related_earnings_event"),
                record.get("related_news_event"),
                record.get("sector_aligned"),
                record.get("market_aligned"),
                record.get("move_attribution_summary"),
            ]
            for j, val in enumerate(row, 1):
                cell = ws.cell(row=i, column=j, value=val)
                self._style_data_cell(cell, i % 2 == 0)
                if j == 3 and val in ("A", "B", "C", "No Trade"):
                    color = self._get_grade_color("A" if val == "A" else val if val in ("B", "C") else "D")
                    cell.fill = PatternFill(start_color=color, end_color=color, fill_type="solid")

        for col_idx, width in enumerate(
            [
                10, 22, 12, 10, 14, 12, 12, 12, 8, 10, 12, 18, 16, 10, 18, 14, 40, 12,
                22, 12, 14, 12, 14, 14, 36,
                16, 22, 12, 22, 14, 14, 48,
                14, 12, 12, 40,
                22, 14, 10, 14, 28, 22, 14, 14, 52,
            ],
            start=1,
        ):
            ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width

    def _create_legacy_scores_sheet(self, wb, setups: List[SetupScore]):
        ws = wb.create_sheet("Legacy Scores", 1)
        ws.sheet_properties.tabColor = "95A5A6"

        headers = [
            "ticker",
            "legacy_secondary_score",
            "legacy_grade",
            "compatibility_note",
        ]
        ws.append(headers)
        for h in ws[1]:
            self._style_header(h, "95A5A6")

        note = "Excel compatibility only — use Rules Dashboard for decisions"
        for i, s in enumerate(setups, 2):
            row = [s.ticker, s.score, s.grade, note]
            for j, val in enumerate(row, 1):
                cell = ws.cell(row=i, column=j, value=val)
                self._style_data_cell(cell, i % 2 == 0)
                if j == 3:
                    cell.fill = PatternFill(
                        start_color=self._get_grade_color(val),
                        end_color=self._get_grade_color(val),
                        fill_type="solid",
                    )

        ws.column_dimensions["A"].width = 10
        ws.column_dimensions["B"].width = 22
        ws.column_dimensions["C"].width = 14
        ws.column_dimensions["D"].width = 52

    def _create_summary_sheet(self, wb, setups, vix, macro_ctx, ml_results=None):
        ws = wb.create_sheet("Executive Summary")
        ws.sheet_properties.tabColor = "1F4E78"

        ws.merge_cells('A1:F1')
        ws['A1'] = "SOXL ULTIMATE PREDICTION ENGINE"
        ws['A1'].font = Font(size=20, bold=True, color="1F4E78", name='Calibri')
        ws['A1'].alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[1].height = 30

        ws.merge_cells('A2:F2')
        ws['A2'] = f"Report Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')} | Market Status: ACTIVE"
        ws['A2'].font = Font(size=10, italic=True, color="666666")
        ws['A2'].alignment = Alignment(horizontal="center")
        ws.row_dimensions[2].height = 20

        ws.merge_cells('A4:F4')
        ws['A4'] = "📊 MARKET SNAPSHOT"
        self._style_header(ws['A4'], "2C3E50")
        ws.row_dimensions[4].height = 25

        macro_data = [
            ["Indicator", "Value", "Status", "Impact"],
            ["VIX", f"{vix:.2f}", "Low" if vix < 20 else "Moderate" if vix < 25 else "High",
             "✅ Favorable" if vix < 20 else "⚠️ Caution"],
            ["DXY", f"{macro_ctx.get('dxy', 'N/A') if macro_ctx else 'N/A'}", "Stable", "Neutral"],
            ["10Y Treasury", f"{macro_ctx.get('tnx', 'N/A') if macro_ctx else 'N/A'}%",
             "Rising" if macro_ctx and self._safe_float(macro_ctx.get('tnx', 0)) > 4.5 else "Stable", "⚠️ Watch rates"],
            ["SMH 5D", f"{macro_ctx.get('sector_perf', 0) if macro_ctx else 0:+.1f}%",
             "Strong" if macro_ctx and self._safe_float(macro_ctx.get('sector_perf', 0)) > 2 else "Moderate",
             "✅ Bullish" if macro_ctx and self._safe_float(macro_ctx.get('sector_perf', 0)) > 0 else "⚠️ Weak"],
            ["Context", macro_ctx.get('context', 'neutral').upper() if macro_ctx else "N/A", "",
             "🟢 GO" if macro_ctx and macro_ctx.get('context') in ['bullish', 'strongly_bullish'] else "🟡 WAIT"],
        ]

        for i, row in enumerate(macro_data, start=5):
            for j, val in enumerate(row, start=1):
                cell = ws.cell(row=i, column=j, value=val)
                if i == 5:
                    self._style_header(cell, "34495E")
                else:
                    self._style_data_cell(cell, i % 2 == 0)

        ws.merge_cells('A12:D12')
        ws['A12'] = "📈 SETUP GRADE DISTRIBUTION"
        self._style_header(ws['A12'], "2C3E50")

        a_plus = sum(1 for s in setups if s.grade == "A+")
        a = sum(1 for s in setups if s.grade == "A")
        b = sum(1 for s in setups if s.grade == "B")
        c = sum(1 for s in setups if s.grade == "C")
        d = len(setups) - a_plus - a - b - c

        grade_data = [
            ["Grade", "Count", "Quality", "Action"],
            ["A+", a_plus, "Optimal", "Immediate entry"],
            ["A", a, "Strong", "High priority"],
            ["B", b, "Good", "Monitor closely"],
            ["C", c, "Marginal", "Wait for improvement"],
            ["D", d, "Weak", "Avoid"],
        ]

        for i, row in enumerate(grade_data, start=13):
            for j, val in enumerate(row, start=1):
                cell = ws.cell(row=i, column=j, value=val)
                if i == 13:
                    self._style_header(cell, "34495E")
                else:
                    self._style_data_cell(cell, i % 2 == 0)
                    if j == 1:
                        cell.fill = PatternFill(start_color=self._get_grade_color(val),
                                               end_color=self._get_grade_color(val), fill_type="solid")

        pie = PieChart()
        pie.title = "Setup Distribution"
        labels = Reference(ws, min_col=1, min_row=14, max_row=18)
        data = Reference(ws, min_col=2, min_row=13, max_row=18)
        pie.add_data(data, titles_from_data=True)
        pie.set_categories(labels)
        pie.dataLabels = DataLabelList()
        pie.dataLabels.showPercent = True
        ws.add_chart(pie, "E13")

        ws.merge_cells('A21:D21')
        ws['A21'] = "🏆 TOP 3 SETUPS"
        self._style_header(ws['A21'], "27AE60")

        top = sorted(setups, key=lambda x: x.score, reverse=True)[:3]
        top_data = [["Rank", "Ticker", "Grade", "Score", "R/R", "ML Signal"]]
        for i, s in enumerate(top, 1):
            ml = ml_results.get(s.ticker, {}) if ml_results else {}
            ml_pred = ml.get('prediction', 'N/A').upper()
            top_data.append([i, s.ticker, s.grade, s.score, s.risk_reward, ml_pred])

        for i, row in enumerate(top_data, start=22):
            for j, val in enumerate(row, start=1):
                cell = ws.cell(row=i, column=j, value=val)
                if i == 22:
                    self._style_header(cell, "27AE60")
                else:
                    self._style_data_cell(cell, i % 2 == 0)
                    if j == 3:
                        cell.fill = PatternFill(start_color=self._get_grade_color(val),
                                               end_color=self._get_grade_color(val), fill_type="solid")

        ws.column_dimensions['A'].width = 15
        ws.column_dimensions['B'].width = 12
        ws.column_dimensions['C'].width = 15
        ws.column_dimensions['D'].width = 18
        ws.column_dimensions['E'].width = 15
        ws.column_dimensions['F'].width = 15

    def _create_setups_sheet(self, wb, setups, ml_results=None, sentiment_data=None):
        ws = wb.create_sheet("Active Setups")
        ws.sheet_properties.tabColor = "27AE60"

        headers = ["Ticker", "Grade", "Score", "Direction", "Entry", "Stop", "Target",
                   "R/R", "Confidence", "Setup Type", "ML Pred", "ML Prob", "Sentiment", "Signal"]
        ws.append(headers)
        for h in ws[1]:
            self._style_header(h, "27AE60")

        active = [s for s in setups if s.grade in ["A+", "A", "B"]]
        for i, s in enumerate(active, 2):
            ml = ml_results.get(s.ticker, {}) if ml_results else {}
            ml_pred = ml.get('prediction', 'N/A')
            ml_prob = ml.get('up_probability', 0)

            sentiment = sentiment_data.get(s.ticker, {}).get('signal', 'N/A').upper() if sentiment_data else 'N/A'

            if ml_pred == 'up' and s.direction == 'long':
                signal = "✅ AGREE"
            elif ml_pred == 'down' and s.direction == 'short':
                signal = "✅ AGREE"
            elif ml_pred == 'neutral':
                signal = "⚪ NEUTRAL"
            else:
                signal = "⚠️ CONFLICT"

            row = [s.ticker, s.grade, s.score, s.direction, s.entry_price,
                   s.stop_loss, s.target_1, s.risk_reward, f"{s.confidence}%",
                   s.setup_type, ml_pred.upper(), f"{ml_prob:.0%}", sentiment, signal]

            for j, val in enumerate(row, 1):
                cell = ws.cell(row=i, column=j, value=val)
                self._style_data_cell(cell, i % 2 == 0)
                if j == 2:
                    cell.fill = PatternFill(start_color=self._get_grade_color(val),
                                           end_color=self._get_grade_color(val), fill_type="solid")

        for col in ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L', 'M', 'N']:
            ws.column_dimensions[col].width = 12

    def _create_holdings_sheet(self, wb, setups, indicators_data=None, sentiment_data=None):
        ws = wb.create_sheet("Holdings Health")
        ws.sheet_properties.tabColor = "3498DB"

        headers = ["Ticker", "Name", "Grade", "Score", "Trend", "RSI", "MACD",
                   "Volume", "Sentiment", "Status", "Recommendation"]
        ws.append(headers)
        for h in ws[1]:
            self._style_header(h, "3498DB")

        for i, s in enumerate(setups, 2):
            status = "Strong" if s.grade in ["A+", "A"] else "Good" if s.grade == "B" else "Weak"
            rec = "BUY" if s.grade in ["A+", "A"] else "WATCH" if s.grade == "B" else "AVOID"

            ind = indicators_data.get(s.ticker, {}) if indicators_data else {}
            rsi = ind.get('rsi', 'N/A')
            macd = ind.get('macd', 'N/A')
            sentiment = sentiment_data.get(s.ticker, {}).get('signal', 'N/A').upper() if sentiment_data else 'N/A'

            row = [s.ticker, s.name, s.grade, s.score,
                   s.technical_summary.split(" | ")[0] if " | " in s.technical_summary else s.technical_summary,
                   rsi, macd, "High" if s.volume_confirmation else "Normal", sentiment, status, rec]

            for j, val in enumerate(row, 1):
                cell = ws.cell(row=i, column=j, value=val)
                self._style_data_cell(cell, i % 2 == 0)
                if j == 3:
                    cell.fill = PatternFill(start_color=self._get_grade_color(val),
                                           end_color=self._get_grade_color(val), fill_type="solid")
                if j == 11:
                    if val == "BUY":
                        cell.font = Font(bold=True, color="27AE60")
                    elif val == "AVOID":
                        cell.font = Font(bold=True, color="E74C3C")

        for col in ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K']:
            ws.column_dimensions[col].width = 13

    def _create_technical_sheet(self, wb, setups, indicators_data=None):
        ws = wb.create_sheet("Technical Deep Dive")
        ws.sheet_properties.tabColor = "9B59B6"

        headers = ["Ticker", "Price", "EMA20", "EMA50", "EMA200", "RSI", "MACD",
                   "MACD Hist", "BB%", "StochK", "VWAP", "ATR", "Support", "Resistance"]
        ws.append(headers)
        for h in ws[1]:
            self._style_header(h, "9B59B6")

        for i, s in enumerate(setups, 2):
            ind = indicators_data.get(s.ticker, {}) if indicators_data else {}

            row = [
                s.ticker,
                ind.get('price', s.entry_price),
                ind.get('ema_20', 'N/A'),
                ind.get('ema_50', 'N/A'),
                ind.get('ema_200', 'N/A'),
                ind.get('rsi', 'N/A'),
                ind.get('macd', 'N/A'),
                ind.get('macd_hist', 'N/A'),
                ind.get('bollinger_pct', 'N/A'),
                ind.get('stoch_k', 'N/A'),
                ind.get('vwap', 'N/A'),
                ind.get('atr', 'N/A'),
                ind.get('support', 'N/A'),
                ind.get('resistance', 'N/A'),
            ]

            for j, val in enumerate(row, 1):
                cell = ws.cell(row=i, column=j, value=val)
                self._style_data_cell(cell, i % 2 == 0)

        for col in ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L', 'M', 'N']:
            ws.column_dimensions[col].width = 11

    def _create_impact_sheet(self, wb, setups):
        ws = wb.create_sheet("Impact Matrix")
        ws.sheet_properties.tabColor = "E67E22"

        ws.merge_cells('A1:E1')
        ws['A1'] = "IMPACT MATRIX — How Each Holding Affects SOXL"
        self._style_header(ws['A1'], "E67E22")

        ws['A2'] = "Higher weight = bigger impact on SOXL price movement"
        ws['A2'].font = Font(italic=True, size=9, color="666666")

        headers = ["Ticker", "Score", "Grade", "Impact Level", "Action Required"]
        ws.append(headers)
        for h in ws[4]:
            self._style_header(h, "E67E22")

        for i, s in enumerate(setups, 5):
            impact = "High" if s.score >= 8 else "Medium" if s.score >= 6 else "Low"
            action = "Watch closely" if impact == "High" else "Monitor" if impact == "Medium" else "Ignore"

            row = [s.ticker, s.score, s.grade, impact, action]
            for j, val in enumerate(row, 1):
                cell = ws.cell(row=i, column=j, value=val)
                self._style_data_cell(cell, i % 2 == 0)
                if j == 3:
                    cell.fill = PatternFill(start_color=self._get_grade_color(val),
                                           end_color=self._get_grade_color(val), fill_type="solid")

    def _create_pattern_sheet(self, wb, setups):
        ws = wb.create_sheet("Pattern Analysis")
        ws.sheet_properties.tabColor = "F39C12"

        headers = ["Ticker", "Patterns Found", "Direction", "Confidence", "Entry", "Target", "Status"]
        ws.append(headers)
        for h in ws[1]:
            self._style_header(h, "F39C12")

        for i, s in enumerate(setups, 2):
            patterns = ", ".join(s.pattern_list) if s.pattern_list else "None detected"
            status = "Active" if s.pattern_list else "None"

            row = [s.ticker, patterns, s.direction, s.confidence, s.entry_price, s.target_1, status]
            for j, val in enumerate(row, 1):
                cell = ws.cell(row=i, column=j, value=val)
                self._style_data_cell(cell, i % 2 == 0)

    def _create_macro_sheet(self, wb, macro_ctx):
        ws = wb.create_sheet("Macro Dashboard")
        ws.sheet_properties.tabColor = "1ABC9C"

        ws.merge_cells('A1:C1')
        ws['A1'] = "MACRO DASHBOARD"
        self._style_header(ws['A1'], "1ABC9C")

        if macro_ctx:
            for i, (key, val) in enumerate(macro_ctx.items(), 3):
                ws.cell(row=i, column=1, value=key.replace("_", " ").title()).font = Font(bold=True)
                ws.cell(row=i, column=2, value=str(val))
                ws.cell(row=i, column=3, value=self._interpret_macro(key, val))
        else:
            ws['A3'] = "No macro data available"

    def _interpret_macro(self, key, val):
        try:
            num_val = float(str(val).replace('%', '').replace('$', ''))
        except (ValueError, TypeError):
            return ""

        interpretations = {
            'vix': "Low = bullish" if num_val < 20 else "High = bearish" if num_val > 25 else "Moderate",
            'dxy': "Strong dollar" if num_val > 105 else "Weak dollar" if num_val < 100 else "Neutral",
            'tnx': "High rates" if num_val > 4.5 else "Low rates" if num_val < 3 else "Moderate",
            'sector_perf': "Strong" if num_val > 2 else "Weak" if num_val < -2 else "Mixed",
        }
        return interpretations.get(key, "")

    def _safe_float(self, val):
        """Safely convert value to float."""
        try:
            return float(str(val).replace('%', '').replace('$', ''))
        except (ValueError, TypeError):
            return 0.0

    def _create_journal_sheet(self, wb):
        ws = wb.create_sheet("Trade Journal")
        ws.sheet_properties.tabColor = "95A5A6"

        headers = ["Date", "Ticker", "Direction", "Entry Price", "Exit Price",
                   "P/L $", "P/L %", "Grade at Entry", "ML Signal", "Notes"]
        ws.append(headers)
        for h in ws[1]:
            self._style_header(h, "95A5A6")

        ws.append(["2026-05-21", "EXAMPLE", "LONG", "150.00", "160.00",
                   "10.00", "6.7%", "A", "UP", "First trade — worked perfectly"])

    def _create_checklist_sheet(self, wb, setups, vix):
        ws = wb.create_sheet("Daily Checklist")
        ws.sheet_properties.tabColor = "E74C3C"

        ws.merge_cells('A1:C1')
        ws['A1'] = "DAILY TRADING CHECKLIST"
        self._style_header(ws['A1'], "E74C3C")

        a_count = sum(1 for s in setups if s.grade in ["A+", "A"])

        checklist = [
            ["☐ Pre-Market Checks", "", ""],
            [f"☐ VIX Check: {vix}", "PASS" if vix < 25 else "CAUTION", "Target < 20"],
            [f"☐ A+ Setups Found: {a_count}", "PASS" if a_count > 0 else "NONE", "Need at least 1 A+"],
            ["☐ Macro Context", "PASS", "Bullish or neutral"],
            ["☐ Sector Check (SMH)", "PASS", "Positive 5D performance"],
            ["", "", ""],
            ["☐ Trade Execution", "", ""],
            ["☐ Position size ≤ 20% portfolio", "", ""],
            ["☐ Stop loss set at 8%", "", ""],
            ["☐ Take profit target 20%", "", ""],
            ["☐ ML signal agrees with technical", "", ""],
            ["", "", ""],
            ["☐ Post-Trade", "", ""],
            ["☐ Journal updated", "", ""],
            ["☐ Risk limits checked", "", ""],
        ]

        for i, row in enumerate(checklist, 3):
            for j, val in enumerate(row, 1):
                cell = ws.cell(row=i, column=j, value=val)
                if i == 3 or i == 9 or i == 15:
                    cell.font = Font(bold=True, size=11, color="1F4E78")
                else:
                    self._style_data_cell(cell, i % 2 == 0)

    def _create_risk_sheet(self, wb, setups):
        ws = wb.create_sheet("Risk Management")
        ws.sheet_properties.tabColor = "C0392B"

        headers = ["Ticker", "Position Size %", "Stop Loss", "Max Loss $",
                   "Portfolio Impact", "R/R Ratio", "Risk Rating", "Kelly %"]
        ws.append(headers)
        for h in ws[1]:
            self._style_header(h, "C0392B")

        for i, s in enumerate(setups, 2):
            risk_rating = "Low" if s.risk_reward > 2 else "Medium" if s.risk_reward > 1 else "High"
            kelly = ((s.win_probability * s.risk_reward - (1 - s.win_probability)) / s.risk_reward * 100) if s.risk_reward > 0 else 0

            row = [s.ticker, "", s.stop_loss, "", "", s.risk_reward, risk_rating, f"{kelly:.1f}%"]
            for j, val in enumerate(row, 1):
                cell = ws.cell(row=i, column=j, value=val)
                self._style_data_cell(cell, i % 2 == 0)
                if j == 7:
                    if val == "Low":
                        cell.fill = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
                    elif val == "High":
                        cell.fill = PatternFill(start_color="F5C6CB", end_color="F5C6CB", fill_type="solid")
    def _create_weekly_summary_sheet(self, wb):
        """Weekly summary of backtest results: trades, P&L, metrics."""
        ws = wb.create_sheet("Weekly Summary")
        ws.sheet_properties.tabColor = "8E44AD"

        ws.merge_cells('A1:D1')
        ws['A1'] = "WEEKLY BACKTEST SUMMARY"
        self._style_header(ws['A1'], "8E44AD")

        # Read last 4 backtest summaries
        import glob
        import json
        pattern = os.path.join(self.output_dir, "..", "reports", "backtest_summary_*.json")
        files = sorted(glob.glob(pattern), reverse=True)[:4]

        headers = ["Week", "Trades", "Win Rate %", "Profit Factor", "Total Return %", "Avg Win %", "Avg Loss %"]
        ws.append(headers)
        for h in ws[2]:
            self._style_header(h, "8E44AD")

        if not files:
            ws.append(["No backtest data available", "", "", "", "", "", ""])
        else:
            for idx, path in enumerate(files, 1):
                try:
                    with open(path, "r") as f:
                        data = json.load(f)
                    m = data.get("metrics", {})
                    ws.append([
                        f"Week {idx}",
                        m.get("trades", 0),
                        m.get("win_rate", 0),
                        m.get("profit_factor", 0),
                        m.get("total_return", 0),
                        m.get("avg_win", 0),
                        m.get("avg_loss", 0),
                    ])
                except Exception:
                    ws.append([f"Week {idx}", "Error", "", "", "", "", ""])

        for row in ws.iter_rows(min_row=3, max_row=ws.max_row):
            for cell in row:
                self._style_data_cell(cell, cell.row % 2 == 0)

        for col in ['A', 'B', 'C', 'D', 'E', 'F', 'G']:
            ws.column_dimensions[col].width = 14

    def _create_model_performance_sheet(self, wb):
        """Production vs candidate model comparison."""
        ws = wb.create_sheet("Model Performance")
        ws.sheet_properties.tabColor = "16A085"

        ws.merge_cells('A1:D1')
        ws['A1'] = "MODEL REGISTRY"
        self._style_header(ws['A1'], "16A085")

        registry_path = os.path.join(self.output_dir, "..", "models", "model_registry.json")
        headers = ["Model", "Status", "Sharpe", "Accuracy", "Trades Simulated", "Created At"]
        ws.append(headers)
        for h in ws[2]:
            self._style_header(h, "16A085")

        if not os.path.exists(registry_path):
            ws.append(["No registry found", "", "", "", "", ""])
        else:
            try:
                with open(registry_path, "r") as f:
                    registry = json.load(f)
                prod = registry.get("production")
                for entry in registry.get("history", []):
                    filename = entry.get("filename", "")
                    metrics = entry.get("metrics", {})
                    status = "🟢 PRODUCTION" if filename == prod else "⚪ Candidate"
                    ws.append([
                        filename,
                        status,
                        metrics.get("sharpe", 0),
                        metrics.get("accuracy", 0),
                        metrics.get("trades_simulated", 0),
                        entry.get("created_at", ""),
                    ])
            except Exception:
                ws.append(["Error reading registry", "", "", "", "", ""])

        for row in ws.iter_rows(min_row=3, max_row=ws.max_row):
            for cell in row:
                self._style_data_cell(cell, cell.row % 2 == 0)

        for col in ['A', 'B', 'C', 'D', 'E', 'F']:
            ws.column_dimensions[col].width = 18

    def _create_source_health_sheet(self, wb, source_health: Optional[dict] = None):
        """Data source health: last successful fetch per source."""
        ws = wb.create_sheet("Data Source Health")
        ws.sheet_properties.tabColor = "D35400"

        ws.merge_cells('A1:D1')
        ws['A1'] = "DATA SOURCE HEALTH"
        self._style_header(ws['A1'], "D35400")

        headers = ["Source", "Status", "Last Success", "Latency (ms)", "Notes"]
        ws.append(headers)
        for h in ws[2]:
            self._style_header(h, "D35400")

        defaults = {
            "Yahoo Finance": {"status": "Unknown", "last_success": "N/A", "latency_ms": "N/A", "notes": ""},
            "Polygon.io": {"status": "Unknown", "last_success": "N/A", "latency_ms": "N/A", "notes": ""},
            "Finnhub": {"status": "Unknown", "last_success": "N/A", "latency_ms": "N/A", "notes": ""},
            "NewsAPI": {"status": "Unknown", "last_success": "N/A", "latency_ms": "N/A", "notes": ""},
        }

        health = source_health if source_health else defaults
        for source, info in health.items():
            ws.append([
                source,
                info.get("status", "Unknown"),
                info.get("last_success", "N/A"),
                info.get("latency_ms", "N/A"),
                info.get("notes", ""),
            ])

        for row in ws.iter_rows(min_row=3, max_row=ws.max_row):
            for cell in row:
                self._style_data_cell(cell, cell.row % 2 == 0)
                if cell.column == 2:
                    val = str(cell.value).lower()
                    if val == "ok":
                        cell.fill = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
                    elif val in ("error", "down"):
                        cell.fill = PatternFill(start_color="F5C6CB", end_color="F5C6CB", fill_type="solid")

        for col in ['A', 'B', 'C', 'D', 'E']:
            ws.column_dimensions[col].width = 18

    def generate_category_workbook(
        self,
        records: list,
        grouped_payload: dict,
        *,
        universe_key: str = "",
        universe_label: str = "",
        pltr_driver_summary: dict | None = None,
    ) -> str:
        """Phase 16 — tabbed workbook by professional market category."""
        from configs.opportunity_universes import EXCEL_SHEET_ORDER

        timestamp = datetime.now().strftime("%Y%m%d_%H%M")
        safe_key = universe_key.replace(" ", "_") or "opportunity"
        filename = f"{self.output_dir}/{CATEGORY_REPORT_PREFIX}_{safe_key}_{timestamp}.xlsx"

        wb = openpyxl.Workbook()
        wb.remove(wb.active)

        headers = [
            "Rank",
            "Ticker",
            "Sector",
            "Theme",
            "Category",
            "Universe",
            "Rules Grade",
            "Bias",
            "Score",
            "High-Quality Research",
            "Watchlist",
            "Options Score",
            "Options Label",
            "Option Style",
            "Holding Window",
            "Chain Check",
            "Data",
            "Risk",
            "Trade Allowed",
            "Backtest Label",
            "Discount Label",
            "Discount Score",
            "20d Low Dist %",
            "Nearest Support",
            "Note",
            "Research Classification",
            "Research Summary",
        ]

        grouped = grouped_payload.get("grouped_opportunities") or {}

        for sheet_name, category_key in EXCEL_SHEET_ORDER:
            ws = wb.create_sheet(sheet_name[:31])
            ws.append(headers)
            for h in ws[1]:
                self._style_header(h, "1F4E78")

            if "|" in category_key:
                cat_keys = category_key.split("|")
                rows = []
                for ck in cat_keys:
                    rows.extend(grouped.get(ck) or [])
                rows.sort(key=lambda r: r.get("opportunity_rank") or 9999)
            else:
                rows = grouped.get(category_key) or []

            for i, row in enumerate(rows, 2):
                ticker = row.get("ticker")
                full = next((r for r in records if r.get("ticker") == ticker), row)
                theme = full.get("theme") or row.get("theme") or []
                theme_str = ", ".join(theme) if isinstance(theme, list) else str(theme)
                values = [
                    row.get("opportunity_rank"),
                    ticker,
                    full.get("sector") or row.get("sector"),
                    theme_str,
                    full.get("category") or row.get("category"),
                    full.get("universe") or row.get("universe"),
                    full.get("setup_label") or row.get("setup_label"),
                    full.get("trade_bias") or row.get("trade_bias"),
                    row.get("opportunity_score"),
                    full.get("trade_ready_score") or row.get("trade_ready_score"),
                    full.get("watchlist_score") or row.get("watchlist_score"),
                    full.get("options_opportunity_score") or row.get("options_opportunity_score"),
                    full.get("options_label") or row.get("options_label"),
                    full.get("likely_option_style") or row.get("likely_option_style"),
                    full.get("expected_holding_window") or row.get("expected_holding_window"),
                    "YES" if full.get("manual_chain_check_required") or row.get("manual_chain_check_required") else "NO",
                    full.get("data_status"),
                    full.get("risk_status"),
                    "YES" if full.get("trade_allowed") else "NO",
                    full.get("historical_dependability_label") or full.get("dependability_label"),
                    full.get("discount_label") or row.get("discount_label"),
                    full.get("discount_zone_score") or row.get("discount_zone_score"),
                    full.get("distance_from_20d_low") or row.get("distance_from_20d_low"),
                    full.get("nearest_support") or row.get("nearest_support"),
                    full.get("backtest_context_note") or row.get("backtest_context_note"),
                    (
                        full.get("research_board_summary")
                        or (full.get("analyst_reports") or {}).get("research_board")
                        or {}
                    ).get("research_classification"),
                    _truncate(
                        (
                            full.get("research_board_summary")
                            or (full.get("analyst_reports") or {}).get("research_board")
                            or {}
                        ).get("final_research_summary"),
                        200,
                    ),
                ]
                for j, val in enumerate(values, 1):
                    cell = ws.cell(row=i, column=j, value=val)
                    self._style_data_cell(cell, i % 2 == 0)

            for col_idx, width in enumerate(
                [8, 10, 16, 28, 22, 14, 12, 10, 10, 10, 10, 12, 16, 10, 12, 10, 10, 10, 12, 14, 40, 22, 48],
                start=1,
            ):
                ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width

        meta = wb.create_sheet("_Meta", 0)
        meta.append(["universe_key", universe_key])
        meta.append(["universe_label", universe_label])
        meta.append(["generated_at", datetime.now().isoformat()])
        meta.append(["record_count", len(records)])

        self._create_research_board_summary_sheet(wb, records)
        self._create_fundamentals_evidence_sheet(wb, records)
        self._create_technical_evidence_sheet(wb, records)
        self._create_catalyst_evidence_sheet(wb, records)
        if pltr_driver_summary:
            self._create_pltr_driver_summary_sheet(wb, pltr_driver_summary)

        wb.save(filename)
        return filename

    def _create_research_board_summary_sheet(self, wb, records: list) -> None:
        """Phase L4 — flat Research Board rows for Excel review."""
        from src.opportunity.research_board_export import (
            RESEARCH_BOARD_EXPORT_COLUMNS,
            research_board_rows_from_records,
        )

        ws = wb.create_sheet("Research Board Summary", 1)
        ws.sheet_properties.tabColor = "7030A0"
        headers = list(RESEARCH_BOARD_EXPORT_COLUMNS)
        ws.append(headers)
        for h in ws[1]:
            self._style_header(h, "7030A0")

        for row in research_board_rows_from_records(records):
            ws.append([row.get(col, "") for col in headers])

        for col_idx, width in enumerate(
            [
                10, 22, 28, 14, 12, 12, 18, 16, 22, 18, 18, 12, 36, 36, 28, 40, 56,
                28, 28, 28, 40, 22, 22, 28, 40,
            ],
            start=1,
        ):
            ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width

        for i in range(2, ws.max_row + 1):
            for cell in ws[i]:
                self._style_data_cell(cell, i % 2 == 0)

    def _create_fundamentals_evidence_sheet(self, wb, records: list) -> None:
        """Phase M2 — per-category fundamentals evidence rows."""
        from src.opportunity.research_board_export import (
            FUNDAMENTALS_EVIDENCE_EXPORT_COLUMNS,
            fundamentals_evidence_rows_from_records,
        )

        ws = wb.create_sheet("Fundamentals Evidence", 2)
        ws.sheet_properties.tabColor = "548235"
        headers = list(FUNDAMENTALS_EVIDENCE_EXPORT_COLUMNS)
        ws.append(headers)
        for h in ws[1]:
            self._style_header(h, "548235")

        for row in fundamentals_evidence_rows_from_records(records):
            ws.append([row.get(col, "") for col in headers])

        for col_idx, width in enumerate([10, 28, 8, 8, 52, 12, 32], start=1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width

        for i in range(2, ws.max_row + 1):
            for cell in ws[i]:
                self._style_data_cell(cell, i % 2 == 0)

    def _create_pltr_driver_summary_sheet(self, wb, summary: dict) -> None:
        """Phase P2 — PLTR driver ecosystem context (one sheet, research only)."""
        from src.opportunity.pltr_driver_summary import pltr_driver_summary_excel_rows

        ws = wb.create_sheet("PLTR Driver Summary")
        ws.sheet_properties.tabColor = "7030A0"
        for row in pltr_driver_summary_excel_rows(summary):
            ws.append(row)
        for col_idx, width in enumerate([22, 36, 14, 16, 14, 12], start=1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width

    def _create_catalyst_evidence_sheet(self, wb, records: list) -> None:
        """Phase O2 — per-category catalyst / Quartr evidence rows."""
        from src.opportunity.research_board_export import (
            CATALYST_EVIDENCE_EXPORT_COLUMNS,
            catalyst_evidence_rows_from_records,
        )

        ws = wb.create_sheet("Catalyst Evidence", 4)
        ws.sheet_properties.tabColor = "C65911"
        headers = list(CATALYST_EVIDENCE_EXPORT_COLUMNS)
        ws.append(headers)
        for h in ws[1]:
            self._style_header(h, "C65911")

        for row in catalyst_evidence_rows_from_records(records):
            ws.append([row.get(col, "") for col in headers])

        for col_idx, width in enumerate([10, 28, 8, 8, 52, 12, 32], start=1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width

        for i in range(2, ws.max_row + 1):
            for cell in ws[i]:
                self._style_data_cell(cell, i % 2 == 0)

    def _create_technical_evidence_sheet(self, wb, records: list) -> None:
        """Phase N2 — per-category technical evidence rows."""
        from src.opportunity.research_board_export import (
            TECHNICAL_EVIDENCE_EXPORT_COLUMNS,
            technical_evidence_rows_from_records,
        )

        ws = wb.create_sheet("Technical Evidence", 3)
        ws.sheet_properties.tabColor = "2E75B6"
        headers = list(TECHNICAL_EVIDENCE_EXPORT_COLUMNS)
        ws.append(headers)
        for h in ws[1]:
            self._style_header(h, "2E75B6")

        for row in technical_evidence_rows_from_records(records):
            ws.append([row.get(col, "") for col in headers])

        for col_idx, width in enumerate([10, 28, 8, 8, 52, 12, 32], start=1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width

        for i in range(2, ws.max_row + 1):
            for cell in ws[i]:
                self._style_data_cell(cell, i % 2 == 0)

    def send_email_report(self, filepath: str, recipient: str, smtp_host: str = "smtp.gmail.com",
                          smtp_port: int = 587, username: str = "", password: str = "") -> bool:
        """
        Send the generated Excel report via email using smtplib.
        Credentials should be passed or set via environment variables:
        SMTP_USERNAME and SMTP_PASSWORD.
        """
        import smtplib
        from email.mime.multipart import MIMEMultipart
        from email.mime.base import MIMEBase
        from email.mime.text import MIMEText
        from email import encoders

        user = username or os.getenv("SMTP_USERNAME", "")
        pwd = password or os.getenv("SMTP_PASSWORD", "")

        if not user or not pwd:
            print("⚠️  SMTP credentials not configured. Set SMTP_USERNAME and SMTP_PASSWORD.")
            return False

        msg = MIMEMultipart()
        msg['From'] = user
        msg['To'] = recipient
        msg['Subject'] = f"{ENGINE_NAME} Dashboard — {datetime.now().strftime('%Y-%m-%d %H:%M')}"

        body = (
            f"Attached is the latest {ENGINE_NAME} dashboard.\n\n"
            "Sheets included:\n"
            "- Executive Summary, Active Setups, Holdings Health\n"
            "- Technical Deep Dive, Impact Matrix, Pattern Analysis\n"
            "- Macro Dashboard, Trade Journal, Daily Checklist, Risk Management\n"
            "- Weekly Summary, Model Performance, Data Source Health\n\n"
            f"Generated automatically by {ENGINE_NAME}"
        )
        msg.attach(MIMEText(body, 'plain'))

        try:
            with open(filepath, "rb") as f:
                part = MIMEBase("application", "octet-stream")
                part.set_payload(f.read())
            encoders.encode_base64(part)
            part.add_header("Content-Disposition", f'attachment; filename="{os.path.basename(filepath)}"')
            msg.attach(part)

            server = smtplib.SMTP(smtp_host, smtp_port)
            server.starttls()
            server.login(user, pwd)
            server.send_message(msg)
            server.quit()
            print(f"📧 Report emailed to {recipient}")
            return True
        except Exception as e:
            print(f"❌ Email failed: {e}")
            return False
