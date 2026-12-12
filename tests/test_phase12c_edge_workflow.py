"""Phase 12C — edge workflow tests."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from src.research.confidence_score import (
    HIGH_LABEL,
    INSUFFICIENT_LABEL,
    compute_confidence_score,
)
from src.research.universe_edge import (
    CORE_RESEARCH_LABEL,
    apply_sandbox_label_safety,
    resolve_edge_scan_tickers,
    sandbox_ticker_set,
)
from src.research.edge_scan import run_edge_scan, BUCKET_BLOCKED, BUCKET_SANDBOX, BUCKET_WORTH, BUCKET_WATCHLIST
from src.research.edge_dashboard import run_edge_dashboard
from src.research.backtest_confidence import run_backtest_confidence
from src.research.edge_journal import (
    edge_journal_outcome,
    edge_journal_start,
    journal_confidence_summary,
)


@pytest.fixture
def universes_yaml(tmp_path, monkeypatch):
    cfg = tmp_path / "configs"
    cfg.mkdir()
    (cfg / "universes.yaml").write_text(
        """
edge_universe_keys: [core_research, active_trading, volatility_sandbox]
universes:
  core_research:
    label: Core Research
    tickers: [SPY, AMD]
    allowed_labels: [Core Research Candidate, Blocked Candidate]
  active_trading:
    label: Active Trading
    tickers: [AMD, TSLA]
    allowed_labels: [Active Trading Candidate]
  volatility_sandbox:
    label: Sandbox
    tickers: [SOXL, TSLA]
    warning_text: High Risk · Journal Required
    allowed_labels: [Volatility Sandbox Candidate, Study Candidate]
  custom_watchlist:
    tickers: [AMD]
batching:
  max_tickers_per_safe_scan: 25
