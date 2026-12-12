from dataclasses import dataclass
from typing import List, Optional, Dict
from src.processors.indicators import IndicatorSnapshot
from src.processors.patterns import PatternMatch

"""
SOXL Setup Scorer v2.1 — LEGACY (Phase 1)

Weighted indicator scoring → grades A+ / A / B / C / D.

This module is isolated under ``src/scoring/`` for Phase 2 migration.
Target behavior is defined in ``strategy/rules.md`` (A / B / C / No Trade).

Do not extend this scorer for new strategy rules — add ``src/scoring/rules_grader.py`` in Phase 2.
"""


@dataclass
class SetupScore:
    ticker: str
    name: str
    score: float
    risk_reward: float
    grade: str
    confidence: int
    entry_price: float
    stop_loss: float
    target_1: float
    target_2: float
    position_size: float
    setup_type: str
    direction: str
    timeframe: str
    catalyst: str
    catalyst_date: Optional[str]
    macro_context: str
    technical_summary: str
    pattern_list: List[str]
    risk_factors: List[str]
    holding_period: str
    win_probability: float
    expected_return: float
    sharpe_estimate: float
    max_drawdown_estimate: float
    sector_rank: int
    relative_strength: float
    volume_confirmation: bool
    notes: str
    confidence_breakdown: Dict[str, float]
    sentiment_signal: str
    trailing_stop: float
    date: str


