import pandas as pd
import numpy as np
from dataclasses import dataclass
from typing import Optional

from src.data_fetchers.price_verification import resolve_current_price


@dataclass
class IndicatorSnapshot:
    ticker: str
    timeframe: str
    price: float
    ema_20: float
    ema_50: float
    ema_200: float
    rsi: float
    rsi_divergence: str  # "bullish", "bearish", "none"
    macd: float
    macd_signal: float
    macd_hist: float
    vwap: float
    atr: float
    bollinger_pct: float  # % position within bands
    stoch_k: float
    stoch_d: float
    obv: float
    obv_trend: str  # "rising", "falling", "flat"
    ichimoku_cloud: str  # "above_cloud", "below_cloud", "in_cloud"
    fib_38_2: float
    fib_50: float
    fib_61_8: float
    pivot_s1: float
    pivot_r1: float
    keltner_upper: float
    keltner_lower: float
    trend: str  # "strong_bullish", "bullish", "neutral", "bearish", "strong_bearish"
    trend_strength: float  # 0-1
    volume_regime: str  # "high", "normal", "low"
    support: float
    resistance: float
    date: str


class IndicatorEngine:
    def calculate(self, df: pd.DataFrame, ticker: str, tf: str = "1D") -> IndicatorSnapshot:
        if df.empty or len(df) < 50:
            # Return default snapshot for insufficient data
            return self._default_snapshot(ticker, tf)

        close = df["Close"].values
        high = df["High"].values
        low = df["Low"].values
        volume = df["Volume"].values if "Volume" in df.columns else np.ones(len(close))

        price, _ = resolve_current_price(df)
        if price is None:
            price = float(close[-1])
        date = str(df.index[-1])[:10]

        # EMAs
        ema_20 = self._ema(close, 20)[-1]
        ema_50 = self._ema(close, 50)[-1]
        ema_200 = self._ema(close, 200)[-1] if len(close) >= 200 else ema_50

        # RSI
        rsi = self._rsi(close, 14)[-1]
        rsi_div = self._rsi_divergence(close, self._rsi(close, 14))

        # MACD
        macd, signal, hist = self._macd(close)
        macd_val = float(macd[-1])
        signal_val = float(signal[-1])
        hist_val = float(hist[-1])

        # VWAP
        vwap = self._vwap(df)

        # ATR
        atr = self._atr(high, low, close, 14)[-1]

        # Bollinger Bands % position
        bb_pct = self._bollinger_pct(close, 20, 2)

        # Stochastic
        stoch_k, stoch_d = self._stochastic(high, low, close, 14, 3)

        # OBV
        obv_val, obv_trend = self._obv(close, volume)

        # Ichimoku
        ichi = self._ichimoku(high, low, close)

        # Fibonacci (from 20-period high/low)
        fib_38, fib_50, fib_61 = self._fibonacci(close)

        # Pivot Points (using last candle)
        pivot_s1, pivot_r1 = self._pivot_points(high[-1], low[-1], close[-1])

        # Keltner Channels
        kelt_upper, kelt_lower = self._keltner(high, low, close, 20, 2)

        # Trend determination
        trend, trend_str = self._trend(close, ema_20, ema_50, ema_200, macd_val, hist_val)

        # Volume regime
        vol_regime = self._volume_regime(volume)

        # Support/Resistance
        support, resistance = self._support_resistance(close, low, high)

        return IndicatorSnapshot(
            ticker=ticker, timeframe=tf, price=price,
            ema_20=round(ema_20, 2), ema_50=round(ema_50, 2), ema_200=round(ema_200, 2),
            rsi=round(rsi, 1), rsi_divergence=rsi_div,
            macd=round(macd_val, 3), macd_signal=round(signal_val, 3), macd_hist=round(hist_val, 3),
            vwap=round(vwap, 2), atr=round(atr, 2),
            bollinger_pct=round(bb_pct, 2),
            stoch_k=round(stoch_k, 1), stoch_d=round(stoch_d, 1),
            obv=round(obv_val, 0), obv_trend=obv_trend,
            ichimoku_cloud=ichi,
            fib_38_2=round(fib_38, 2), fib_50=round(fib_50, 2), fib_61_8=round(fib_61, 2),
            pivot_s1=round(pivot_s1, 2), pivot_r1=round(pivot_r1, 2),
            keltner_upper=round(kelt_upper, 2), keltner_lower=round(kelt_lower, 2),
            trend=trend, trend_strength=round(trend_str, 2),
            volume_regime=vol_regime,
            support=round(support, 2), resistance=round(resistance, 2),
            date=date
        )

    def _default_snapshot(self, ticker: str, tf: str) -> IndicatorSnapshot:
        return IndicatorSnapshot(
            ticker=ticker, timeframe=tf, price=0, ema_20=0, ema_50=0, ema_200=0,
            rsi=50, rsi_divergence="none", macd=0, macd_signal=0, macd_hist=0,
            vwap=0, atr=0, bollinger_pct=0.5, stoch_k=50, stoch_d=50,
            obv=0, obv_trend="flat", ichimoku_cloud="in_cloud",
            fib_38_2=0, fib_50=0, fib_61_8=0, pivot_s1=0, pivot_r1=0,
            keltner_upper=0, keltner_lower=0, trend="neutral", trend_strength=0.5,
            volume_regime="normal", support=0, resistance=0, date="N/A"
        )

    def _ema(self, data: np.ndarray, period: int) -> np.ndarray:
        alpha = 2 / (period + 1)
        ema = np.zeros_like(data)
        ema[0] = data[0]
        for i in range(1, len(data)):
            ema[i] = alpha * data[i] + (1 - alpha) * ema[i-1]
        return ema

    def _rsi(self, data: np.ndarray, period: int = 14) -> np.ndarray:
        delta = np.diff(data)
        gain = np.where(delta > 0, delta, 0)
        loss = np.where(delta < 0, -delta, 0)
        avg_gain = np.convolve(gain, np.ones(period)/period, mode='valid')
        avg_loss = np.convolve(loss, np.ones(period)/period, mode='valid')
        rs = avg_gain / (avg_loss + 1e-10)
        rsi = 100 - (100 / (1 + rs))
        # Pad to match original length
        padding = np.full(period, 50.0)
        return np.concatenate([padding, rsi])

    def _rsi_divergence(self, price: np.ndarray, rsi: np.ndarray) -> str:
        if len(price) < 20 or len(rsi) < 20:
            return "none"
        p_lows = price[-20:]
        r_lows = rsi[-20:]
        if price[-1] < np.min(p_lows[:-1]) and rsi[-1] > np.min(r_lows[:-1]):
            return "bullish"
        if price[-1] > np.max(p_lows[:-1]) and rsi[-1] < np.max(r_lows[:-1]):
            return "bearish"
        return "none"

    def _macd(self, data: np.ndarray, fast: int = 12, slow: int = 26, signal: int = 9):
        ema_fast = self._ema(data, fast)
        ema_slow = self._ema(data, slow)
        macd_line = ema_fast - ema_slow
        signal_line = self._ema(macd_line, signal)
        hist = macd_line - signal_line
        return macd_line, signal_line, hist

    def _vwap(self, df: pd.DataFrame) -> float:
        if "Volume" not in df.columns:
            return float(df["Close"].iloc[-1])
        tp = (df["High"] + df["Low"] + df["Close"]) / 3
        vwap = (tp * df["Volume"]).cumsum() / df["Volume"].cumsum()
        return float(vwap.iloc[-1])

    def _atr(self, high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> np.ndarray:
        tr1 = high[1:] - low[1:]
        tr2 = np.abs(high[1:] - close[:-1])
        tr3 = np.abs(low[1:] - close[:-1])
        tr = np.maximum(np.maximum(tr1, tr2), tr3)
        atr = np.convolve(tr, np.ones(period)/period, mode='valid')
        padding = np.full(period, np.mean(tr))
        return np.concatenate([padding, atr])

    def _bollinger_pct(self, data: np.ndarray, period: int = 20, std: int = 2) -> float:
        if len(data) < period:
            return 0.5
        sma = np.mean(data[-period:])
        std_dev = np.std(data[-period:])
        upper = sma + std * std_dev
        lower = sma - std * std_dev
        if upper == lower:
            return 0.5
        return (data[-1] - lower) / (upper - lower)

    def _stochastic(self, high: np.ndarray, low: np.ndarray, close: np.ndarray, k_period: int = 14, d_period: int = 3):
        if len(close) < k_period:
            return 50.0, 50.0
        lowest_low = np.array([np.min(low[max(0, i-k_period+1):i+1]) for i in range(len(low))])
        highest_high = np.array([np.max(high[max(0, i-k_period+1):i+1]) for i in range(len(high))])
        range_val = highest_high - lowest_low
        range_val = np.where(range_val == 0, 1, range_val)
        k = 100 * (close - lowest_low) / range_val
        k_smooth = np.convolve(k, np.ones(d_period)/d_period, mode='valid')
        d = np.convolve(k_smooth, np.ones(d_period)/d_period, mode='valid')
        # Pad
        k_pad = np.full(k_period + d_period - 1, 50.0)
        d_pad = np.full(k_period + 2*d_period - 2, 50.0)
        k_full = np.concatenate([k_pad, k_smooth])
        d_full = np.concatenate([d_pad, d])
        return float(k_full[-1]), float(d_full[-1])

    def _obv(self, close: np.ndarray, volume: np.ndarray):
        obv = np.zeros_like(close)
        obv[0] = volume[0]
        for i in range(1, len(close)):
            if close[i] > close[i-1]:
                obv[i] = obv[i-1] + volume[i]
            elif close[i] < close[i-1]:
                obv[i] = obv[i-1] - volume[i]
            else:
                obv[i] = obv[i-1]
        # Trend
        if len(obv) >= 20:
            slope = (obv[-1] - obv[-20]) / 20
            if slope > obv[-1] * 0.001:
                trend = "rising"
            elif slope < -obv[-1] * 0.001:
                trend = "falling"
            else:
                trend = "flat"
        else:
            trend = "flat"
        return float(obv[-1]), trend

    def _ichimoku(self, high: np.ndarray, low: np.ndarray, close: np.ndarray):
        if len(close) < 52:
            return "in_cloud"
        tenkan = (np.max(high[-9:]) + np.min(low[-9:])) / 2
        kijun = (np.max(high[-26:]) + np.min(low[-26:])) / 2
        senkou_a = (tenkan + kijun) / 2
        senkou_b = (np.max(high[-52:]) + np.min(low[-52:])) / 2
        price = close[-1]
        cloud_top = max(senkou_a, senkou_b)
        cloud_bottom = min(senkou_a, senkou_b)
        if price > cloud_top:
            return "above_cloud_bullish"
        elif price < cloud_bottom:
            return "below_cloud_bearish"
        else:
            return "in_cloud"

    def _fibonacci(self, close: np.ndarray):
        if len(close) < 20:
            return 0, 0, 0
        high_20 = np.max(close[-20:])
        low_20 = np.min(close[-20:])
        diff = high_20 - low_20
        return low_20 + 0.382*diff, low_20 + 0.5*diff, low_20 + 0.618*diff

    def _pivot_points(self, high: float, low: float, close: float):
        pivot = (high + low + close) / 3
        s1 = (2 * pivot) - high
        r1 = (2 * pivot) - low
        return s1, r1

    def _keltner(self, high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 20, mult: int = 2):
        if len(close) < period:
            return close[-1], close[-1]
        ema = self._ema(close, period)[-1]
        atr = self._atr(high, low, close, period)[-1]
        return ema + mult * atr, ema - mult * atr

    def _trend(self, close: np.ndarray, ema20: float, ema50: float, ema200: float, macd: float, macd_hist: float):
        score = 0
        if close[-1] > ema20: score += 1
        if ema20 > ema50: score += 1
        if close[-1] > ema50: score += 1
        if ema50 > ema200: score += 1
        if close[-1] > ema200: score += 1
        if macd > 0: score += 1
        if macd_hist > 0: score += 1

        if score >= 6:
            return "strong_bullish", 0.9
        elif score >= 5:
            return "bullish", 0.75
        elif score >= 4:
            return "bullish", 0.6
        elif score <= 1:
            return "strong_bearish", 0.9
        elif score <= 2:
            return "bearish", 0.75
        elif score <= 3:
            return "bearish", 0.6
        else:
            return "neutral", 0.5

    def _volume_regime(self, volume: np.ndarray):
        if len(volume) < 20:
            return "normal"
        avg_vol = np.mean(volume[-20:])
        today_vol = volume[-1]
        if today_vol > avg_vol * 1.5:
            return "high"
        elif today_vol < avg_vol * 0.5:
            return "low"
        return "normal"

    def _support_resistance(self, close: np.ndarray, low: np.ndarray, high: np.ndarray):
        if len(close) < 20:
            return close[-1] * 0.95, close[-1] * 1.05
        support = np.min(low[-20:])
        resistance = np.max(high[-20:])
        return support, resistance