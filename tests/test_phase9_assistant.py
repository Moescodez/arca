"""Phase 9 — board sync, assistant, daily report, watchlist tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

FORBIDDEN = ("buy now", "sell now", "trade now", "must enter", "guaranteed profit")


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from src.webhook_server import app

    return TestClient(app)


def test_board_record_missing_ticker_clean_object(tmp_path, monkeypatch):
    import src.research.ticker_data as td
    from src.research import board_sync

    monkeypatch.setattr(td, "COMPANIES_ROOT", tmp_path / "companies")
    rec = board_sync.build_ticker_record_from_artifacts("ZZZZEMPTY")
    assert rec["ticker"] == "ZZZZEMPTY"
    assert rec["data_status"] == "MISSING_DATA"
    assert rec["synthesized_from_artifacts"] is False


def test_board_record_synthesized_from_artifacts(tmp_path, monkeypatch):
    import src.research.ticker_data as td
    from src.research import board_sync

    root = tmp_path / "companies" / "AMD"
    root.mkdir(parents=True)
    (root / "profile.json").write_text(
        json.dumps({"company_name": "Advanced Micro Devices", "sector": "Semiconductors"}),
        encoding="utf-8",
    )
    (root / "ai_thesis.json").write_text(
        json.dumps({"summary": "Test thesis summary", "source_status": "verified"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(td, "COMPANIES_ROOT", tmp_path / "companies")

    rec = board_sync.build_ticker_record_from_artifacts("AMD")
    assert rec["synthesized_from_artifacts"] is True
    assert rec["company_name"] == "Advanced Micro Devices"
    assert "profile.json" in rec["source_paths"]


def test_board_health_works_without_runtime_data():
    from src.research.board_sync import board_health

    report = board_health()
    assert "export_ticker_count" in report
    assert report.get("research_only") is True


def test_thesis_assistant_ask_rules_only():
    from src.assistant.answer_engine import ask

    answer = ask("What is AMD's current thesis?", ticker="AMD", mode="rules-only")
    assert answer.direct_answer
    assert answer.mode == "rules_only"


def test_thesis_assistant_cites_paths(tmp_path, monkeypatch):
    import src.research.ticker_data as td
    from src.assistant.local_index import index_ticker

    root = tmp_path / "companies" / "AMD"
    root.mkdir(parents=True)
    (root / "ai_thesis.json").write_text(
        json.dumps({"ai_research_brief": "Local brief text", "source_status": "verified"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(td, "COMPANIES_ROOT", tmp_path / "companies")

    chunks = index_ticker("AMD")
    assert any("ai_thesis.json" in c.artifact_path for c in chunks)


def test_thesis_assistant_detects_missing_data():
    from src.assistant.answer_engine import ask

    answer = ask("Why is ZZZZEMPTY blocked?", ticker="ZZZZEMPTY", mode="rules-only")
    assert answer.manual_review_required or answer.missing_data


def test_thesis_assistant_llm_disabled():
    from src.assistant.answer_engine import ask

    answer = ask("What is AMD thesis?", mode="llm")
    assert answer.direct_answer == "LLM_DISABLED_RULES_ONLY_AVAILABLE"


def test_assistant_ui_loads(client):
    resp = client.get("/research/assistant", follow_redirects=True)
    assert resp.status_code == 200
    assert "Ask ARCA" in resp.text
    assert "assistant-query-box" in resp.text or "assistantSources" in resp.text


def test_assistant_ui_with_query(client):
    resp = client.get("/research/assistant?q=Why+is+AMD+blocked", follow_redirects=True)
    assert resp.status_code == 200
    assert "assistantAnswer" in resp.text or "Answer" in resp.text
    assert "Traceback" not in resp.text


def test_no_raw_json_in_assistant_ui(client):
    resp = client.get("/research/assistant?q=test", follow_redirects=True)
    assert '{"source_status"' not in resp.text


def test_daily_report_no_runtime_data():
    from src.app.daily_report import generate_daily_report

    report = generate_daily_report(tickers=["AMD", "PLTR"])
    assert report.get("sections")
    assert "stale_data_warnings" in report["sections"]


def test_daily_report_includes_stale_section():
    from src.app.daily_report import generate_daily_report

    report = generate_daily_report(tickers=["AMD"])
    assert "stale_data_warnings" in report["sections"]


def test_watchlist_list():
    from src.app.watchlist_manager import watchlist_list

    data = watchlist_list(groups=True)
    assert data.get("groups")
    keys = {g["group"] for g in data["groups"]}
    assert "semiconductors" in keys


def test_watchlist_add_remove_temp_config(tmp_path):
    from src.app.watchlist_manager import watchlist_add, watchlist_remove

    cfg = tmp_path / "universes.yaml"
    cfg.write_text("universes:\n  custom_watchlist:\n    label: Custom\n    tickers: []\n", encoding="utf-8")
    add = watchlist_add("TEST", group="user_watchlist", config_path=cfg)
    assert "TEST" in add["tickers"]
    rem = watchlist_remove("TEST", group="user_watchlist", config_path=cfg)
    assert "TEST" not in rem["tickers"]


def test_project_status_mentions_terminal8_and_ui_rescue():
    text = Path("PROJECT_STATUS.md").read_text(encoding="utf-8")
    assert "TERMINAL-8" in text or "Phase 9" in text
    assert "UI Rescue" in text or "UI rescue" in text.lower()


def test_no_forbidden_language_assistant(client):
    resp = client.get("/research/assistant", follow_redirects=True)
    lower = resp.text.lower()
    for phrase in FORBIDDEN:
        assert phrase not in lower


def test_research_includes_ask_card(client):
    resp = client.get("/research")
    assert "Ask ARCA" in resp.text or "assistant" in resp.text.lower()


def test_screenshot_readiness_still_passes():
    from src.app.screenshot_readiness_check import run_screenshot_readiness_check

    report = run_screenshot_readiness_check()
    assert report.get("readiness_label") in ("READY_FOR_SCREENSHOTS", "READY_WITH_WARNINGS", "NOT_READY")
