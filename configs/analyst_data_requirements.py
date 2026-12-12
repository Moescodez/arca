"""
DATAEDGE1 — Analyst desk data requirement map.

Defines what each desk needs, preferred sources, and missing-data behavior.
Research-only — never fabricates data.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Tuple

MISSING_BEHAVIORS = ("FAIL", "WARNING", "LOW_CONFIDENCE", "OPTIONAL")


@dataclass(frozen=True)
class FieldRequirement:
    field_name: str
    analyst_desk: str
    required_for_grade: bool
    required_for_high_conviction: bool
    preferred_source: str
    backup_sources: Tuple[str, ...]
    stale_after_days: int
    missing_behavior: str
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _req(
    field_name: str,
    desk: str,
    *,
    grade: bool = True,
    hc: bool = False,
    preferred: str,
    backups: Tuple[str, ...] = (),
    stale: int = 7,
    missing: str = "WARNING",
    notes: str = "",
) -> FieldRequirement:
    return FieldRequirement(
        field_name=field_name,
        analyst_desk=desk,
        required_for_grade=grade,
        required_for_high_conviction=hc,
        preferred_source=preferred,
        backup_sources=backups,
        stale_after_days=stale,
        missing_behavior=missing,
        notes=notes,
    )


FUNDAMENTALS_REQUIREMENTS: Tuple[FieldRequirement, ...] = (
    _req("revenue", "fundamentals", preferred="yahoo_finance", backups=("alpha_vantage", "sec_edgar"), hc=True),
    _req("revenue_growth", "fundamentals", preferred="yahoo_finance", backups=("alpha_vantage",), hc=True),
    _req("eps", "fundamentals", preferred="yahoo_finance", backups=("alpha_vantage", "finnhub"), hc=True),
    _req("net_income", "fundamentals", preferred="yahoo_finance", backups=("alpha_vantage",)),
    _req("gross_margin", "fundamentals", preferred="yahoo_finance", backups=("alpha_vantage",)),
    _req("operating_margin", "fundamentals", preferred="yahoo_finance", backups=("alpha_vantage",)),
    _req("net_margin", "fundamentals", preferred="yahoo_finance", backups=("alpha_vantage",)),
    _req("free_cash_flow", "fundamentals", preferred="yahoo_finance", backups=("alpha_vantage", "sec_edgar"), hc=True),
    _req("cash", "fundamentals", preferred="yahoo_finance", backups=("sec_edgar",)),
    _req("debt", "fundamentals", preferred="yahoo_finance", backups=("sec_edgar",)),
    _req("debt_to_equity", "fundamentals", preferred="yahoo_finance", backups=("alpha_vantage",)),
    _req("valuation_ratios", "fundamentals", preferred="yahoo_finance", backups=("alpha_vantage",)),
    _req("trailing_pe", "fundamentals", grade=False, preferred="yahoo_finance", backups=("alpha_vantage",), missing="OPTIONAL"),
    _req("forward_pe", "fundamentals", grade=False, preferred="yahoo_finance", missing="OPTIONAL"),
    _req("price_to_sales", "fundamentals", grade=False, preferred="yahoo_finance", missing="OPTIONAL"),
    _req("market_cap", "fundamentals", preferred="yahoo_finance", backups=("polygon",)),
    _req("sector", "fundamentals", preferred="yahoo_finance", backups=("finnhub",)),
    _req("industry", "fundamentals", preferred="yahoo_finance", missing="OPTIONAL"),
    _req("business_description", "fundamentals", grade=False, preferred="sec_edgar", backups=("yahoo_finance",), missing="OPTIONAL"),
    _req("earnings_date", "fundamentals", preferred="finnhub", backups=("yahoo_finance",), hc=True),
    _req("earnings_beat_miss", "fundamentals", grade=False, preferred="finnhub", missing="OPTIONAL"),
    _req("guidance_catalyst_notes", "fundamentals", grade=False, preferred="manual_quartr_notes", backups=("manual_notion_notes",), missing="OPTIONAL"),
    _req("risk_flags", "fundamentals", preferred="sec_edgar", backups=("yahoo_finance", "newsapi")),
)

TECHNICAL_REQUIREMENTS: Tuple[FieldRequirement, ...] = (
    _req("ohlcv_history", "technical", preferred="local_ohlcv_cache", backups=("polygon", "yahoo_finance"), hc=True, stale=7),
    _req("current_price", "technical", preferred="polygon", backups=("yahoo_finance", "alpha_vantage"), hc=True),
    _req("ema_20", "technical", preferred="local_ohlcv_cache", backups=("yahoo_finance",)),
    _req("ema_50", "technical", preferred="local_ohlcv_cache", backups=("yahoo_finance",)),
    _req("ema_200", "technical", preferred="local_ohlcv_cache", backups=("yahoo_finance",), hc=True),
    _req("rsi", "technical", preferred="local_ohlcv_cache", backups=("yahoo_finance",)),
    _req("atr", "technical", preferred="local_ohlcv_cache", backups=("yahoo_finance",)),
    _req("volume_trend", "technical", preferred="local_ohlcv_cache", backups=("yahoo_finance",), hc=True),
    _req("support_levels", "technical", preferred="local_ohlcv_cache", backups=("yahoo_finance",), hc=True),
    _req("resistance_levels", "technical", preferred="local_ohlcv_cache", backups=("yahoo_finance",), hc=True),
    _req("trend_structure", "technical", preferred="local_ohlcv_cache", backups=("yahoo_finance",), hc=True),
    _req("market_phase", "technical", preferred="local_ohlcv_cache", backups=("yahoo_finance",)),
    _req("price_action", "technical", preferred="local_ohlcv_cache", backups=("yahoo_finance",)),
    _req("detected_patterns", "technical", preferred="pattern_engine", backups=("local_pattern_accuracy",), missing="OPTIONAL"),
    _req("pattern_quality", "technical", preferred="pattern_engine", backups=("local_pattern_accuracy",), missing="OPTIONAL"),
    _req("invalidation_level", "technical", preferred="risk_plan", backups=("local_ohlcv_cache",), hc=True),
    _req("target_level", "technical", preferred="risk_plan", backups=("local_ohlcv_cache",), hc=True),
    _req("risk_reward", "technical", preferred="risk_plan", backups=(), hc=True),
    _req("timeframe_alignment", "technical", preferred="local_ohlcv_cache", backups=("yahoo_finance",)),
    _req("benchmark_spy_qqq", "technical", grade=False, preferred="local_ohlcv_cache", backups=("yahoo_finance",), missing="OPTIONAL"),
    _req("sector_etf_context", "technical", grade=False, preferred="local_ohlcv_cache", missing="OPTIONAL"),
    _req("data_quality", "technical", preferred="local_ohlcv_cache", backups=("yahoo_finance",), hc=True),
)

PATTERN_BACKTEST_REQUIREMENTS: Tuple[FieldRequirement, ...] = (
    _req("detected_pattern", "backtest", preferred="pattern_engine", missing="OPTIONAL"),
    _req("primary_pattern", "backtest", preferred="pattern_engine", missing="OPTIONAL"),
    _req("pattern_direction", "backtest", preferred="pattern_engine", missing="OPTIONAL"),
    _req("pattern_quality", "backtest", preferred="pattern_engine", missing="OPTIONAL"),
    _req("pattern_target", "backtest", grade=False, preferred="risk_plan", missing="OPTIONAL"),
    _req("invalidation", "backtest", preferred="risk_plan", hc=True),
    _req("historical_sample_size", "backtest", preferred="local_pattern_accuracy", backups=("local_backtest_reports",), hc=True),
    _req("historical_win_rate", "backtest", preferred="local_pattern_accuracy", backups=("local_backtest_reports",)),
    _req("avg_forward_return", "backtest", preferred="local_pattern_accuracy", backups=("local_backtest_reports",)),
    _req("false_breakout_rate", "backtest", preferred="local_pattern_accuracy", backups=("local_backtest_reports",)),
    _req("avg_realized_rr", "backtest", preferred="local_pattern_accuracy", backups=("local_backtest_reports",)),
    _req("pattern_dependability_label", "backtest", preferred="local_pattern_accuracy", hc=True),
    _req("pattern_warning", "backtest", preferred="local_pattern_accuracy", missing="OPTIONAL"),
)

CATALYST_REQUIREMENTS: Tuple[FieldRequirement, ...] = (
    _req("latest_news", "catalyst_quartr", preferred="newsapi", backups=("finnhub",), missing="OPTIONAL"),
    _req("earnings_calendar", "catalyst_quartr", preferred="finnhub", backups=("yahoo_finance",), hc=True),
    _req("sec_filing_summaries", "catalyst_quartr", preferred="sec_edgar", missing="OPTIONAL"),
    _req("analyst_rating_changes", "catalyst_quartr", grade=False, preferred="finnhub", missing="OPTIONAL"),
    _req("company_events", "catalyst_quartr", grade=False, preferred="finnhub", missing="OPTIONAL"),
    _req("macro_sector_catalyst", "catalyst_quartr", grade=False, preferred="newsapi", missing="OPTIONAL"),
    _req("manual_quartr_notes", "catalyst_quartr", grade=False, preferred="manual_quartr_notes", missing="OPTIONAL"),
    _req("manual_notion_notes", "catalyst_quartr", grade=False, preferred="manual_notion_notes", missing="OPTIONAL"),
)

OPTIONS_REQUIREMENTS: Tuple[FieldRequirement, ...] = (
    _req("options_chain", "options", preferred="yahoo_finance", backups=("polygon",), hc=True),
    _req("bid_ask_spread", "options", preferred="yahoo_finance", missing="OPTIONAL"),
    _req("volume", "options", preferred="yahoo_finance", missing="OPTIONAL"),
    _req("open_interest", "options", preferred="yahoo_finance", missing="OPTIONAL"),
    _req("implied_volatility", "options", preferred="yahoo_finance", missing="OPTIONAL"),
    _req("expiration_date", "options", grade=False, preferred="yahoo_finance", missing="OPTIONAL"),
    _req("dte", "options", grade=False, preferred="yahoo_finance", missing="OPTIONAL"),
    _req("liquidity_flags", "options", preferred="yahoo_finance", missing="OPTIONAL"),
    _req("manual_contract_checklist", "options", grade=False, preferred="manual_tradingview_notes", missing="OPTIONAL"),
)

RISK_REQUIREMENTS: Tuple[FieldRequirement, ...] = (
    _req("invalidation_distance", "risk", preferred="risk_plan", hc=True),
    _req("position_risk", "risk", preferred="risk_plan", hc=True),
    _req("volatility_atr", "risk", preferred="local_ohlcv_cache", backups=("yahoo_finance",)),
    _req("gap_risk", "risk", preferred="local_ohlcv_cache", missing="OPTIONAL"),
    _req("earnings_event_risk", "risk", preferred="finnhub", backups=("yahoo_finance",)),
    _req("data_confidence_risk", "risk", preferred="source_confidence", hc=True),
    _req("options_liquidity_risk", "risk", preferred="yahoo_finance", missing="OPTIONAL"),
    _req("daily_risk_gate_status", "risk", preferred="rules_grader", hc=True),
    _req("swing_risk_status", "risk", preferred="evidence_completeness_gate", hc=True),
)

ALL_REQUIREMENTS: Tuple[FieldRequirement, ...] = (
    FUNDAMENTALS_REQUIREMENTS
    + TECHNICAL_REQUIREMENTS
    + PATTERN_BACKTEST_REQUIREMENTS
    + CATALYST_REQUIREMENTS
    + OPTIONS_REQUIREMENTS
    + RISK_REQUIREMENTS
)

DESK_REQUIREMENTS: Dict[str, Tuple[FieldRequirement, ...]] = {
    "fundamentals": FUNDAMENTALS_REQUIREMENTS,
    "technical": TECHNICAL_REQUIREMENTS,
    "backtest": PATTERN_BACKTEST_REQUIREMENTS,
    "catalyst_quartr": CATALYST_REQUIREMENTS,
    "options": OPTIONS_REQUIREMENTS,
    "risk": RISK_REQUIREMENTS,
}


def requirements_for_desk(desk: str) -> Tuple[FieldRequirement, ...]:
    return DESK_REQUIREMENTS.get(desk, ())


def high_conviction_fields() -> List[str]:
    return [r.field_name for r in ALL_REQUIREMENTS if r.required_for_high_conviction]


def requirement_by_field(field_name: str) -> FieldRequirement | None:
    for r in ALL_REQUIREMENTS:
        if r.field_name == field_name:
            return r
    return None
