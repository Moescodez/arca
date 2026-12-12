import numpy as np
import pandas as pd
import pickle
import os
from sklearn.ensemble import RandomForestClassifier
from sklearn.preprocessing import StandardScaler
from typing import Dict
import warnings

"""
ML Prediction Engine for SOXL Holdings
Lightweight Random Forest - macOS M2 optimized
Predicts next-day price direction probability
v2.0 - Added save/load and out-of-sample Sharpe evaluation
"""
warnings.filterwarnings('ignore')


class MLPredictor:
    def __init__(self):
        self.models = {}  # One model per ticker
        self.scalers = {}
        self.min_data_points = 30

    def _create_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """Create technical features for ML from OHLCV data."""
        if df.empty or len(df) < 25:
            return pd.DataFrame()

        # Work with Series to maintain index alignment
        close = df['Close']
        high = df['High']
        low = df['Low']
        volume = df['Volume'] if 'Volume' in df.columns else pd.Series(1, index=df.index)

        features = pd.DataFrame(index=df.index)
        
        # Returns
        features['returns_1d'] = close.pct_change(1)
        features['returns_5d'] = close.pct_change(5)
        features['returns_10d'] = close.pct_change(10)
        
        # Moving averages
        sma_5 = close.rolling(5).mean()
        sma_20 = close.rolling(20).mean()
        features['sma_ratio'] = sma_5 / sma_20
        
        # Volatility
        features['volatility_5d'] = close.rolling(5).std()
        features['volatility_20d'] = close.rolling(20).std()
        
        # RSI
        delta = close.diff()
        gain = delta.where(delta > 0, 0).rolling(14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
        rs = gain / loss
        features['rsi'] = 100 - (100 / (1 + rs))
        
        # MACD
        ema_12 = close.ewm(span=12, adjust=False).mean()
        ema_26 = close.ewm(span=26, adjust=False).mean()
        features['macd'] = ema_12 - ema_26
        
        # Volume
        vol_sma = volume.rolling(20).mean()
        features['volume_ratio'] = volume / vol_sma
        
        # ATR
        tr1 = high - low
        tr2 = (high - close.shift(1)).abs()
        tr3 = (low - close.shift(1)).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        features['atr'] = tr.rolling(14).mean()
        
        # Price position in range
        roll_high = high.rolling(20).max()
        roll_low = low.rolling(20).min()
        features['high_low_range'] = (close - roll_low) / (roll_high - roll_low + 1e-10)
        
        # Lag
        features['lag_1'] = close.shift(1)
        features['lag_5'] = close.shift(5)
        
        # Target
        features['target'] = (close.shift(-1) > close).astype(int)
        
        # Drop NaN rows
        features = features.dropna()
        
        return features

    def train(self, ticker: str, df: pd.DataFrame) -> bool:
        """Train model for a specific ticker."""
        features = self._create_features(df)
        
        if len(features) < self.min_data_points:
            print(f"   ⚠️  Insufficient data for {ticker} ({len(features)} rows, need {self.min_data_points})")
            return False
        
        X = features.drop('target', axis=1).values
        y = features['target'].values
        
        # Use last 20% for validation
        split_idx = int(len(X) * 0.8)
        X_train, X_val = X[:split_idx], X[split_idx:]
        y_train, y_val = y[:split_idx], y[split_idx:]
        
        # Scale
        scaler = StandardScaler()
        X_train_scaled = scaler.fit_transform(X_train)
        X_val_scaled = scaler.transform(X_val)
        
        # Train
        model = RandomForestClassifier(
            n_estimators=50,
            max_depth=10,
            min_samples_split=5,
            random_state=42,
            n_jobs=2
        )
        
        model.fit(X_train_scaled, y_train)
        val_accuracy = model.score(X_val_scaled, y_val)
        
        self.models[ticker] = model
        self.scalers[ticker] = scaler
        
        print(f"   🤖 ML trained: {val_accuracy:.1%} accuracy")
        return True

    def predict(self, ticker: str, df: pd.DataFrame) -> Dict[str, float | str | bool]:
        """Predict next-day direction."""
        if ticker not in self.models:
            return {'prediction': 'neutral', 'up_probability': 0.5, 'confidence': 0.0, 'model_trained': False}
        
        features = self._create_features(df)
        if features.empty:
            return {'prediction': 'neutral', 'up_probability': 0.5, 'confidence': 0.0, 'model_trained': True}
        
        latest = features.drop('target', axis=1).iloc[-1:].values
        latest_scaled = self.scalers[ticker].transform(latest)
        
        proba = self.models[ticker].predict_proba(latest_scaled)[0]
        up_prob = float(proba[1])
        
        if up_prob > 0.6:
            prediction, confidence = 'up', float((up_prob - 0.5) * 2)
        elif up_prob < 0.4:
            prediction, confidence = 'down', float((0.5 - up_prob) * 2)
        else:
            prediction, confidence = 'neutral', 0.0
        
        return {
            'prediction': prediction,
            'up_probability': round(float(up_prob), 3),
            'confidence': round(float(confidence), 3),
            'model_trained': True
        }

    def batch_predict(self, ticker_data: Dict[str, pd.DataFrame]) -> Dict[str, Dict]:
        """Train and predict for multiple tickers."""
        results = {}
        for ticker, df in ticker_data.items():
            trained = self.train(ticker, df)
            results[ticker] = self.predict(ticker, df) if trained else {
                'prediction': 'neutral', 'up_probability': 0.5, 'confidence': 0.0, 'model_trained': False
            }
        return results

    def save(self, path: str):
        """Serialize the entire predictor to disk."""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump({"models": self.models, "scalers": self.scalers}, f)
        print(f"   💾 Model saved to {path}")

    @classmethod
    def load(cls, path: str) -> "MLPredictor":
        """Load a serialized predictor from disk."""
        predictor = cls()
        with open(path, "rb") as f:
            data = pickle.load(f)
        predictor.models = data.get("models", {})
        predictor.scalers = data.get("scalers", {})
        print(f"   📂 Model loaded from {path} ({len(predictor.models)} tickers)")
        return predictor

    def evaluate_30day_sharpe(self, ticker_data: Dict[str, pd.DataFrame]) -> Dict:
        """
        Evaluate model on last 30 days of each ticker (out-of-sample).
        Simulates next-day directional trades and returns Sharpe-like metric.
        """
        all_returns = []
        correct = 0
        total = 0

        for ticker, df in ticker_data.items():
            if len(df) < 35:
                continue
            # Train on all but last 30 days
            train_df = df.iloc[:-30]
            test_df = df.iloc[-30:]
            trained = self.train(ticker, train_df)
            if not trained:
                continue

            for i in range(1, len(test_df)):
                mini_df = pd.concat([train_df.iloc[-20:], test_df.iloc[:i]])
                pred = self.predict(ticker, mini_df)
                actual_up = test_df['Close'].iloc[i] > test_df['Close'].iloc[i - 1]
                predicted_up = pred['prediction'] == 'up'
                predicted_down = pred['prediction'] == 'down'

                if pred['prediction'] != 'neutral':
                    total += 1
                    if (predicted_up and actual_up) or (predicted_down and not actual_up):
                        correct += 1
                    # Simulate daily return from prediction
                    daily_ret = (test_df['Close'].iloc[i] - test_df['Close'].iloc[i - 1]) / test_df['Close'].iloc[i - 1]
                    if predicted_down:
                        daily_ret = -daily_ret
                    if predicted_up or predicted_down:
                        all_returns.append(daily_ret)

        accuracy = correct / total if total > 0 else 0.0
        if not all_returns or np.std(all_returns) == 0:
            sharpe = 0.0
        else:
            sharpe = round((np.mean(all_returns) / np.std(all_returns)) * np.sqrt(252), 2)

        return {
            "sharpe": sharpe,
            "accuracy": round(accuracy, 3),
            "trades_simulated": len(all_returns),
        }
