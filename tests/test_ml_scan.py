"""Tests for Phase 5 — ML demoted to optional research."""

import os
import sys
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.ml.scan_helpers import OptionalMLResearch, is_ml_scan_enabled
from src.daily_scan import DailyScanner


class TestMLScanFlag:
    def test_disabled_by_default(self, monkeypatch):
        monkeypatch.delenv("ENABLE_ML_SCAN", raising=False)
        # Re-import flag after env change
        import importlib
        import src.config.settings as cfg

        importlib.reload(cfg)
        import src.ml.scan_helpers as sh

        importlib.reload(sh)
        assert sh.is_ml_scan_enabled() is False

    def test_enabled_when_env_set(self, monkeypatch):
        monkeypatch.setenv("ENABLE_ML_SCAN", "1")
        import importlib
        import src.config.settings as cfg

        importlib.reload(cfg)
        import src.ml.scan_helpers as sh

        importlib.reload(sh)
        assert sh.is_ml_scan_enabled() is True


class TestOptionalMLResearch:
    def test_disabled_returns_neutral_without_train(self, monkeypatch):
        monkeypatch.setenv("ENABLE_ML_SCAN", "0")
        import importlib
        import src.config.settings as cfg
        import src.ml.scan_helpers as sh

        importlib.reload(cfg)
        importlib.reload(sh)

        helper = sh.OptionalMLResearch()
        df = pd.DataFrame({"Close": [1, 2, 3]})
        with patch.object(sh.MLPredictor, "train") as mock_train:
            result = helper.predict_research("SOXL", df)
        mock_train.assert_not_called()
        assert result["enabled"] is False
        assert result["prediction"] == "neutral"

    def test_enabled_predict_only_no_train(self, monkeypatch):
        monkeypatch.setenv("ENABLE_ML_SCAN", "1")
        import importlib
        import src.config.settings as cfg
        import src.ml.scan_helpers as sh

        importlib.reload(cfg)
        importlib.reload(sh)

        helper = sh.OptionalMLResearch()
        mock_predictor = MagicMock()
        mock_predictor.predict.return_value = {
            "prediction": "up",
            "up_probability": 0.65,
            "confidence": 0.7,
            "model_trained": True,
        }
        helper._predictor = mock_predictor
        helper._load_attempted = True

        df = pd.DataFrame({"Close": [1, 2, 3]})
        with patch.object(sh.MLPredictor, "train") as mock_train:
            result = helper.predict_research("SOXL", df)
        mock_train.assert_not_called()
        mock_predictor.predict.assert_called_once()
        assert result["model_trained"] is True
        assert result["prediction"] == "up"
        assert "research" in result["note"].lower()


class TestDailyScannerML:
    def test_scanner_uses_optional_ml_research_not_predictor(self):
        scanner = DailyScanner(tickers=["SOXL"], mode="test")
        assert isinstance(scanner.ml_research, OptionalMLResearch)
        assert not hasattr(scanner, "ml_predictor")
