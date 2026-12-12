"""
Optional ML research helpers for daily scans (Phase 5).

ML is OFF by default. When enabled via ENABLE_ML_SCAN=1:
- Uses the production model from model_registry (predict-only)
- Never retrains during scan loops
- Output is research annotation only — does not affect rules grades
"""

from __future__ import annotations

from typing import Dict, Optional

import pandas as pd

from src.config.settings import ENABLE_ML_SCAN
from src.ml import model_registry
from src.ml.predictor import MLPredictor


def is_ml_scan_enabled() -> bool:
    return ENABLE_ML_SCAN


class OptionalMLResearch:
    """Lazy-loaded production model for optional scan annotations."""

    def __init__(self):
        self._predictor: Optional[MLPredictor] = None
        self._load_attempted = False
        self._model_path: Optional[str] = None

    @property
    def available(self) -> bool:
        return self._predictor is not None

    @property
    def model_path(self) -> Optional[str]:
        return self._model_path

    def _ensure_loaded(self) -> None:
        if self._load_attempted:
            return
        self._load_attempted = True
        path = model_registry.get_production_model_path()
        if not path:
            return
        try:
            self._predictor = MLPredictor.load(path)
            self._model_path = path
        except Exception:
            self._predictor = None

    def predict_research(self, ticker: str, df: pd.DataFrame) -> Dict:
        """
        Return ML direction research for a ticker.

        Never trains. Returns neutral placeholder when ML disabled or unavailable.
        """
        if not is_ml_scan_enabled():
            return {
                "enabled": False,
                "model_trained": False,
                "prediction": "neutral",
                "up_probability": 0.5,
                "confidence": 0.0,
                "note": "ML scan disabled (set ENABLE_ML_SCAN=1 for optional research)",
            }

        self._ensure_loaded()
        if not self._predictor:
            return {
                "enabled": True,
                "model_trained": False,
                "prediction": "neutral",
                "up_probability": 0.5,
                "confidence": 0.0,
                "note": "No production ML model — run: python main.py train",
            }

        pred = self._predictor.predict(ticker, df)
        return {
            "enabled": True,
            "model_trained": pred.get("model_trained", False),
            "prediction": pred.get("prediction", "neutral"),
            "up_probability": pred.get("up_probability", 0.5),
            "confidence": pred.get("confidence", 0.0),
            "note": "Optional research only — not used for rules grading",
            "model_path": self._model_path,
        }
