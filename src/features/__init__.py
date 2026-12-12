"""
Feature engineering: indicators, structure, sentiment, macro (canonical path).

Legacy implementations remain under ``src.processors`` for compatibility.
"""

from src.processors.indicators import IndicatorEngine, IndicatorSnapshot
from src.processors.patterns import PatternEngine, PatternMatch
from src.processors.macro_analyzer import MacroAnalyzer
from src.processors.sentiment_analyzer import SentimentAnalyzer
from src.processors.fvg_analyzer import FVGAnalyzer, FairValueGap
from src.processors.htf_structure import HTFStructureAnalyzer, HTFStructure
from src.processors.options_analyzer import OptionsAnalyzer
from src.processors.price_sanity import (
    PriceGateResult,
    validate_ticker_price,
    invalidation_distance_pct,
    apply_price_gate_to_record,
)
from src.processors.trade_levels import select_trade_levels, LevelSelection

__all__ = [
    "IndicatorEngine",
    "IndicatorSnapshot",
    "PatternEngine",
    "PatternMatch",
    "MacroAnalyzer",
    "SentimentAnalyzer",
    "FVGAnalyzer",
    "FairValueGap",
    "HTFStructureAnalyzer",
    "HTFStructure",
    "OptionsAnalyzer",
    "PriceGateResult",
    "validate_ticker_price",
    "invalidation_distance_pct",
    "apply_price_gate_to_record",
    "select_trade_levels",
    "LevelSelection",
]
