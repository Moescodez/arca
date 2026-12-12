"""Professional validation lab tests (BT1–BT8)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.backtest.validation_lab.approved_rule_dry_run import apply_approved_rule_suggestions_dry_run
from src.backtest.validation_lab.common import (
    ValidationLabConfig,
    assert_research_wording,
    compute_forward_metrics,
    edge_label,
    outlier_check,
    sample_size_label,
)
from src.backtest.validation_lab.edge_discovery import run_edge_discovery
from src.backtest.validation_lab.failure_analysis import run_failure_analysis
from src.backtest.validation_lab.research_board_backtest import (
    run_research_board_backtest,
    write_research_board_backtest_reports,
)
from src.backtest.validation_lab.rule_improvements import run_rule_improvement_suggestions
from src.backtest.validation_lab.strategy_attribution import run_strategy_attribution
from src.backtest.validation_lab.validation_dashboard import build_validation_dashboard
from src.backtest.validation_lab.walk_forward import _date_splits, run_walk_forward_validate


def _make_ohlcv(rows: int = 200, *, start: float = 100.0) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    idx = pd.date_range("2023-01-01", periods=rows, freq="D")
    close = start + np.cumsum(rng.normal(0.15, 1.0, rows))
    high = close + np.abs(rng.normal(0.5, 0.2, rows))
    low = close - np.abs(rng.normal(0.5, 0.2, rows))
    open_ = close + rng.normal(0, 0.3, rows)
    vol = rng.integers(1_000_000, 5_000_000, rows)
    return pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol},
        index=idx,
    )


class MockFetcher:
    def __init__(self, data: pd.DataFrame):
        self.data = data

    def get_data(self, ticker: str, period: str) -> pd.DataFrame:
        if ticker == "MISSING":
            return pd.DataFrame()
        return self.data.copy()


def _sample_backtest_payload() -> dict:
    return {
        "generated_at": "2026-06-04T12:00:00Z",
        "primary_horizon": 5,
        "sample_count": 40,
        "samples": [
            {
                "ticker": "AMD",
                "entry_date": "2024-06-01",
                "research_classification": "Watchlist Research Candidate",
                "setup_label": "A",
                "risk_status": "OK",
                "backtest_edge_label": "DEPENDABLE",
                "market_regime": "bullish",
                "volatility_regime": "low_volatility",
                "pattern": "Breakout",
                "return_5d": 2.5,
            },
            {
                "ticker": "NVDA",
                "entry_date": "2024-06-02",
                "research_classification": "Avoid / Poor Evidence",
                "setup_label": "C",
                "risk_status": "BAD_RISK",
                "backtest_edge_label": "AVOID",
                "market_regime": "bearish",
                "volatility_regime": "high_volatility",
                "pattern": "none",
                "return_5d": -3.0,
            },
        ]
        * 20,
    }


class TestCommon:
    def test_no_lookahead_forward_metrics(self):
        df = _make_ohlcv(100)
        entry_idx = 50
        entry_price = float(df["Close"].iloc[entry_idx])
        metrics = compute_forward_metrics(df, entry_idx, entry_price, "long", [5])
        assert metrics["return_5d"] is not None
        future_close = float(df["Close"].iloc[entry_idx + 5])
        expected = (future_close - entry_price) / entry_price * 100
        assert metrics["return_5d"] == pytest.approx(round(expected, 3))

    def test_sample_size_labels(self):
        assert sample_size_label(3) == "insufficient"
        assert sample_size_label(20) == "promising"
        assert sample_size_label(35) == "validated"

    def test_edge_label_small_sample_not_robust(self):
        assert edge_label(3) == "insufficient evidence"
        assert edge_label(10, outlier_flag=False, median_agrees=True) == "developing edge"
        assert edge_label(20, outlier_flag=False, median_agrees=True) == "developing edge"
        assert edge_label(35, outlier_flag=False, median_agrees=True) == "candidate edge"
        assert (
            edge_label(
                35,
                outlier_flag=False,
                median_agrees=True,
                net_expectancy=0.5,
                validation_evidence_passed=True,
            )
            == "validated edge"
        )

    def test_outlier_check(self):
        assert outlier_check([1.0, 1.2, 1.1, 50.0]) is True

    def test_forbidden_wording_raises(self):
        with pytest.raises(ValueError):
            assert_research_wording("This is a buy now signal")


class TestBT1Backtest:
    def test_missing_ohlcv_safe(self):
        cfg = ValidationLabConfig(tickers=["MISSING", "AMD"], period="3mo", fast=True, max_samples=5)

        from src.data.data_contracts import OHLCVFrameMeta

        def _fake_fetch(ticker, period, prefer_cache=True):
            if ticker == "MISSING":
                return pd.DataFrame(), OHLCVFrameMeta(ticker=ticker, source="empty", missing_bars=True)
            return _make_ohlcv(120), OHLCVFrameMeta(
                ticker=ticker, source="cache", cache_used=True, rows=120, confidence="High"
            )

        with patch(
            "src.backtest.validation_lab.research_board_backtest.fetch_ohlcv_multi",
            side_effect=_fake_fetch,
        ):
            payload = run_research_board_backtest(cfg)
        assert "MISSING" in payload["missing_tickers"]
        assert payload["no_lookahead"] is True

    def test_reports_created(self, tmp_path):
        payload = {
            "generated_at": "2026-06-04T12:00:00Z",
            "sample_count": 1,
            "no_lookahead": True,
            "disclaimer": "Research validation only — not profitability claims.",
            "aggregates": {
                "research_classification": [
                    {
                        "label": "Watchlist Research Candidate",
                        "count": 1,
                        "avg_return": 1.5,
                        "median_return": 1.5,
                        "win_rate": 100.0,
                        "robustness": "insufficient",
                    }
                ]
            },
            "samples": [
                {
                    "ticker": "AMD",
                    "entry_date": "2024-06-01",
                    "research_classification": "Watchlist Research Candidate",
                    "return_5d": 1.5,
                }
            ],
        }
        with patch("src.backtest.validation_lab.common.REPORTS", tmp_path):
            paths = write_research_board_backtest_reports(payload)
        assert Path(paths["json"]).exists()
        assert Path(paths["markdown"]).exists()
        md = Path(paths["markdown"]).read_text(encoding="utf-8")
        assert "buy now" not in md.lower()

    def test_classification_metrics(self):
        payload = _sample_backtest_payload()
        attr = run_strategy_attribution(payload)
        assert attr.get("sample_count") == 40
        assert attr.get("desk_contributions")


class TestBT2WalkForward:
    def test_split_windows(self):
        df = _make_ohlcv(100)
        splits = _date_splits(df)
        assert "train" in splits
        assert "validation" in splits
        assert "out_of_sample" in splits
        assert splits["train"][0] <= splits["train"][1]

    def test_insufficient_sample_warning(self):
        cfg = ValidationLabConfig(tickers=["AMD"], period="3mo", fast=True, max_samples=2)
        with patch(
            "src.backtest.validation_lab.walk_forward.YahooDataFetcher",
            return_value=MockFetcher(_make_ohlcv(120)),
        ):
            with patch(
                "src.backtest.validation_lab.walk_forward.run_research_board_backtest",
                return_value={"sample_count": 2, "aggregates": {"research_classification": []}},
            ):
                payload = run_walk_forward_validate(cfg)
        assert payload["robustness_label"] == "insufficient"
        assert payload["validation_gate"]["passed"] is False
        assert "out_of_sample_sample_floor:2<15" in payload["validation_gate"]["failure_reasons"]
        assert payload["promotion_allowed"] is False

    def test_no_future_leakage_flag(self):
        cfg = ValidationLabConfig(tickers=["AMD"], period="3mo", fast=True)
        with patch(
            "src.backtest.validation_lab.walk_forward.YahooDataFetcher",
            return_value=MockFetcher(_make_ohlcv(120)),
        ):
            with patch(
                "src.backtest.validation_lab.walk_forward.run_research_board_backtest",
                return_value={
                    "sample_count": 20,
                    "samples": [{"net_return_estimate": 1.0}] * 20,
                    "aggregates": {"research_classification": [{"avg_return": 1, "count": 20}]},
                },
            ):
                payload = run_walk_forward_validate(cfg)
        assert payload.get("no_future_leakage") is True
        assert payload["validation_gate"]["passed"] is True
        assert payload["validation_gate"]["forward_labels_non_overlapping"] is True

    def test_long_history_produces_nonempty_disjoint_folds(self):
        """A deterministic five-year-like frame must populate every fold."""
        frame = _make_ohlcv(1300)
        cfg = ValidationLabConfig(
            tickers=["AMD"],
            period="5y",
            fast=True,
            max_samples=50,
        )
        with patch(
            "src.backtest.validation_lab.walk_forward.YahooDataFetcher",
            return_value=MockFetcher(frame),
        ):
            payload = run_walk_forward_validate(cfg)

        windows = payload["windows"]
        assert all(windows[name]["sample_count"] > 0 for name in ("train", "validation", "out_of_sample"))
        assert windows["train"]["end"] < windows["validation"]["start"]
        assert windows["validation"]["end"] < windows["out_of_sample"]["start"]
        gate = payload["validation_gate"]
        assert gate["forward_labels_non_overlapping"] is True
        observed_oos = gate["observed_fold_samples"]["out_of_sample"]
        assert observed_oos > 0
        if observed_oos < 15:
            assert f"out_of_sample_sample_floor:{observed_oos}<15" in gate["failure_reasons"]
        if gate["passed"] is False:
            assert gate["failure_reasons"]
        assert payload["promotion_allowed"] is False

    def test_populated_but_losing_folds_fail_closed(self):
        cfg = ValidationLabConfig(tickers=["AMD"], period="5y", fast=True)
        result = {
            "sample_count": 20,
            "samples": [{"net_return_estimate": -0.2}] * 20,
            "aggregates": {
                "research_classification": [{"avg_return": -0.2, "count": 20}]
            },
        }
        with patch(
            "src.backtest.validation_lab.walk_forward.YahooDataFetcher",
            return_value=MockFetcher(_make_ohlcv(1300)),
        ), patch(
            "src.backtest.validation_lab.walk_forward.run_research_board_backtest",
            return_value=result,
        ):
            payload = run_walk_forward_validate(cfg)

        assert payload["validation_gate"]["passed"] is False
        assert "validation_net_return_not_positive" in payload["validation_gate"]["failure_reasons"]
        assert "out_of_sample_net_return_not_positive" in payload["validation_gate"]["failure_reasons"]
        assert payload["validation_performance"] is None
        assert payload["out_of_sample_performance"] is None
        assert payload["robustness_label"] == "insufficient"

    def test_reported_sample_count_requires_complete_costed_returns(self):
        cfg = ValidationLabConfig(tickers=["AMD"], period="5y", fast=True)
        result = {
            "sample_count": 20,
            "samples": [{"net_return_estimate": 1.0}] * 2,
            "aggregates": {
                "research_classification": [{"avg_return": 2.0, "count": 20}]
            },
        }
        with patch(
            "src.backtest.validation_lab.walk_forward.YahooDataFetcher",
            return_value=MockFetcher(_make_ohlcv(1300)),
        ), patch(
            "src.backtest.validation_lab.walk_forward.run_research_board_backtest",
            return_value=result,
        ):
            payload = run_walk_forward_validate(cfg)

        reasons = payload["validation_gate"]["failure_reasons"]
        assert "validation_costed_sample_coverage:2!=20" in reasons
        assert "out_of_sample_costed_sample_coverage:2!=20" in reasons
        assert payload["validation_gate"]["passed"] is False
        assert payload["validation_performance"] is None

    def test_nonfinite_costed_returns_fail_closed_without_serializing_nan(self):
        cfg = ValidationLabConfig(tickers=["AMD"], period="5y", fast=True)
        result = {
            "sample_count": 20,
            "samples": (
                [{"net_return_estimate": 1.0}] * 18
                + [{"net_return_estimate": float("nan")}, {"net_return_estimate": float("inf")}]
            ),
            "aggregates": {
                "research_classification": [{"avg_return": 1.0, "count": 20}]
            },
        }
        with patch(
            "src.backtest.validation_lab.walk_forward.YahooDataFetcher",
            return_value=MockFetcher(_make_ohlcv(1300)),
        ), patch(
            "src.backtest.validation_lab.walk_forward.run_research_board_backtest",
            return_value=result,
        ):
            payload = run_walk_forward_validate(cfg)

        reasons = payload["validation_gate"]["failure_reasons"]
        assert "validation_costed_return_nonfinite_or_invalid" in reasons
        assert "out_of_sample_costed_return_nonfinite_or_invalid" in reasons
        assert payload["validation_gate"]["passed"] is False
        assert "NaN" not in json.dumps(payload, allow_nan=False)

    def test_positive_mean_with_ci_crossing_zero_fails_closed(self):
        cfg = ValidationLabConfig(tickers=["AMD"], period="5y", fast=True)
        values = [1.0, -0.9] * 10
        result = {
            "sample_count": 20,
            "samples": [{"net_return_estimate": value} for value in values],
            "aggregates": {
                "research_classification": [{"avg_return": 0.05, "count": 20}]
            },
        }
        with patch(
            "src.backtest.validation_lab.walk_forward.YahooDataFetcher",
            return_value=MockFetcher(_make_ohlcv(1300)),
        ), patch(
            "src.backtest.validation_lab.walk_forward.run_research_board_backtest",
            return_value=result,
        ):
            payload = run_walk_forward_validate(cfg)

        reasons = payload["validation_gate"]["failure_reasons"]
        assert "validation_ci_lower_not_positive" in reasons
        assert "out_of_sample_ci_lower_not_positive" in reasons
        assert payload["validation_gate"]["passed"] is False
        assert payload["validation_performance"] is None
        assert payload["out_of_sample_performance"] is None

    def test_empty_fold_is_fail_closed_without_synthetic_zero_metrics(self):
        cfg = ValidationLabConfig(tickers=["AMD"], period="5y", fast=True)
        results = iter(
            [
                {"sample_count": 0, "samples": [], "aggregates": {"research_classification": []}},
                {"sample_count": 20, "samples": [], "aggregates": {"research_classification": [{"avg_return": 1.0, "count": 20}]}},
                {"sample_count": 20, "samples": [], "aggregates": {"research_classification": [{"avg_return": 1.0, "count": 20}]}},
            ]
        )
        with patch(
            "src.backtest.validation_lab.walk_forward.YahooDataFetcher",
            return_value=MockFetcher(_make_ohlcv(1300)),
        ), patch(
            "src.backtest.validation_lab.walk_forward.run_research_board_backtest",
            side_effect=lambda *args, **kwargs: next(results),
        ):
            payload = run_walk_forward_validate(cfg)

        assert payload["validation_gate"]["passed"] is False
        assert "empty_fold:train" in payload["validation_gate"]["failure_reasons"]
        assert payload["train_performance"] is None
        assert payload["oos_degradation"] is None
        assert payload["consistency_score"] is None
        assert payload["robustness_label"] == "insufficient"
        assert payload["promotion_allowed"] is False

    def test_oos_below_documented_floor_is_fail_closed(self):
        cfg = ValidationLabConfig(tickers=["AMD"], period="5y", fast=True)
        counts = iter((20, 20, 14))

        def result(*args, **kwargs):
            count = next(counts)
            return {
                "sample_count": count,
                "samples": [],
                "aggregates": {
                    "research_classification": [{"avg_return": 1.0, "count": count}]
                },
            }

        with patch(
            "src.backtest.validation_lab.walk_forward.YahooDataFetcher",
            return_value=MockFetcher(_make_ohlcv(1300)),
        ), patch(
            "src.backtest.validation_lab.walk_forward.run_research_board_backtest",
            side_effect=result,
        ):
            payload = run_walk_forward_validate(cfg)

        assert payload["validation_gate"]["passed"] is False
        assert "out_of_sample_sample_floor:14<15" in payload["validation_gate"]["failure_reasons"]
        assert payload["out_of_sample_performance"] is None
        assert payload["oos_degradation"] is None
        assert payload["robustness_label"] == "insufficient"
        assert payload["promotion_allowed"] is False


class TestBT3Attribution:
    def test_handles_missing_backtest(self):
        with patch("src.backtest.validation_lab.strategy_attribution.load_latest_backtest", return_value=None):
            payload = run_strategy_attribution()
        assert payload.get("error")

    def test_risk_gate_useful(self):
        payload = run_strategy_attribution(_sample_backtest_payload())
        rg = payload.get("risk_gate_analysis") or {}
        assert "risk_gate_useful" in rg


class TestBT4Failure:
    def test_failure_causes_grouped(self):
        payload = run_failure_analysis(_sample_backtest_payload())
        assert payload.get("failure_count", 0) > 0
        assert payload.get("top_causes")
        text = json.dumps(payload).lower()
        assert "buy now" not in text
        assert "take this trade" not in text

    def test_missing_data_handled(self):
        with patch("src.backtest.validation_lab.failure_analysis.load_latest_backtest", return_value=None):
            payload = run_failure_analysis()
        assert payload.get("error")


class TestBT5Edge:
    def test_small_samples_not_called_robust_edge(self):
        payload = {
            "primary_horizon": 5,
            "samples": [
                {
                    "research_classification": "X",
                    "setup_label": "A",
                    "risk_status": "OK",
                    "market_regime": "bullish",
                    "backtest_edge_label": "DEPENDABLE",
                    "pattern": "Breakout",
                    "volatility_regime": "low_volatility",
                    "ticker": "AMD",
                    "return_5d": 5.0,
                }
            ]
            * 3,
        }
        result = run_edge_discovery(payload)
        labels = [e["edge_label"] for e in result.get("edges_discovered") or []]
        assert "robust edge" not in labels

    def test_no_auto_rule_changes(self):
        result = run_edge_discovery(_sample_backtest_payload())
        assert "not auto-rule" in result.get("disclaimer", "").lower()


class TestBT6Suggestions:
    def test_suggestions_require_approval(self):
        with patch("src.backtest.validation_lab.rule_improvements.run_strategy_attribution", return_value={"sample_count": 10, "risk_gate_analysis": {}}):
            with patch("src.backtest.validation_lab.rule_improvements.run_failure_analysis", return_value={"top_causes": [], "failure_count": 0}):
                with patch("src.backtest.validation_lab.rule_improvements.run_edge_discovery", return_value={"validated_edges": [], "weakest_combinations": []}):
                    payload = run_rule_improvement_suggestions()
        assert payload.get("requires_human_approval") is True
        assert all(s.get("requires_human_approval") for s in payload.get("suggestions") or [])


class TestBT7DryRun:
    def test_dry_run_no_files_modified(self, tmp_path):
        sug = {
            "suggestions": [
                {
                    "recommendation": "Tighten risk gate",
                    "evidence": "test",
                    "sample_size": 10,
                    "affected_rule_desk": "risk",
                    "requires_human_approval": True,
                }
            ]
        }
        path = tmp_path / "research_rule_improvement_suggestions_test.json"
        path.write_text(json.dumps(sug), encoding="utf-8")
        payload = apply_approved_rule_suggestions_dry_run(str(path))
        assert payload.get("dry_run") is True
        assert payload.get("files_modified") == []

    def test_invalid_suggestion_file(self):
        payload = apply_approved_rule_suggestions_dry_run("/nonexistent/file.json")
        assert payload.get("error")


class TestBT8Dashboard:
    def test_dashboard_schema(self):
        payload = build_validation_dashboard()
        assert payload.get("schema_version") == "1.0"
        assert "backtest_summary" in payload
        assert "overfitting_warnings" in payload

    def test_handles_missing_reports(self):
        with patch("src.backtest.validation_lab.validation_dashboard.find_latest_report", return_value=None):
            payload = build_validation_dashboard()
        assert payload.get("backtest_summary", {}).get("samples") is None


class TestNoScoringChanges:
    def test_validation_lab_no_rules_grader_weight_changes(self):
        import inspect
        from src.backtest.validation_lab import research_board_backtest

        src = inspect.getsource(research_board_backtest)
        assert "WEIGHT" not in src.upper() or "RulesGrader" in src
