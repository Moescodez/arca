"""Phase F — system-check and fix-plan tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

FAST_PYTEST_ARGS = ["tests/test_module_structure.py", "-q", "--tb=no"]

from src.app.system_health import (
    REQUIRED_HEALTH_FIELDS,
    SystemHealthRunner,
    find_latest_health_report,
    format_fix_plan,
    generate_fix_plan,
    run_system_check,
)
from src.utils.log_sanitize import mask_secrets


@pytest.fixture
def health_tmp(tmp_path):
    return tmp_path / "reports"


class TestSystemHealth:
    def test_system_check_generates_timestamped_report(self, health_tmp):
        report = run_system_check(
            reports_dir=health_tmp,
            pytest_args=FAST_PYTEST_ARGS,
            live_data_probe=False,
            live_scan_smoke=False,
        )
        paths = report["report_paths"]
        json_path = Path(paths["json"])
        assert json_path.exists()
        assert Path(paths["markdown"]).exists()
        assert "_" in json_path.stem.split("system_health_")[-1]

    def test_health_json_has_required_fields(self, health_tmp):
        report = SystemHealthRunner(
            reports_dir=health_tmp,
            pytest_args=FAST_PYTEST_ARGS,
            live_data_probe=False,
            live_scan_smoke=False,
        ).run_all()
        for field in REQUIRED_HEALTH_FIELDS:
            assert field in report, f"missing {field}"
        assert report["overall_status"] in ("PASS", "WARNING", "FAIL")
        assert report["tests_status"] in ("PASS", "WARNING", "FAIL")
        assert isinstance(report["commands_run"], list)

    def test_fail_status_when_tests_fail_simulated(self, health_tmp, monkeypatch):
        runner = SystemHealthRunner(
            reports_dir=health_tmp,
            pytest_args=FAST_PYTEST_ARGS,
            live_data_probe=False,
            live_scan_smoke=False,
        )

        def fail_tests():
            from src.app.system_health import CheckResult

            return CheckResult(
                name="unit_tests",
                passed=False,
                detail="simulated test failure",
                error="assert 0",
                reproduction="python3 -m pytest tests/ -q",
                files_involved=["tests/"],
            )

        monkeypatch.setattr(runner, "_check_unit_tests", fail_tests)
        report = runner.run_all()
        assert report["tests_status"] == "FAIL"
        assert report["overall_status"] == "FAIL"
        assert report["known_failures"]

    def test_warning_status_for_missing_market_data(self, health_tmp):
        report = SystemHealthRunner(
            reports_dir=health_tmp,
            pytest_args=FAST_PYTEST_ARGS,
            live_data_probe=True,
            live_scan_smoke=False,
            data_fetch_probe=lambda: "failed",
        ).run_all()
        assert report["data_fetch_status"] == "WARNING"
        if report["tests_status"] == "PASS" and report["analyst_reports_status"] == "PASS":
            assert report["overall_status"] in ("WARNING", "PASS")

    def test_secrets_masking_check(self):
        raw = "https://finnhub.io/api/v1?token=secretkey1234567890abcdef"
        masked = mask_secrets(raw)
        assert "secretkey1234567890abcdef" not in masked
        assert "***REDACTED***" in masked

    def test_analyst_reports_schema_check(self, health_tmp):
        report = SystemHealthRunner(
            reports_dir=health_tmp,
            pytest_args=FAST_PYTEST_ARGS,
            live_data_probe=False,
            live_scan_smoke=False,
        ).run_all()
        assert report["analyst_reports_status"] == "PASS"

    def test_analyst_reports_fail_when_desk_missing(self, health_tmp, monkeypatch):
        runner = SystemHealthRunner(
            reports_dir=health_tmp,
            pytest_args=FAST_PYTEST_ARGS,
            live_data_probe=False,
            live_scan_smoke=False,
        )

        def fail_schema():
            from src.app.system_health import CheckResult

            return CheckResult(
                name="analyst_reports_schema",
                passed=False,
                detail="missing research_board",
                error="research_board",
                files_involved=["src/opportunity/analyst_reports.py"],
            )

        monkeypatch.setattr(runner, "_check_analyst_reports_schema", fail_schema)
        report = runner.run_all()
        assert report["analyst_reports_status"] == "FAIL"
        assert report["overall_status"] == "FAIL"

    def test_fix_plan_reads_latest_report(self, health_tmp):
        run_system_check(
            reports_dir=health_tmp,
            pytest_args=FAST_PYTEST_ARGS,
            live_data_probe=False,
            live_scan_smoke=False,
        )
        latest = find_latest_health_report(health_tmp)
        assert latest is not None
        plan = generate_fix_plan(reports_dir=health_tmp)
        assert plan["status"] in ("healthy", "action_required", "warning", "missing_report")
        assert "safe_to_continue_building" in plan
        text = format_fix_plan(plan)
        assert "FIX PLAN" in text
        assert "Reproduce:" in text

    def test_fix_plan_missing_report(self, health_tmp):
        plan = generate_fix_plan(reports_dir=health_tmp)
        assert plan["status"] == "missing_report"
        assert plan["safe_to_continue_building"] is False
        assert "system-check" in plan["exact_reproduction_command"]

    def test_known_failure_in_report_when_import_fails(self, health_tmp, monkeypatch):
        runner = SystemHealthRunner(
            reports_dir=health_tmp,
            pytest_args=FAST_PYTEST_ARGS,
            live_data_probe=False,
            live_scan_smoke=False,
        )

        def fail_imports():
            from src.app.system_health import CheckResult

            return CheckResult(
                name="import_checks",
                passed=False,
                detail="forced failure",
                error="boom",
                reproduction="python -c import",
                files_involved=["src/"],
            )

        monkeypatch.setattr(runner, "_check_imports", fail_imports)
        report = runner.run_all()
        assert report["overall_status"] == "FAIL"
        assert report["known_failures"]
        assert "forced failure" in report["recommended_next_fix"]

    def test_markdown_report_content(self, health_tmp):
        report = run_system_check(
            reports_dir=health_tmp,
            pytest_args=FAST_PYTEST_ARGS,
            live_data_probe=False,
            live_scan_smoke=False,
        )
        md = Path(report["report_paths"]["markdown"]).read_text(encoding="utf-8")
        assert "System Health" in md
        assert "overall_status" in md or "Overall" in md
        assert "Recommended next fix" in md

    def test_health_json_is_valid_json(self, health_tmp):
        report = run_system_check(
            reports_dir=health_tmp,
            pytest_args=FAST_PYTEST_ARGS,
            live_data_probe=False,
            live_scan_smoke=False,
        )
        payload = json.loads(Path(report["report_paths"]["json"]).read_text(encoding="utf-8"))
        assert payload["engine"]
        assert payload["secrets_masking_status"] == "PASS"
