"""The terminal must keep every research control and never leak provider errors."""
import json
import re
from pathlib import Path

from src.app import terminal_routes as terminal
from src.app.auth import is_protected_path

ROOT = Path(__file__).parents[1]
PAGE = (ROOT / "src/ui/terminal.html").read_text()
OLD_PAGE = (ROOT / "src/ui/futures_research.html").read_text()


def _ids(html):
    return set(re.findall(r'\bid="([^"]+)"', html))


def test_every_control_from_the_old_research_page_is_kept():
    # These four were only in-page navigation anchors, now replaced by the primary nav.
    assert _ids(OLD_PAGE) - {"research-home", "research", "strategies", "library"} <= _ids(PAGE)
    assert set(re.findall(r'data-desktop-action="([^"]+)"', OLD_PAGE)) <= set(re.findall(r'data-desktop-action="([^"]+)"', PAGE))
    assert set(re.findall(r'<option[^>]*>([^<]+)</option>', OLD_PAGE)) <= set(re.findall(r'<option[^>]*>([^<]+)</option>', PAGE))
    for script in ("futures_research.js", "futures_controller.js", "local_ai.js", "tradingview_desktop.js", "research_autonomy.js"):
        assert f"/static/{script}" in PAGE


def test_ids_are_unique():
    ids = re.findall(r'\bid="([^"]+)"', PAGE)
    assert len(ids) == len(set(ids))


def test_five_primary_sections_only():
    sections = ["home", "research", "strategies", "library", "settings"]
    assert re.findall(r'data-nav="([^"]+)"', PAGE) == sections
    assert re.findall(r'data-view="([^"]+)"', PAGE) == sections


def test_guided_run_comes_first_and_native_is_hidden_by_default():
    research = PAGE[PAGE.index('data-view="research"'):]
    assert research.index('id="run-form"') < research.index('data-mode="ask"') < research.index('id="local-ai-form"')
    assert '<option value="native_development" hidden>' in PAGE
    assert ">Arca<" in PAGE and "ThesisForge" not in PAGE


def test_terminal_is_behind_auth():
    assert is_protected_path("/terminal")


def test_status_never_passes_provider_error_text(tmp_path, monkeypatch):
    leaked = "apiKey=abc123SECRETvalue456"
    daily = tmp_path / "daily.json"
    daily.write_text(json.dumps({"observation_count": 27, "target_session": "2026-10-30", "holdout": "SEALED_UNTOUCHED",
                                 "broker_execution_enabled": False, "unresolved_issues": [f"ConnectionError {leaked}"],
                                 "new_results": [{"issues": [leaked]}]}))
    shadow = tmp_path / "shadow.json"
    shadow.write_text(json.dumps({"completed_simulated_trades": 4, "unresolved_issues": [leaked]}))
    monkeypatch.setattr(terminal, "DAILY_STATUS", daily)
    monkeypatch.setattr(terminal, "SHADOW_STATUS", shadow)
    result = terminal.forward_status()
    assert "abc123" not in json.dumps(result)
    assert result == {"observations": 27, "target_session": "2026-10-30", "shadow_trades": 4, "problems": 1,
                      "holdout": "SEALED_UNTOUCHED", "broker_enabled": False}


def test_backup_status_reports_scope_honestly(tmp_path):
    assert terminal.backup_status(tmp_path)["status"] == "MISSING"
    old = tmp_path / "20261029T000000Z-a"
    old.mkdir()
    (old / "verification.json").write_text(json.dumps({"status": "VERIFIED", "files": 10}))
    (old / "inventory.json").write_text(json.dumps({"scope": "Application source only"}))
    assert terminal.backup_status(tmp_path)["covers_evidence"] is False
    new = tmp_path / "20261101T000000Z-b"
    new.mkdir()
    (new / "verification.json").write_text(json.dumps({"status": "VERIFIED", "files": 20}))
    (new / "inventory.json").write_text(json.dumps({"scope": "Source, reports/futures, recovery"}))
    result = terminal.backup_status(tmp_path)
    assert result["generation"] == new.name and result["covers_evidence"] is True
    bad = tmp_path / "20261102T000000Z-c"
    bad.mkdir()
    (bad / "verification.json").write_text(json.dumps({"status": "FAILED"}))
    assert terminal.backup_status(tmp_path)["generation"] == new.name


def test_failed_native_run_is_not_shown_as_a_tradingview_result():
    script = (ROOT / "static/futures_controller.js").read_text()
    assert "experiment.native_failure" in script
    assert "not a TradingView result" in script
    assert "/static/futures_controller.js?v=2" in PAGE


def test_investigation_section_is_on_the_strategies_page():
    assert 'id="investigation"' in PAGE
    assert "/static/research_investigation.js" in PAGE
    assert PAGE.index('data-view="strategies"') < PAGE.index('id="investigation"')
