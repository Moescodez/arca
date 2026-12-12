"""Phase 12 — populate workspace, freshness, scenario history, launcher, docs."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

FORBIDDEN = ("buy now", "sell now", "trade now", "must enter", "guaranteed profit", "place order")
ROOT = Path(__file__).resolve().parents[1]


def test_freshness_missing_desk(tmp_path, monkeypatch):
    import src.research.ticker_data as td
    from src.research.freshness import desk_freshness, ticker_freshness

    monkeypatch.setattr(td, "COMPANIES_ROOT", tmp_path / "companies")
    row = desk_freshness("TEST", "profile")
    assert row["status"] == "MISSING"
    payload = ticker_freshness("TEST")
    assert payload["overall_status"] in ("MISSING", "STALE", "UNKNOWN", "PARTIAL")
    assert "populate-workspace" in payload["refresh_command"]


def test_freshness_fresh_artifact(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    import src.research.ticker_data as td
    import src.research.freshness as freshness

    monkeypatch.setattr(td, "COMPANIES_ROOT", tmp_path / "companies")
    sym_dir = tmp_path / "companies" / "AMD"
    sym_dir.mkdir(parents=True)
    art = sym_dir / "profile.json"
    art.write_text(
        json.dumps({"ticker": "AMD", "updated_at": "2026-06-18T12:00:00+00:00", "research_only": True}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        freshness, "_now", lambda: datetime(2026, 6, 18, 13, 0, tzinfo=timezone.utc)
    )
    row = freshness.desk_freshness("AMD", "profile")
    assert row["status"] == "FRESH"


def test_freshness_rate_limited(tmp_path, monkeypatch):
    import src.research.ticker_data as td
    from src.research.freshness import desk_freshness

    monkeypatch.setattr(td, "COMPANIES_ROOT", tmp_path / "companies")
    sym_dir = tmp_path / "companies" / "AMD"
    sym_dir.mkdir(parents=True)
    (sym_dir / "news.json").write_text(
        json.dumps({"updated_at": "2026-06-18T12:00:00+00:00", "error": "rate_limit exceeded"}),
        encoding="utf-8",
    )
    row = desk_freshness("AMD", "news")
    assert row["status"] == "RATE_LIMITED"


def test_scenario_history_append(tmp_path, monkeypatch):
    import src.research.ticker_data as td
    from src.research.scenario_history import append_scenario_snapshot, load_scenario_history

    monkeypatch.setattr(td, "COMPANIES_ROOT", tmp_path / "companies")
    exp = {
        "ticker": "AMD",
        "source_status": "ok",
        "current_price": 120.0,
        "generated_at": "2026-06-18T12:00:00+00:00",
        "scenario": {"week_end": {"base": 122, "bull": 125, "bear": 118}},
        "display": {"range_label": "+2% to +4%"},
        "supervisor": {"verdict": "ALIGNED"},
        "evaluation": {"technical_bias": "bullish", "fundamental_tilt": "favorable"},
    }
    path = append_scenario_snapshot("AMD", exp)
    assert path is not None
    rows = load_scenario_history("AMD")
    assert len(rows) == 1
    assert rows[0]["supervisor_verdict"] == "ALIGNED"


def test_scenario_history_forbidden_language(tmp_path, monkeypatch):
    import src.research.ticker_data as td
    from src.research.scenario_history import append_scenario_snapshot

    monkeypatch.setattr(td, "COMPANIES_ROOT", tmp_path / "companies")
    with pytest.raises(ValueError):
        append_scenario_snapshot("AMD", {"source_status": "ok", "display": {"headline": "buy now"}})


def test_populate_workspace_dry_run():
    from src.app.populate_workspace import run_populate_workspace

    result = run_populate_workspace(tickers=["AMD"], dry_run=True, save_report=False)
    assert result["pipeline_status"] == "POPULATE_READY"
    assert "AMD" in result["tickers"]


def test_populate_workspace_mocked_pipeline():
    from src.app.populate_workspace import run_populate_workspace

    with patch("src.app.populate_workspace.populate_one_ticker", return_value={"ticker": "AMD", "status": "ok", "warnings": 0, "steps": []}), patch(
        "src.app.full_cycle.run_full_cycle",
        return_value={"pipeline_status": "PASS"},
    ), patch("src.research.board_sync.board_sync", return_value={"tickers": ["AMD"]}), patch(
        "src.app.daily_report.generate_daily_report",
        return_value={"title": "Daily"},
    ), patch(
        "src.app.screenshot_readiness_check.run_screenshot_readiness_check",
        return_value={"readiness_label": "READY"},
    ), patch(
        "src.research.freshness.workspace_freshness",
        return_value={"desk_status_totals": {"FRESH": 5}},
    ):
        result = run_populate_workspace(tickers=["AMD"], dry_run=False, save_report=True)
    assert result["pipeline_status"] in ("POPULATE_READY", "POPULATE_READY_WITH_WARNINGS")
    assert result.get("report_paths", {}).get("json")


def test_populate_report_no_forbidden_language():
    from src.app.populate_workspace import run_populate_workspace, write_populate_report

    payload = run_populate_workspace(tickers=["PLTR"], dry_run=True)
    paths = write_populate_report(payload)
    text = Path(paths["markdown"]).read_text(encoding="utf-8").lower()
    for tok in FORBIDDEN:
        assert tok not in text


def test_launcher_file_exists_and_references_populate():
    launcher = ROOT / "Launchers" / "ThesisIQ Full Populate.command"
    assert launcher.exists()
    body = launcher.read_text(encoding="utf-8")
    assert "populate-workspace" in body
    assert "PLTR" in body and "UNH" in body
    assert "--safe" in body and "--fast" in body


def test_docs_mention_phase12_commands():
    commands_md = (ROOT / "docs" / "COMMANDS.md").read_text(encoding="utf-8")
    operator_md = (ROOT / "docs" / "OPERATOR_WORKFLOW.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for text in (commands_md, operator_md, readme):
        assert "populate-workspace" in text
        assert "freshness" in text


def test_research_dashboard_includes_freshness(monkeypatch):
    from src.app.research_dashboard import build_research_board_payload

    with patch("src.research.freshness.workspace_freshness", return_value={"ticker_count": 2, "desk_status_totals": {"FRESH": 10}}):
        payload = build_research_board_payload()
    assert "workspace_freshness" in payload


def test_dashboard_v2_freshness_section():
    from src.ui.research_dashboard_v2 import render_research_dashboard_page

    html = render_research_dashboard_page()
    assert "freshnessCards" in html
    assert "Workspace freshness" in html
    assert "renderFreshnessCards" in html


def test_empty_state_includes_populate_chip():
    from src.ui.thesisiq_theme import empty_state

    html = empty_state("Missing", ticker="AMD")
    assert "populate-workspace" in html


def test_phase12_report_writes():
    from src.app.phase12_report import write_phase12_report

    with patch("src.app.screenshot_readiness_check.run_screenshot_readiness_check", return_value={"readiness_label": "READY"}):
        payload = write_phase12_report()
    assert Path(payload["markdown"]).exists()
    assert Path(payload["json"]).exists()


def test_main_freshness_cli():
    proc = subprocess.run(
        [sys.executable, "main.py", "freshness", "--ticker", "ZZZZTEST", "--json"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0
    assert "desk_counts" in proc.stdout or "MISSING" in proc.stdout
