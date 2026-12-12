"""WR1 — Weekly research brief tests."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.ai.openai_weekly_validator import (
    filter_openai_output,
    generate_weekly_brief_with_openai,
)
from src.reports.weekly_research_brief import (
    BANNED_RE,
    build_deterministic_openai_fallback,
    build_weekly_brief,
    load_research_board_rows,
    parse_week_range,
    write_weekly_brief_reports,
)
from src.integrations.notion_weekly_brief import sync_weekly_brief_to_notion


def _fixture_row(ticker: str = "PLTR", classification: str = "Strong Watchlist Candidate") -> dict:
    return {
        "ticker": ticker,
        "research_classification": classification,
        "analyst_consensus": "Mixed",
        "fundamentals_label": "Good Speculative",
        "technical_grade": "B",
        "technical_bias": "long",
        "catalyst_label": "Earnings",
        "risk_label": "OK",
        "options_label": "Needs Chain Check",
        "source_confidence_label": "medium",
        "final_research_summary": "Research candidate for manual review.",
        "confirmation_needed": "volume confirmation",
        "key_risks": "risk gate sensitivity",
    }


def test_weekly_brief_from_fixture_csv(tmp_path, monkeypatch):
    import src.reports.weekly_research_brief as mod

    csv_path = tmp_path / "research_board_export_test.csv"
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        f.write(
            "ticker,research_classification,analyst_consensus,fundamentals_label,"
            "technical_grade,technical_bias,catalyst_label,risk_label,"
            "source_confidence_label,final_research_summary\n"
        )
        row = _fixture_row()
        f.write(",".join(row[k] for k in row) + "\n")

    monkeypatch.setattr(mod, "REPORTS", tmp_path)
    monkeypatch.setattr(
        mod,
        "load_source_files",
        lambda: {
            "research_board_csv": str(csv_path),
            "research_board_json": "",
            "research_session_md": "",
            "research_session_json": "",
            "validation_lab": "",
            "data_intelligence": "",
            "backtest": "",
            "attribution": "",
            "failure_analysis": "",
            "edge_discovery": "",
            "rule_suggestions": "",
            "validation_dashboard": "",
            "notion_sync": "",
        },
    )
    monkeypatch.setattr(
        mod,
        "build_market_recap",
        lambda *a, **k: {"market_tone": "mixed", "news_available": False, "watchlist_moves": {}},
    )
    monkeypatch.setattr(
        "src.backtest.validation_lab.validation_summary.build_validation_summary",
        lambda: {"research_board_backtest": {"samples": 10}, "overfitting_warnings": []},
    )

    payload = build_weekly_brief(week="2026-06-02", use_openai=False, no_news=True)
    assert payload.get("research_board_summary")
    assert payload.get("strategy_candidates")
    assert "markdown" in payload
    assert not BANNED_RE.search(payload["markdown"])


def test_handles_missing_validation(monkeypatch):
    import src.reports.weekly_research_brief as mod

    monkeypatch.setattr(mod, "load_research_board_rows", lambda *a, **k: [_fixture_row()])
    monkeypatch.setattr(mod, "build_market_recap", lambda *a, **k: {"news_available": False})
    monkeypatch.setattr(
        "src.backtest.validation_lab.validation_summary.build_validation_summary",
        lambda: {},
    )
    monkeypatch.setattr(mod, "load_source_files", lambda: {})

    payload = build_weekly_brief(use_openai=False, no_news=True)
    assert payload.get("validation_context") is not None


def test_openai_disabled_fallback():
    out = generate_weekly_brief_with_openai({}, api_key="")
    assert out is None
    fb = build_deterministic_openai_fallback(
        market_recap={"market_tone": "mixed"},
        rows=[_fixture_row()],
        validation={},
        data_intel={},
    )
    assert fb.get("executive_summary")


def test_mocked_openai_and_unsupported_removal():
    fake = {
        "executive_summary": ["buy now PLTR", "[executive_summary] valid point"],
        "market_recap": [],
        "this_week_focus": [],
        "strategy_candidates": [],
        "contradictions_or_warnings": [],
        "manual_checks": [],
        "human_approval_required": [],
        "confidence": "High",
    }
    with patch("openai.OpenAI") as mock_openai:
        mock_openai.return_value.chat.completions.create.return_value.choices = [
            MagicMock(message=MagicMock(content=json.dumps(fake)))
        ]
        out = generate_weekly_brief_with_openai({"x": 1}, api_key="sk-test-key-12345")
    assert out is not None
    cleaned = filter_openai_output(fake)
    assert all("buy" not in s.lower() for s in cleaned.get("executive_summary", []))


def test_notion_dry_run_no_create():
    with patch("src.integrations.notion_weekly_brief.load_notion_config", return_value=("key", "db")):
        with patch("src.integrations.notion_weekly_brief._create_notion_client") as mock_client:
            mock_client.return_value = MagicMock()
            with patch(
                "src.integrations.notion_weekly_brief.find_existing_brief_page",
                return_value=None,
            ):
                result = sync_weekly_brief_to_notion(
                    title="Weekly Market Research Brief — 2026-06-02 to 2026-06-08",
                    markdown_body="# test",
                    dry_run=True,
                )
    assert not result.created
    mock_client.return_value.pages.create.assert_not_called()


def test_notion_live_mocked():
    with patch("src.integrations.notion_weekly_brief.load_notion_config", return_value=("key", "db")):
        client = MagicMock()
        client.pages.create.return_value = {"id": "page-abc-123"}
        with patch("src.integrations.notion_weekly_brief._create_notion_client", return_value=client):
            with patch(
                "src.integrations.notion_weekly_brief.find_existing_brief_page",
                return_value=None,
            ):
                result = sync_weekly_brief_to_notion(
                    title="Weekly Market Research Brief — 2026-06-02 to 2026-06-08",
                    markdown_body="# test",
                    dry_run=False,
                )
    assert result.created
    client.pages.create.assert_called_once()


def test_duplicate_week_detected():
    with patch("src.integrations.notion_weekly_brief.load_notion_config", return_value=("key", "db")):
        with patch("src.integrations.notion_weekly_brief._create_notion_client") as mock_client:
            with patch(
                "src.integrations.notion_weekly_brief.find_existing_brief_page",
                return_value="existing-id",
            ):
                result = sync_weekly_brief_to_notion(
                    title="Weekly Market Research Brief — 2026-06-02 to 2026-06-08",
                    markdown_body="# test",
                    dry_run=False,
                )
    assert result.duplicate_found
    assert not result.created


def test_report_files_created(tmp_path, monkeypatch):
    import src.reports.weekly_research_brief as mod

    monkeypatch.setattr(mod, "REPORTS", tmp_path)
    payload = {
        "week_start": "2026-06-02",
        "week_end": "2026-06-08",
        "markdown": "# Weekly Market Research Brief\n\nManual review required.",
        "disclaimer": "research only",
    }
    paths = write_weekly_brief_reports(payload)
    assert Path(paths["markdown"]).exists()
    assert Path(paths["json"]).exists()


def test_no_trade_language_in_markdown():
    row = _fixture_row()
    md = build_deterministic_openai_fallback(
        market_recap={"market_tone": "mixed"},
        rows=[row],
        validation={"overfitting_warnings": []},
        data_intel={},
    )
    text = " ".join(md.get("executive_summary", []))
    assert not BANNED_RE.search(text)


def test_parse_week_range():
    start, end = parse_week_range("2026-06-04")
    assert (end - start).days == 6