class SOXLSetupScorer:
    """
    Complete scorer with realistic improvements:
    - Skip NVDA (backtest proven loser: -37% over 2 years)
    - Trailing stop at +10% to lock profits
    - A+ only filter for highest quality
    - Max 2 positions per scan
    """
    
    SKIP_TICKERS = ["NVDA"]
    TRAILING_ACTIVATION = 0.10
    TRAILING_DISTANCE = 0.05
    
    def should_skip(self, ticker: str) -> bool:
        return ticker in self.SKIP_TICKERS
    
    def score(self, ticker: str, indicators: IndicatorSnapshot,
              patterns: List[PatternMatch], macro_ctx: Optional[dict],
              info: Optional[dict], sentiment_data: Optional[dict] = None) -> SetupScore:

        score = 0.0
        breakdown = {}

        # 1. Trend Score (0-2.5)
        trend_scores = {
            "strong_bullish": 2.5, "bullish": 2.0,
            "neutral": 1.0, "bearish": 0.5, "strong_bearish": 0.0
        }
        trend_score = trend_scores.get(indicators.trend, 1.0)
        score += trend_score
        breakdown["Trend"] = trend_score

        # 2. RSI Score (0-1.5)
        rsi = indicators.rsi
        if 40 <= rsi <= 60:
            rsi_score = 1.5
        elif 30 <= rsi < 40 or 60 < rsi <= 70:
            rsi_score = 1.0
        elif rsi < 30:
            rsi_score = 1.2
        else:
            rsi_score = 0.5
        score += rsi_score
        breakdown["RSI"] = rsi_score

        # 3. MACD Score (0-1.5)
        macd_score = 0.5
        if indicators.macd > 0 and indicators.macd_hist > 0:
            macd_score = 1.5
        elif indicators.macd > 0:
            macd_score = 1.0
        elif indicators.macd_hist > 0:
            macd_score = 1.2
        score += macd_score
        breakdown["MACD"] = macd_score

        # 4. Pattern Score (0-2.0)
        pattern_score = 0.0
        pattern_names = []
        for p in patterns:
            if p.confidence > 0.6:
                pattern_score += p.confidence * 1.5
            else:
                pattern_score += p.confidence * 0.5
            pattern_names.append(p.pattern)
        pattern_score = min(pattern_score, 2.0)
        score += pattern_score
        breakdown["Patterns"] = pattern_score

        # 5. Volume Score (0-1.0)
        vol_score = 1.0 if indicators.volume_regime == "high" else 0.7 if indicators.volume_regime == "normal" else 0.3
        score += vol_score
        breakdown["Volume"] = vol_score

        # 6. Macro Score (0-1.0)
        macro_score = 1.0
        if macro_ctx:
            vix = macro_ctx.get("vix", 20)
            if vix > 30:
                macro_score -= 0.5
            if macro_ctx.get("risk_on_off") == "risk_on":
                macro_score += 0.2
            macro_score = max(0, min(1.0, macro_score))
        score += macro_score
        breakdown["Macro"] = macro_score

        # 7. Bollinger Score (0-0.5)
        bb = indicators.bollinger_pct
        bb_score = 0.5 if 0.3 <= bb <= 0.7 else 0.3 if 0.2 <= bb <= 0.8 else 0.1
        score += bb_score
        breakdown["Bollinger"] = bb_score

        # 8. Sentiment Score (0-1.0) — skip when news data is missing (Phase 1)
        sentiment_score = 0.0
        sentiment_signal = "neutral"
        if sentiment_data and ticker in sentiment_data:
            s = sentiment_data[ticker]
            if s.get("data_status") == "missing":
                breakdown["Sentiment"] = 0.0
            else:
                combined = s.get('combined', 0)
                sentiment_signal = s.get('signal', 'neutral')
                if combined > 0.3:
                    sentiment_score = 1.0
                elif combined > 0.1:
                    sentiment_score = 0.7
                elif combined < -0.3:
                    sentiment_score = 0.0
                elif combined < -0.1:
                    sentiment_score = 0.3
                else:
                    sentiment_score = 0.5
                score += sentiment_score
                breakdown["Sentiment"] = sentiment_score
        else:
            breakdown["Sentiment"] = 0.0

        # Grade (loaded from central config)
        from configs.settings import GRADE_THRESHOLDS as _GT
        if score >= _GT["A+"]:
            grade = "A+"
        elif score >= _GT["A"]:
            grade = "A"
        elif score >= _GT["B"]:
            grade = "B"
        elif score >= _GT["C"]:
            grade = "C"
        else:
            grade = "D"

        # Risk/Reward with trailing stop
        atr = indicators.atr
        entry = indicators.price
        if indicators.trend in ["bullish", "strong_bullish"]:
            stop = entry - (2 * atr)
            target = entry + (3 * atr)
        else:
            stop = entry + (2 * atr)
            target = entry - (3 * atr)
        
        rr = abs(target - entry) / abs(entry - stop) if abs(entry - stop) > 0 else 1.0

        # Trailing stop
        if indicators.trend in ["bullish", "strong_bullish"]:
            trailing_stop = entry * (1 + self.TRAILING_ACTIVATION - self.TRAILING_DISTANCE)
        else:
            trailing_stop = entry * (1 - self.TRAILING_ACTIVATION + self.TRAILING_DISTANCE)

        # Win probability
        win_prob = min(85, 50 + score * 3 + (1 if indicators.rsi_divergence == "bullish" else 0))

        # Expected return
        expected_ret = win_prob * rr - (100 - win_prob)

        if grade in ["A+", "A"]:
            setup_type = "optimal"
        elif grade == "B":
            setup_type = "good"
        else:
            setup_type = "marginal"

        direction = "long" if indicators.trend in ["bullish", "strong_bullish"] else "short"

        return SetupScore(
            ticker=ticker,
            name=info.get("name", ticker) if info else ticker,
            score=round(score, 1),
            risk_reward=round(rr, 2),
            grade=grade,
            confidence=win_prob,
            entry_price=round(entry, 2),
            stop_loss=round(stop, 2),
            target_1=round(target, 2),
            target_2=round(target * 1.2, 2),
            position_size=0.0,
            setup_type=setup_type,
            direction=direction,
            timeframe=indicators.timeframe,
            catalyst="",
            catalyst_date=None,
            macro_context=macro_ctx.get("context", "neutral") if macro_ctx else "neutral",
            technical_summary=f"{str(indicators.trend).replace('_', ' ').title()} | RSI {indicators.rsi} | MACD {indicators.macd}",
            pattern_list=pattern_names,
            risk_factors=["Market volatility"] if (macro_ctx and macro_ctx.get("vix", 20) > 25) else [],
            holding_period="swing_3_5",
            win_probability=round(win_prob / 100, 2),
            expected_return=round(expected_ret, 2),
            sharpe_estimate=round(expected_ret / (indicators.atr / entry * 100), 2) if indicators.atr > 0 else 0,
            max_drawdown_estimate=round(indicators.atr * 3, 2),
            sector_rank=0,
            relative_strength=0.0,
            volume_confirmation=indicators.volume_regime == "high",
            notes="",
            confidence_breakdown=breakdown,
            sentiment_signal=sentiment_signal,
            trailing_stop=round(trailing_stop, 2),
            date=indicators.date
        )