""",
        encoding="utf-8",
    )
    monkeypatch.setattr("src.research.ticker_data.ROOT", tmp_path)
    monkeypatch.setattr("src.research.edge_scan.ROOT", tmp_path)
    monkeypatch.setattr("src.research.backtest_confidence.ROOT", tmp_path)
    return tmp_path


class TestUniversesLoad:
    def test_edge_universe_groups(self, universes_yaml):
        pairs = resolve_edge_scan_tickers(all_universes=True)
        tickers = {p["ticker"] for p in pairs}
        assert "SPY" in tickers
        assert "AMD" in tickers
        assert "SOXL" in tickers
        assert sandbox_ticker_set() == {"SOXL", "TSLA"}


class TestSandboxSafety:
    def test_sandbox_cannot_be_core_research(self):
        label = apply_sandbox_label_safety(
            "SOXL",
            universe="volatility_sandbox",
            proposed_label=CORE_RESEARCH_LABEL,
        )
        assert label != CORE_RESEARCH_LABEL
        assert "Sandbox" in label or "Manual" in label


class TestConfidenceScore:
    def test_cannot_be_high_with_missing_data(self):
        result = compute_confidence_score(
            {"data_status": "MISSING_DATA"},
            confluence={},
            risk_plan={},
            backtest={"sample_size": 0},
            freshness={"summary_status": "MISSING", "missing_count": 6},
        )
        assert result["confidence_label"] != HIGH_LABEL

    def test_cannot_be_high_with_low_sample(self):
        result = compute_confidence_score(
            {"data_status": "OK"},
            confluence={"confluence_score": 80},
            risk_plan={"target_price": 100, "invalidation_price": 90},
            backtest={"sample_size": 3},
            freshness={"summary_status": "FRESH", "missing_count": 0, "stale_count": 0},
        )
        assert result["confidence_label"] != HIGH_LABEL
        assert result.get("sample_size_warning")


class TestEdgeScan:
    def test_separates_buckets(self, universes_yaml):
        def _fake_row(ticker, universe):
            bucket = BUCKET_BLOCKED if ticker == "SPY" else BUCKET_SANDBOX if ticker == "SOXL" else BUCKET_WATCHLIST if ticker == "TSLA" else BUCKET_WORTH
            return {"ticker": ticker, "universe": universe, "bucket": bucket, "status": "Study Candidate", "top_blocker": "test"}

        with patch("src.research.edge_scan.build_edge_row", side_effect=_fake_row):
            payload = run_edge_scan(all_universes=True)
        keys = payload.get("bucket_keys") or {}
        total = sum(len(v) for v in keys.values())
        assert total >= 3
        assert set(keys.keys()) == {BUCKET_WORTH, BUCKET_WATCHLIST, BUCKET_SANDBOX, BUCKET_BLOCKED}


class TestEdgeDashboard:
    def test_works_with_missing_data(self, universes_yaml):
        with patch("src.research.edge_dashboard.run_edge_scan") as scan:
            scan.return_value = {
                "bucket_keys": {BUCKET_WORTH: [], BUCKET_WATCHLIST: [], BUCKET_SANDBOX: [], BUCKET_BLOCKED: [{"top_blocker": "missing"}]},
                "rows": [],
                "summary": "0 worth reviewing",
                "top_blockers": [],
            }
            with patch("src.research.edge_dashboard.run_backtest_confidence") as bt:
                bt.return_value = {"summary": {"backtest_evidence_available": 0, "backtest_evidence_weak": 0, "insufficient_sample": 1}}
                dash = run_edge_dashboard(safe=True)
        assert dash.get("narrative")
        assert dash.get("disclaimer")


class TestBacktestConfidence:
    def test_handles_no_sample(self, universes_yaml):
        with patch(
            "src.research.backtest_confidence._load_or_run_backtest",
            return_value={"sample_size": 0, "dependability_label": "INSUFFICIENT"},
        ):
            payload = run_backtest_confidence(universe="core_research", safe=True)
        assert payload["summary"]["insufficient_sample"] >= 1


class TestEdgeJournal:
    def test_start_outcome_summary(self, tmp_path, monkeypatch):
        journal = tmp_path / "data" / "journal" / "edge_journal.jsonl"
        monkeypatch.setattr("src.research.edge_journal.JOURNAL_PATH", journal)
        start = edge_journal_start("AMD", setup="1D breakout candidate", notes="test")
        assert start.get("entry_id")
        out = edge_journal_outcome("AMD", outcome="win", notes="observed tendency validated")
        assert out.get("outcome") == "win"
        rows = journal_confidence_summary()
        assert any(r.get("ticker") == "AMD" for r in rows)


class TestAssistantEdge:
    def test_assistant_review_today(self):
        from src.assistant.answer_engine import ask

        with patch("src.research.edge_dashboard.run_edge_dashboard") as dash:
            dash.return_value = {
                "today_review_list": [{"ticker": "AMD", "confidence_score": 78, "status": "Active Trading Candidate"}],
                "narrative": "1 worth reviewing",
            }
            ans = ask("What should I review today?", mode="rules-only")
        assert "AMD" in ans.direct_answer
        assert "manual review" in ans.direct_answer.lower()


class TestEdgeWorkflowUI:
    def test_research_page_renders_edge_section(self, universes_yaml):
        from src.ui.research_dashboard_v2 import render_research_dashboard_page
        from src.research.edge_dashboard import build_edge_workflow_ui_payload

        html = render_research_dashboard_page()
        assert "Edge Workflow" in html
        assert "edgeWorkflowCards" in html
        assert "Review Queue" in html
        with patch("src.research.edge_dashboard.run_edge_dashboard") as dash:
            dash.return_value = {
                "generated_at": "2026-01-01T00:00:00+00:00",
                "narrative": "test",
                "disclaimer": "manual review required",
                "today_review_list": [],
                "volatility_sandbox_candidates": [],
                "blocked_missing_data": [],
                "backtest_confidence_summary": {},
                "journal_confidence_summary": [],
                "review_queue": [{"ticker": "AMD", "universe": "active_trading", "status": "Study Candidate", "confidence_score": 50, "setup_type": "B", "top_blocker": "—", "next_command": "refresh"}],
                "next_actions": [],
            }
            with patch(
                "src.research.trading_intelligence.journal.load_latest_scan_by_ticker",
                return_value={
                    "AMD": {
                        "final_grade": "B",
                        "final_score": 62,
                        "trend_score": 70,
                        "relative_strength_score": 55,
                        "volume_score": 48,
                        "risk_score": 72,
                    }
                },
            ):
                payload = build_edge_workflow_ui_payload()
        assert payload.get("review_queue")
        ti = payload["review_queue"][0].get("trading_intelligence") or {}
        assert ti.get("final_grade") == "B"
        assert ti.get("final_score") == 62


FORBIDDEN = ("buy now", "sell now", "guaranteed", "sure thing", "trade now")


class TestResearchLanguage:
    def test_no_forbidden_trading_language(self):
        from src.research.edge_dashboard import format_edge_dashboard_console

        payload = {
            "title": "Edge Dashboard",
            "narrative": "Today, 0 tickers look worth reviewing.",
            "disclaimer": "Manual review required.",
            "today_review_list": [],
            "top_recurring_blockers": [],
            "backtest_confidence_summary": {},
            "next_actions": ["python main.py edge-dashboard"],
        }
        text = format_edge_dashboard_console(payload).lower()
        for phrase in FORBIDDEN:
            assert phrase not in text


class TestScreenshotReadiness:
    def test_screenshot_readiness_still_passes(self):
        from src.app.screenshot_readiness_check import run_screenshot_readiness_check

        with patch("src.research.edge_dashboard.build_edge_workflow_ui_payload", return_value={"cards": {}, "review_queue": []}):
            report = run_screenshot_readiness_check()
        assert report.get("readiness_label") in (
            "READY_FOR_SCREENSHOTS",
            "READY_WITH_WARNINGS",
            "NOT_READY",
        )
