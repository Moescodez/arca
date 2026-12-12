"""Mac integration — Apple Stocks CSV import and workflow helpers."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest


@pytest.fixture
def universes_cfg(tmp_path, monkeypatch):
    cfg = tmp_path / "universes.yaml"
    cfg.write_text(
        textwrap.dedent(
            """
            universes:
              custom_watchlist:
                label: Custom Watchlist
                tickers: [AMD, PLTR]
            """
        ).strip(),
        encoding="utf-8",
    )
    monkeypatch.setenv("THESIQ_UNIVERSES_CONFIG", str(cfg))
    (tmp_path / "data" / "universes").mkdir(parents=True)
    monkeypatch.setattr("src.app.apple_watchlist_import.ROOT", tmp_path)
    monkeypatch.setattr("src.app.watchlist_manager.ROOT", tmp_path)
    monkeypatch.setattr("src.research.ticker_data.ROOT", tmp_path)

    import yaml

    def _load():
        return yaml.safe_load(cfg.read_text(encoding="utf-8")) or {"universes": {}}

    monkeypatch.setattr("src.research.ticker_data.load_universes_config", _load)
    return cfg


class TestParseWatchlistCsv:
    def test_apple_stocks_header_format(self, tmp_path):
        from src.app.apple_watchlist_import import parse_watchlist_csv

        p = tmp_path / "stocks.csv"
        p.write_text("Symbol,Name,Price\nAMD,Advanced Micro,130.0\nNVDA,NVIDIA,450.0\n", encoding="utf-8")
        result = parse_watchlist_csv(p)
        assert result["ok"] is True
        assert result["tickers"] == ["AMD", "NVDA"]
        assert result["source_format"] == "header_row"

    def test_single_column_tickers(self, tmp_path):
        from src.app.apple_watchlist_import import parse_watchlist_csv

        p = tmp_path / "plain.csv"
        p.write_text("PLTR\nTSLA\nMETA\n", encoding="utf-8")
        result = parse_watchlist_csv(p)
        assert result["tickers"] == ["PLTR", "TSLA", "META"]

    def test_skips_invalid_rows(self, tmp_path):
        from src.app.apple_watchlist_import import parse_watchlist_csv

        p = tmp_path / "mixed.csv"
        p.write_text("Symbol\nNOT_A_TICKER_NAME\nAAPL\n", encoding="utf-8")
        result = parse_watchlist_csv(p)
        assert result["tickers"] == ["AAPL"]


class TestImportWatchlistCsv:
    def test_merge_into_custom_watchlist(self, universes_cfg, tmp_path):
        from src.app.apple_watchlist_import import import_watchlist_csv
        from src.research.ticker_data import resolve_universe_tickers

        csv_path = tmp_path / "import.csv"
        csv_path.write_text("Symbol\nNVDA\nCOIN\n", encoding="utf-8")
        result = import_watchlist_csv(csv_path, group="user_watchlist", merge=True, config_path=universes_cfg)
        assert result["imported"] is True
        assert result["added_count"] == 2
        tickers = resolve_universe_tickers("custom_watchlist")
        assert "NVDA" in tickers
        assert "COIN" in tickers
        assert "AMD" in tickers

    def test_dry_run_does_not_write(self, universes_cfg, tmp_path):
        from src.app.apple_watchlist_import import import_watchlist_csv
        from src.research.ticker_data import resolve_universe_tickers

        csv_path = tmp_path / "import.csv"
        csv_path.write_text("Symbol\nMSFT\n", encoding="utf-8")
        result = import_watchlist_csv(csv_path, dry_run=True, config_path=universes_cfg)
        assert result["dry_run"] is True
        assert result["imported"] is False
        assert "MSFT" not in resolve_universe_tickers("custom_watchlist")

    def test_replace_mode(self, universes_cfg, tmp_path):
        from src.app.apple_watchlist_import import import_watchlist_csv
        from src.research.ticker_data import resolve_universe_tickers

        csv_path = tmp_path / "import.csv"
        csv_path.write_text("Symbol\nQQQ\nSPY\n", encoding="utf-8")
        import_watchlist_csv(csv_path, merge=False, config_path=universes_cfg)
        tickers = resolve_universe_tickers("custom_watchlist")
        assert tickers == ["QQQ", "SPY"]


class TestMacScripts:
    def test_open_app_applescript_launch_path(self):
        root = Path(__file__).resolve().parents[1]
        script_path = root / "scripts/mac/thesisiq_open_app.applescript"
        text = script_path.read_text(encoding="utf-8")
        assert '"soxl_ultimate/"' in text
        assert 'repo & "scripts/mac/thesisiq_launch.sh"' in text
        assert 'soxl_ultimate" & "scripts' not in text

    def test_mac_scripts_exist(self):
        root = Path(__file__).resolve().parents[1]
        for rel in (
            "scripts/mac/thesisiq_morning_research.sh",
            "scripts/mac/thesisiq_calendar_morning.sh",
            "scripts/mac/thesisiq_folder_import_csv.sh",
            "scripts/mac/thesisiq_folder_refresh_numbers.sh",
            "scripts/mac/thesisiq_launchd_install.sh",
            "scripts/mac/thesisiq_server_daemon.sh",
            "scripts/mac/thesisiq_supervisor_daily.sh",
            "scripts/mac/thesisiq_automator_install.sh",
            "scripts/mac/thesisiq_automator.sh",
            "scripts/mac/thesisiq_health_check.sh",
            "scripts/mac/thesisiq_evening_review.sh",
            "scripts/mac/automator/generate_workflows.py",
            "docs/MAC_SHORTCUTS.md",
            "docs/MAC_AUTOMATOR.md",
            "inbox/README.md",
        ):
            assert (root / rel).exists(), rel

    def test_launchd_install_script_syntax(self):
        root = Path(__file__).resolve().parents[1]
        script = root / "scripts/mac/thesisiq_launchd_install.sh"
        text = script.read_text(encoding="utf-8")
        assert "com.thesisiq.server" in text
        assert "com.thesisiq.daily-morning" in text
        assert "com.thesisiq.auto-improve" in text

    def test_launchd_server_resource_contract_is_bounded_and_verifiable(self, tmp_path):
        import os
        import subprocess

        root = Path(__file__).resolve().parents[1]
        installer = root / "scripts/mac/thesisiq_launchd_install.sh"
        daemon = root / "scripts/mac/thesisiq_server_daemon.sh"
        installer_text = installer.read_text(encoding="utf-8")
        daemon_text = daemon.read_text(encoding="utf-8")

        assert "readonly SERVER_MAX_THREADS=4" in installer_text
        assert "readonly SERVER_WORKERS=1" in installer_text
        assert "readonly SERVER_RSS_LIMIT_BYTES=2147483648" in installer_text
        assert "SoftResourceLimits.ResidentSetSize" in installer_text
        assert "EnvironmentVariables.THESISFORGE_MAX_AGENT_CONCURRENCY" in installer_text
        assert "EnvironmentVariables.NUMEXPR_MAX_THREADS" in installer_text
        assert "verify)    _verify_installed_config" in installer_text

        assert "readonly MAX_SERVER_THREADS=4" in daemon_text
        assert "export WEB_CONCURRENCY=1" in daemon_text
        assert "export THESISFORGE_MAX_AGENT_CONCURRENCY=4" in daemon_text
        for variable in (
            "OMP_NUM_THREADS",
            "OPENBLAS_NUM_THREADS",
            "MKL_NUM_THREADS",
            "VECLIB_MAXIMUM_THREADS",
            "NUMEXPR_MAX_THREADS",
        ):
            assert f'export {variable}="$(_bounded_thread_count' in daemon_text

        syntax = subprocess.run(["/bin/bash", "-n", str(installer)], capture_output=True, text=True)
        assert syntax.returncode == 0, syntax.stderr
        syntax = subprocess.run(["/bin/bash", "-n", str(daemon)], capture_output=True, text=True)
        assert syntax.returncode == 0, syntax.stderr

        # `verify` is read-only and fails closed when no installed plists exist.
        env = dict(os.environ, HOME=str(tmp_path), THESIQ_ROOT=str(root))
        verification = subprocess.run(
            ["/bin/bash", str(installer), "verify"],
            capture_output=True,
            text=True,
            env=env,
        )
        assert verification.returncode == 1
        assert "Configuration mismatch" in verification.stdout

    def test_morning_script_documents_backtest_watchlist(self):
        root = Path(__file__).resolve().parents[1]
        text = (root / "scripts/mac/thesisiq_morning_research.sh").read_text(encoding="utf-8")
        assert "backtest-watchlist" in text

    def test_strategy_factory_uses_long_walk_forward_history_and_blocks_bad_folds(self):
        root = Path(__file__).resolve().parents[1]
        text = (root / "scripts/mac/thesisiq_strategy_factory.sh").read_text(encoding="utf-8")
        assert 'THESIQ_FACTORY_PERIOD:-2y' in text
        assert 'THESIQ_FACTORY_WALK_FORWARD_PERIOD:-5y' in text
        assert '--period "$WALK_FORWARD_PERIOD"' in text
        assert 'gate.get("passed") is not True' in text
        assert "raise SystemExit(2)" in text

    def test_mac_workflow_status_cmd(self):
        from src.app.mac_integration_cli import run_mac_workflow_status_cmd
        import io
        import json
        import sys
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with redirect_stdout(buf):
            run_mac_workflow_status_cmd()
        payload = json.loads(buf.getvalue())
        assert payload["automator_docs"] == "docs/MAC_AUTOMATOR.md"
        assert payload["folder_import_script"]
        assert payload["automator_install"] == "scripts/mac/thesisiq_automator_install.sh"
        assert payload["inbox_dir"] == "inbox/"

    def test_automator_install_script_syntax(self):
        root = Path(__file__).resolve().parents[1]
        text = (root / "scripts/mac/thesisiq_automator_install.sh").read_text(encoding="utf-8")
        assert "generate_workflows.py" in text
        assert "setup-all" in text
        assert "ThesisIQ Morning Research" in text
        assert "ThesisIQ Import Watchlist CSV" in text

    def test_automator_setup_helpers_exist(self):
        root = Path(__file__).resolve().parents[1]
        for rel in (
            "scripts/mac/automator/setup_folder_actions.applescript",
            "scripts/mac/automator/setup_calendar_events.applescript",
            "scripts/mac/automator/install_folder_action_scripts.sh",
        ):
            assert (root / rel).exists(), rel

    def test_generate_workflows_produces_bundles(self, tmp_path):
        root = Path(__file__).resolve().parents[1]
        import os
        import subprocess

        gen = root / "scripts/mac/automator/generate_workflows.py"
        out = tmp_path / "workflows"  # never regenerate the tracked bundles (their UUIDs change on every run)
        env = dict(os.environ, THESISIQ_AUTOMATOR_OUT_DIR=str(out))
        subprocess.run(["python3", str(gen)], check=True, cwd=str(root), env=env)
        assert (out / "ThesisIQ Morning Research.workflow/Contents/document.wflow").exists()
        assert (out / "ThesisIQ Open Ticker.workflow/Contents/document.wflow").exists()
