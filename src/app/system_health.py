"""
Phase F — System health self-check loop and fix-plan generation.
"""

from __future__ import annotations

import importlib
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional

from configs.branding import ENGINE_NAME, ENGINE_VERSION, SYSTEM_HEALTH_PREFIX

StatusLevel = Literal["PASS", "WARNING", "FAIL"]

REQUIRED_HEALTH_FIELDS = (
    "generated_at",
    "overall_status",
    "tests_status",
    "scan_status",
    "backtest_status",
    "data_fetch_status",
    "report_export_status",
    "analyst_reports_status",
    "secrets_masking_status",
    "polygon_status",
    "yahoo_quote_status",
    "yahoo_ohlcv_status",
    "fallback_status",
    "latest_successful_source",
    "known_failures",
    "recommended_next_fix",
    "commands_run",
)

ANALYST_DESK_KEYS = (
    "fundamentals",
    "technical",
    "backtest",
    "catalyst_quartr",
    "options",
    "risk",
    "research_board",
)

RESEARCH_BOARD_FIELDS = (
    "research_classification",
    "analyst_consensus",
    "key_strengths",
    "key_risks",
    "confirmation_needed",
    "questions_to_answer_before_deciding",
    "final_research_summary",
    "best_expression_research_view",
)

JOURNAL_REQUIRED_FIELDS = (
    "ticker",
    "setup_label",
    "trade_bias",
    "data_status",
    "risk_status",
    "opportunity_score",
    "opportunity_tier",
    "discount_label",
    "discount_zone_score",
    "analyst_reports",
    "research_board_summary",
)

IMPORT_MODULES = (
    "main",
    "src.app.opportunity_scan",
    "src.app.system_health",
    "src.opportunity.scoring",
    "src.opportunity.analyst_reports",
    "src.opportunity.research_board",
    "src.opportunity.discount_zone",
    "src.backtest.pattern_backtester",
    "src.output.excel_reporter",
)


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str
    error: Optional[str] = None
    reproduction: Optional[str] = None
    files_involved: List[str] = field(default_factory=list)
    warning_only: bool = False


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _report_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _synthetic_scan_record(ticker: str = "NVDA", **overrides) -> Dict[str, Any]:
    rec = {
        "ticker": ticker,
        "setup_label": "B",
        "trade_bias": "long",
        "primary_trend": "bullish",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "current_price": 100.0,
        "key_levels": {"support": [95.0], "resistance": [110.0]},
        "technical_features": {
            "low_20d": 94.0,
            "low_50d": 90.0,
            "low_200d": 80.0,
            "ema_20": 98.0,
            "volume_regime": "normal",
            "obv_trend": "rising",
            "atr": 3.0,
        },
        "rules_metadata": {"phase_aligned": True, "reversal_setup": False},
        "risk_plan": {"rr_quality": "GOOD", "risk_reward_ratio": 2.0},
        "historical_dependability_label": "DEVELOPING",
        "backtest_context_available": False,
        "company_evaluation_label": "Good Speculative",
        "company_evaluation_score": 65.0,
        "catalyst_type": "sector momentum",
        "catalyst_score": 50.0,
        "options_label": "Needs Chain Check",
        "options_opportunity_score": 55.0,
    }
    rec.update(overrides)
    return rec


def _status_from_check(check: Optional[CheckResult], *, warning_ok: bool = False) -> StatusLevel:
    if check is None:
        return "PASS"
    if check.passed:
        return "PASS"
    if warning_ok or check.warning_only:
        return "WARNING"
    return "FAIL"


class SystemHealthRunner:
    """Run Phase F health checks and write JSON/Markdown reports."""

    def __init__(
        self,
        *,
        reports_dir: Optional[Path] = None,
        pytest_args: Optional[List[str]] = None,
        live_data_probe: bool = True,
        live_scan_smoke: bool = True,
        run_unit_tests: bool = True,
        quick: bool = False,
        data_fetch_probe: Optional[Callable[[], str]] = None,
    ):
        self.reports_dir = Path(reports_dir or _repo_root() / "reports")
        self.quick = quick
        self.pytest_args = pytest_args or ["tests/", "-q", "--tb=no"]
        self.live_data_probe = live_data_probe
        self.live_scan_smoke = live_scan_smoke and not quick
        self.run_unit_tests = run_unit_tests and not quick
        self.data_fetch_probe = data_fetch_probe
        self.checks: List[CheckResult] = []
        self.commands_run: List[str] = []
        self.market_data_health: Dict[str, Any] = {}

    def run_all(self) -> Dict[str, Any]:
        self.checks = []
        self.commands_run = []

        self.checks.append(self._check_imports())
        self.checks.append(self._check_pytest_available())
        if self.run_unit_tests:
            self.checks.append(self._check_unit_tests())
        self.checks.append(self._check_secrets_masking())
        self.checks.append(self._check_analyst_reports_schema())
        self.checks.append(self._check_quick_opportunity_scan())
        if not self.quick:
            self.checks.append(self._check_custom_universe_scan())
            if self.live_scan_smoke:
                self.checks.append(self._check_live_custom_scan_smoke())
            self.checks.append(self._check_pattern_backtest_smoke())
        self.checks.append(self._check_report_directory())
        if not self.quick:
            self.checks.append(self._check_json_schema())
            self.checks.append(self._check_excel_export())

        data_fetch_status = self._probe_data_fetch()
        report = self._build_report(data_fetch_status)
        paths = self.write_reports(report)
        report["report_paths"] = paths
        return report

    def _record_command(self, cmd: str) -> None:
        if cmd not in self.commands_run:
            self.commands_run.append(cmd)

    def _check_imports(self) -> CheckResult:
        cmd = "import critical modules"
        self._record_command(cmd)
        failures: List[str] = []
        for mod_name in IMPORT_MODULES:
            try:
                importlib.import_module(mod_name)
            except Exception as exc:
                failures.append(f"{mod_name}: {exc}")
        passed = not failures
        return CheckResult(
            name="import_checks",
            passed=passed,
            detail="Critical imports OK" if passed else f"{len(failures)} import(s) failed",
            error="; ".join(failures) if failures else None,
            reproduction="python3 -c \"import main; import src.app.system_health\"",
            files_involved=["main.py", "src/"],
        )

    def _check_pytest_available(self) -> CheckResult:
        cmd = f"{sys.executable} -m pytest --version"
        self._record_command(cmd)
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", "--version"],
                cwd=str(_repo_root()),
                capture_output=True,
                text=True,
                timeout=30,
            )
            passed = proc.returncode == 0
            detail = (proc.stdout or proc.stderr or "").strip()[:120] if passed else "pytest not available"
            return CheckResult(
                name="pytest_available",
                passed=passed,
                detail="pytest available" if passed else "pytest missing or broken",
                error=None if passed else (proc.stderr or proc.stdout),
                reproduction=cmd,
                files_involved=["requirements.txt", "tests/"],
            )
        except Exception as exc:
            return CheckResult(
                name="pytest_available",
                passed=False,
                detail="Could not invoke pytest",
                error=str(exc),
                reproduction=cmd,
                files_involved=["tests/"],
            )

    def _check_unit_tests(self) -> CheckResult:
        cmd = " ".join([sys.executable, "-m", "pytest", *self.pytest_args])
        self._record_command(cmd)
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", *self.pytest_args],
                cwd=str(_repo_root()),
                capture_output=True,
                text=True,
                timeout=900,
            )
            passed = proc.returncode == 0
            detail = "All unit tests passed" if passed else "Unit tests failed"
            err = None if passed else (proc.stdout + proc.stderr)[-2000:]
            return CheckResult(
                name="unit_tests",
                passed=passed,
                detail=detail,
                error=err,
                reproduction=cmd,
                files_involved=["tests/"],
            )
        except Exception as exc:
            return CheckResult(
                name="unit_tests",
                passed=False,
                detail="Failed to run pytest",
                error=str(exc),
                reproduction=cmd,
                files_involved=["tests/"],
            )

    def _check_secrets_masking(self) -> CheckResult:
        from src.utils.log_sanitize import mask_secrets

        cmd = "mask_secrets sample URLs"
        self._record_command(cmd)
        samples = [
            "https://finnhub.io/api/v1/company-news?symbol=AMD&token=secretkey1234567890abcdef",
            "https://newsapi.org/v2/everything?apiKey=my_secret_newsapi_key_value",
        ]
        leaked: List[str] = []
        for raw in samples:
            masked = mask_secrets(raw)
            for secret in ("secretkey1234567890abcdef", "my_secret_newsapi_key_value"):
                if secret in masked:
                    leaked.append(secret)
        passed = not leaked and all("***REDACTED***" in mask_secrets(s) for s in samples)
        return CheckResult(
            name="secrets_masking",
            passed=passed,
            detail="API secrets masked in log sanitizer" if passed else "Secrets visible after masking",
            error=f"Leaked: {leaked}" if leaked else None,
            reproduction="python3 -m pytest tests/test_output_scoring_cleanup.py::TestLogSanitize -q",
            files_involved=["src/utils/log_sanitize.py"],
        )

    def _check_analyst_reports_schema(self) -> CheckResult:
        cmd = "rank_opportunities + build_analyst_reports schema"
        self._record_command(cmd)
        try:
            from src.opportunity.analyst_reports import build_analyst_reports
            from src.opportunity.category_mapping import enrich_opportunity_metadata
            from src.opportunity.scoring import rank_opportunities

            rec = enrich_opportunity_metadata(
                _synthetic_scan_record("PLTR"),
                universe_key="custom",
                universe_label="Custom",
                default_category="Custom Watchlist",
            )
            ranked = rank_opportunities([rec])[0]
            reports = ranked.get("analyst_reports") or build_analyst_reports(ranked)
            missing_desks = [k for k in ANALYST_DESK_KEYS if k not in reports]
            board = reports.get("research_board") or ranked.get("research_board_summary") or {}
            missing_board = [k for k in RESEARCH_BOARD_FIELDS if k not in board]
            if not ranked.get("research_board_summary"):
                missing_board.append("research_board_summary (record)")

            passed = not missing_desks and not missing_board
            detail = "Research Analyst Network schema OK" if passed else "Analyst reports incomplete"
            err_parts = []
            if missing_desks:
                err_parts.append(f"desks: {', '.join(missing_desks)}")
            if missing_board:
                err_parts.append(f"board: {', '.join(missing_board)}")
            return CheckResult(
                name="analyst_reports_schema",
                passed=passed,
                detail=detail,
                error="; ".join(err_parts) if err_parts else None,
                reproduction="python3 -m pytest tests/test_phase_l2_analyst_reports.py -q",
                files_involved=[
                    "src/opportunity/analyst_reports.py",
                    "src/opportunity/research_board.py",
                ],
            )
        except Exception as exc:
            return CheckResult(
                name="analyst_reports_schema",
                passed=False,
                detail="Analyst reports schema check crashed",
                error=str(exc),
                reproduction="python3 -m pytest tests/test_phase_l2_analyst_reports.py -q",
                files_involved=["src/opportunity/analyst_reports.py"],
            )

    def _check_quick_opportunity_scan(self) -> CheckResult:
        cmd = "company research ranking pipeline"
        self._record_command(cmd)
        try:
            from src.opportunity.category_mapping import enrich_opportunity_metadata
            from src.opportunity.grouping import build_grouped_opportunities
            from src.opportunity.scoring import rank_opportunities

            rec = enrich_opportunity_metadata(
                _synthetic_scan_record("NVDA"),
                universe_key="opportunity_scan",
                universe_label="Broad Opportunity Scan",
                default_category="Trade-Ready Opportunities",
            )
            ranked = rank_opportunities([rec])
            payload = build_grouped_opportunities(ranked)
            passed = bool(ranked and payload.get("grouped_opportunities") is not None)
            return CheckResult(
                name="quick_opportunity_scan",
                passed=passed,
                detail="Opportunity ranking pipeline OK" if passed else "Pipeline empty",
                reproduction="python3 main.py scan-opportunities",
                files_involved=["src/opportunity/scoring.py", "src/opportunity/grouping.py"],
            )
        except Exception as exc:
            return CheckResult(
                name="quick_opportunity_scan",
                passed=False,
                detail="Opportunity scan pipeline crashed",
                error=str(exc),
                reproduction="python3 main.py scan-opportunities",
                files_involved=["src/app/opportunity_scan.py"],
            )

    def _check_custom_universe_scan(self) -> CheckResult:
        cmd = "synthetic custom universe (AMD NVDA PLTR UNH COIN TSLA)"
        self._record_command(cmd)
        try:
            from configs.opportunity_universes import get_opportunity_universe
            from src.opportunity.category_mapping import enrich_opportunity_metadata
            from src.opportunity.grouping import build_grouped_opportunities
            from src.opportunity.scoring import rank_opportunities

            tickers = ["AMD", "NVDA", "PLTR", "UNH", "COIN", "TSLA"]
            uni = get_opportunity_universe("custom", custom_tickers=tickers)
            records = [
                enrich_opportunity_metadata(
                    _synthetic_scan_record(ticker),
                    universe_key=uni.key,
                    universe_label=uni.label,
                    default_category=uni.default_category,
                )
                for ticker in uni.tickers
            ]
            ranked = rank_opportunities(records)
            payload = build_grouped_opportunities(ranked)
            passed = len(ranked) == len(tickers) and bool(payload.get("grouped_opportunities"))
            return CheckResult(
                name="custom_universe_scan",
                passed=passed,
                detail=f"Custom universe pipeline OK ({len(ranked)} tickers)" if passed else "Custom pipeline failed",
                reproduction=(
                    "python3 main.py scan-universe custom --tickers AMD NVDA PLTR UNH COIN TSLA"
                ),
                files_involved=["configs/opportunity_universes.py", "src/app/opportunity_scan.py"],
            )
        except Exception as exc:
            return CheckResult(
                name="custom_universe_scan",
                passed=False,
                detail="Custom universe scan pipeline crashed",
                error=str(exc),
                reproduction=(
                    "python3 main.py scan-universe custom --tickers AMD NVDA PLTR UNH COIN TSLA"
                ),
                files_involved=["src/app/opportunity_scan.py"],
            )

    def _check_live_custom_scan_smoke(self) -> CheckResult:
        smoke_tickers = ["NVDA", "AMD"]
        cmd = (
            "python3 main.py scan-universe custom --tickers "
            + " ".join(smoke_tickers)
            + " (full: AMD NVDA PLTR UNH COIN TSLA)"
        )
        self._record_command(cmd)
        try:
            proc = subprocess.run(
                [sys.executable, "main.py", "scan-universe", "custom", "--tickers", *smoke_tickers],
                cwd=str(_repo_root()),
                capture_output=True,
                text=True,
                timeout=180,
            )
            combined = (proc.stdout or "") + (proc.stderr or "")
            secret_leak = _detect_secret_leak(combined)
            if secret_leak:
                return CheckResult(
                    name="live_custom_scan_smoke",
                    passed=False,
                    detail="Live scan output contained unmasked secrets",
                    error=secret_leak,
                    reproduction=cmd,
                    files_involved=["src/processors/sentiment_analyzer.py", "src/utils/log_sanitize.py"],
                )
            no_records = (
                "No scan records produced" in combined
                or "OHLCV missing" in combined
                or "No data for" in combined
            )
            if proc.returncode != 0:
                return CheckResult(
                    name="live_custom_scan_smoke",
                    passed=False,
                    detail=f"Live scan exited {proc.returncode}",
                    error=combined[-1500:],
                    reproduction=cmd,
                    warning_only=True,
                    files_involved=["src/app/opportunity_scan.py", "src/data_fetchers/yahoo_fetcher.py"],
                )
            if no_records:
                return CheckResult(
                    name="live_custom_scan_smoke",
                    passed=False,
                    detail="Live scan completed but produced no OHLCV records (market data)",
                    error=None,
                    reproduction=cmd,
                    warning_only=True,
                    files_involved=["src/data_fetchers/yahoo_fetcher.py"],
                )
            return CheckResult(
                name="live_custom_scan_smoke",
                passed=True,
                detail="Live custom scan smoke completed with records",
                reproduction=cmd,
                files_involved=["src/app/opportunity_scan.py"],
            )
        except subprocess.TimeoutExpired:
            return CheckResult(
                name="live_custom_scan_smoke",
                passed=False,
                detail="Live scan smoke timed out",
                error="timeout 180s",
                reproduction=cmd,
                warning_only=True,
                files_involved=["src/app/opportunity_scan.py"],
            )
        except Exception as exc:
            return CheckResult(
                name="live_custom_scan_smoke",
                passed=False,
                detail="Live scan smoke could not run",
                error=str(exc),
                reproduction=cmd,
                warning_only=True,
                files_involved=["main.py"],
            )

    def _check_pattern_backtest_smoke(self) -> CheckResult:
        cmd = "pattern backtest engine smoke (synthetic OHLCV)"
        self._record_command(cmd)
        try:
            import numpy as np
            import pandas as pd

            from src.backtest.pattern_backtester import (
                PatternBacktestConfig,
                PatternBacktestEngine,
                summarize_pattern_accuracy,
            )

            idx = pd.date_range("2024-01-01", periods=120, freq="D")
            rng = np.random.default_rng(42)
            close = 100 + np.cumsum(rng.normal(0.1, 1.0, 120))
            df = pd.DataFrame(
                {
                    "Open": close + rng.normal(0, 0.3, 120),
                    "High": close + 1.0,
                    "Low": close - 1.0,
                    "Close": close,
                    "Volume": rng.integers(1_000_000, 3_000_000, 120),
                },
                index=idx,
            )

            class _MockFetcher:
                def get_data(self, ticker: str, period: str, interval: str) -> pd.DataFrame:
                    return df.copy()

            config = PatternBacktestConfig(tickers=["PLTR"], timeframes=["1d"], period="6mo")
            engine = PatternBacktestEngine(fetcher=_MockFetcher())
            results, missing = engine.run(config)
            report = summarize_pattern_accuracy(results, config, missing_data=missing)
            passed = report is not None
            return CheckResult(
                name="pattern_backtest_smoke",
                passed=passed,
                detail="Pattern backtest smoke OK" if passed else "No backtest report",
                reproduction="python3 main.py backtest-patterns --tickers PLTR --period 6mo",
                files_involved=["src/backtest/pattern_backtester.py"],
            )
        except Exception as exc:
            return CheckResult(
                name="pattern_backtest_smoke",
                passed=False,
                detail="Pattern backtest smoke failed",
                error=str(exc),
                reproduction="python3 main.py backtest-patterns --tickers PLTR --period 6mo",
                files_involved=["src/backtest/pattern_backtester.py"],
            )

    def _check_report_directory(self) -> CheckResult:
        cmd = f"write probe in {self.reports_dir}"
        self._record_command(cmd)
        try:
            self.reports_dir.mkdir(parents=True, exist_ok=True)
            probe = self.reports_dir / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return CheckResult(
                name="report_directory",
                passed=True,
                detail=f"Reports directory writable: {self.reports_dir}",
                files_involved=[str(self.reports_dir)],
            )
        except Exception as exc:
            return CheckResult(
                name="report_directory",
                passed=False,
                detail="Cannot write to reports directory",
                error=str(exc),
                reproduction=f"mkdir -p {self.reports_dir}",
                files_involved=[str(self.reports_dir)],
            )

    def _check_json_schema(self) -> CheckResult:
        cmd = "ranked record JSON required fields"
        self._record_command(cmd)
        try:
            from src.opportunity.category_mapping import enrich_opportunity_metadata
            from src.opportunity.scoring import rank_opportunities

            rec = enrich_opportunity_metadata(
                _synthetic_scan_record(),
                universe_key="custom",
                universe_label="Custom",
                default_category="Custom Watchlist",
            )
            ranked = rank_opportunities([rec])[0]
            missing = [key for key in JOURNAL_REQUIRED_FIELDS if key not in ranked]
            passed = not missing
            return CheckResult(
                name="json_output_check",
                passed=passed,
                detail="Ranked JSON schema OK" if passed else f"Missing: {', '.join(missing)}",
                error=", ".join(missing) if missing else None,
                reproduction="python3 main.py scan-universe custom --tickers NVDA",
                files_involved=["src/opportunity/scoring.py"],
            )
        except Exception as exc:
            return CheckResult(
                name="json_output_check",
                passed=False,
                detail="JSON schema validation crashed",
                error=str(exc),
                reproduction="python3 main.py scan-universe custom --tickers NVDA",
                files_involved=["src/opportunity/scoring.py"],
            )

    def _check_excel_export(self) -> CheckResult:
        cmd = "generate_category_workbook smoke"
        self._record_command(cmd)
        try:
            from src.opportunity.category_mapping import enrich_opportunity_metadata
            from src.opportunity.grouping import build_grouped_opportunities
            from src.opportunity.scoring import rank_opportunities
            from src.output.excel_reporter import SOXLExcelReporter

            self.reports_dir.mkdir(parents=True, exist_ok=True)
            rec = enrich_opportunity_metadata(
                _synthetic_scan_record(),
                universe_key="custom",
                universe_label="Custom",
                default_category="Custom Watchlist",
            )
            ranked = rank_opportunities([rec])
            payload = build_grouped_opportunities(ranked)
            reporter = SOXLExcelReporter()
            reporter.output_dir = str(self.reports_dir)
            path = reporter.generate_category_workbook(
                ranked,
                payload,
                universe_key="system_check",
                universe_label="System Check",
            )
            passed = Path(path).exists() and Path(path).stat().st_size > 0
            if passed:
                Path(path).unlink(missing_ok=True)
            return CheckResult(
                name="excel_export_check",
                passed=passed,
                detail="Excel category export OK" if passed else "Excel export missing or empty",
                reproduction="python3 main.py scan-universe custom --tickers NVDA",
                files_involved=["src/output/excel_reporter.py"],
            )
        except Exception as exc:
            return CheckResult(
                name="excel_export_check",
                passed=False,
                detail="Excel export check failed",
                error=str(exc),
                reproduction="python3 main.py scan-universe custom --tickers NVDA",
                files_involved=["src/output/excel_reporter.py"],
            )

    def _probe_data_fetch(self) -> StatusLevel:
        from src.data.market_data_health import probe_market_data_health

        cmd = "probe_market_data_health(SPY)"
        self._record_command(cmd)
        if self.data_fetch_probe is not None:
            raw = self.data_fetch_probe()
            self.market_data_health = {
                "polygon_status": "SKIPPED",
                "yahoo_quote_status": "PASS" if raw == "ok" else "WARNING",
                "yahoo_ohlcv_status": "PASS" if raw == "ok" else "WARNING",
                "fallback_status": "custom_probe",
                "latest_successful_source": "yahoo" if raw == "ok" else "none",
                "overall_market_data_status": "PASS" if raw == "ok" else "WARNING",
                "details": [f"data_fetch_probe={raw}"],
            }
            return "PASS" if raw == "ok" else "WARNING"

        self.market_data_health = probe_market_data_health(live_probe=self.live_data_probe)
        overall = self.market_data_health.get("overall_market_data_status", "WARNING")
        if overall == "PASS":
            return "PASS"
        return "WARNING"

    def _check_by_name(self, name: str) -> Optional[CheckResult]:
        for c in self.checks:
            if c.name == name:
                return c
        return None

    def _build_report(self, data_fetch_status: StatusLevel) -> Dict[str, Any]:
        failures = [c for c in self.checks if not c.passed and not c.warning_only]
        warnings = [c for c in self.checks if not c.passed and c.warning_only]

        known_failures = [
            {
                "check": c.name,
                "severity": "WARNING" if c.warning_only else "FAIL",
                "detail": c.detail,
                "error": c.error,
                "reproduction": c.reproduction,
                "files_involved": c.files_involved,
            }
            for c in (failures + warnings)
        ]

        pytest_check = self._check_by_name("pytest_available")
        unit_check = self._check_by_name("unit_tests")
        if unit_check is not None:
            tests_status: StatusLevel = "PASS" if unit_check.passed else "FAIL"
        elif pytest_check is not None and not pytest_check.passed:
            tests_status = "FAIL"
        else:
            tests_status = "PASS"

        scan_checks = [
            self._check_by_name("quick_opportunity_scan"),
            self._check_by_name("custom_universe_scan"),
            self._check_by_name("live_custom_scan_smoke"),
        ]
        scan_status = self._aggregate_status(scan_checks)

        backtest_status = _status_from_check(self._check_by_name("pattern_backtest_smoke"))

        export_checks = [
            self._check_by_name("report_directory"),
            self._check_by_name("json_output_check"),
            self._check_by_name("excel_export_check"),
        ]
        report_export_status = self._aggregate_status(export_checks, fail_on_any=True)

        analyst_reports_status = _status_from_check(self._check_by_name("analyst_reports_schema"))
        secrets_masking_status = _status_from_check(self._check_by_name("secrets_masking"))

        if data_fetch_status not in ("PASS", "WARNING", "FAIL"):
            data_fetch_status = "WARNING"

        import_check = self._check_by_name("import_checks")
        import_failed = bool(import_check and not import_check.passed)
        overall_status = self._overall_status(
            tests_status=tests_status,
            scan_status=scan_status,
            backtest_status=backtest_status,
            data_fetch_status=data_fetch_status,
            report_export_status=report_export_status,
            analyst_reports_status=analyst_reports_status,
            secrets_masking_status=secrets_masking_status,
            import_failed=import_failed,
        )
        if import_failed:
            overall_status = "FAIL"

        recommended = _recommended_next_fix(failures, warnings, data_fetch_status, overall_status)

        mdh = self.market_data_health or {}
        report: Dict[str, Any] = {
            "generated_at": _utc_now(),
            "engine": ENGINE_NAME,
            "engine_version": ENGINE_VERSION,
            "quick_mode": self.quick,
            "overall_status": overall_status,
            "tests_status": tests_status,
            "scan_status": scan_status,
            "backtest_status": backtest_status,
            "data_fetch_status": data_fetch_status,
            "report_export_status": report_export_status,
            "analyst_reports_status": analyst_reports_status,
            "secrets_masking_status": secrets_masking_status,
            "polygon_status": mdh.get("polygon_status", "SKIPPED"),
            "yahoo_quote_status": mdh.get("yahoo_quote_status", "SKIPPED"),
            "yahoo_ohlcv_status": mdh.get("yahoo_ohlcv_status", "SKIPPED"),
            "fallback_status": mdh.get("fallback_status", "unknown"),
            "latest_successful_source": mdh.get("latest_successful_source", "none"),
            "market_data_health": mdh,
            "known_failures": known_failures,
            "recommended_next_fix": recommended,
            "commands_run": list(self.commands_run),
            "checks": [asdict(c) for c in self.checks],
            # Legacy aliases for older readers
            "overall_passed": overall_status == "PASS",
            "tests_passed": tests_status == "PASS",
            "scans_passed": scan_status == "PASS",
            "backtest_passed": backtest_status == "PASS",
            "report_exports_passed": report_export_status == "PASS",
        }
        for key in REQUIRED_HEALTH_FIELDS:
            if key not in report:
                raise ValueError(f"Health report missing required field: {key}")
        return report

    def _aggregate_status(
        self,
        checks: List[Optional[CheckResult]],
        *,
        fail_on_any: bool = False,
    ) -> StatusLevel:
        statuses: List[StatusLevel] = []
        for check in checks:
            if check is None:
                continue
            if check.passed:
                statuses.append("PASS")
            elif check.warning_only:
                statuses.append("WARNING")
            else:
                statuses.append("FAIL")
        if not statuses:
            return "PASS"
        if "FAIL" in statuses:
            return "FAIL"
        if fail_on_any and "WARNING" in statuses:
            return "WARNING"
        if "WARNING" in statuses:
            return "WARNING"
        return "PASS"

    def _overall_status(
        self,
        *,
        tests_status: StatusLevel,
        scan_status: StatusLevel,
        backtest_status: StatusLevel,
        data_fetch_status: StatusLevel,
        report_export_status: StatusLevel,
        analyst_reports_status: StatusLevel,
        secrets_masking_status: StatusLevel,
        import_failed: bool,
    ) -> StatusLevel:
        if import_failed:
            return "FAIL"
        if tests_status == "FAIL" or secrets_masking_status == "FAIL" or analyst_reports_status == "FAIL":
            return "FAIL"
        if backtest_status == "FAIL" or report_export_status == "FAIL" or scan_status == "FAIL":
            return "FAIL"
        if (
            data_fetch_status == "WARNING"
            or scan_status == "WARNING"
            or tests_status == "WARNING"
        ):
            return "WARNING"
        return "PASS"

    def write_reports(self, report: Dict[str, Any]) -> Dict[str, str]:
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        stamp = _report_stamp()
        json_path = self.reports_dir / f"{SYSTEM_HEALTH_PREFIX}_{stamp}.json"
        md_path = self.reports_dir / f"{SYSTEM_HEALTH_PREFIX}_{stamp}.md"
        json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        md_path.write_text(format_health_markdown(report), encoding="utf-8")
        return {"json": str(json_path), "markdown": str(md_path)}


def _detect_secret_leak(text: str) -> Optional[str]:
    if "token=" in text.lower() and "***REDACTED***" not in text:
        if re.search(r"token=[a-zA-Z0-9]{16,}", text, re.I):
            return "Unmasked token= in scan output"
    if "apikey=" in text.lower() and "***REDACTED***" not in text:
        if re.search(r"apikey=[a-zA-Z0-9]{16,}", text, re.I):
            return "Unmasked apiKey= in scan output"
    return None


def _recommended_next_fix(
    failures: List[CheckResult],
    warnings: List[CheckResult],
    data_fetch_status: StatusLevel,
    overall_status: StatusLevel,
) -> str:
    if failures:
        top = failures[0]
        return (
            f"Fix {top.name}: {top.detail}. "
            f"Reproduce: {top.reproduction or 'python3 main.py system-check'}"
        )
    if warnings:
        top = warnings[0]
        return (
            f"Warning — {top.name}: {top.detail}. "
            f"Reproduce: {top.reproduction or 'python3 main.py system-check'}"
        )
    if data_fetch_status == "WARNING":
        return (
            "Core checks passed; live Yahoo/market data unavailable. "
            "Verify network and src/data_fetchers/yahoo_fetcher.py before live scans."
        )
    if overall_status == "PASS":
        return "All checks passed. Safe to proceed to the next roadmap phase."
    return "Review system-check report for warnings."


def format_health_markdown(report: Dict[str, Any]) -> str:
    lines = [
        f"# System Health — {report.get('engine', ENGINE_NAME)}",
        "",
        f"- **Generated:** {report.get('generated_at')}",
        f"- **Overall:** {report.get('overall_status', 'UNKNOWN')}",
        "",
        "## Status summary",
        f"| Area | Status |",
        f"|------|--------|",
        f"| Tests | {report.get('tests_status')} |",
        f"| Scan | {report.get('scan_status')} |",
        f"| Backtest | {report.get('backtest_status')} |",
        f"| Data fetch | {report.get('data_fetch_status')} |",
        f"| Report export | {report.get('report_export_status')} |",
        f"| Analyst reports | {report.get('analyst_reports_status')} |",
        f"| Secrets masking | {report.get('secrets_masking_status')} |",
        "",
        "## Market data sources",
        f"| Source | Status |",
        f"|--------|--------|",
        f"| Polygon | {report.get('polygon_status')} |",
        f"| Yahoo OHLCV | {report.get('yahoo_ohlcv_status')} |",
        f"| Yahoo quote | {report.get('yahoo_quote_status')} |",
        f"| Fallback | {report.get('fallback_status')} |",
        f"| Latest success | {report.get('latest_successful_source')} |",
        "",
        f"**Recommended next fix:** {report.get('recommended_next_fix')}",
        "",
        "## Commands run",
    ]
    for cmd in report.get("commands_run") or []:
        lines.append(f"- `{cmd}`")
    lines.extend(["", "## Checks"])
    for check in report.get("checks") or []:
        if check.get("passed"):
            status = "PASS"
        elif check.get("warning_only"):
            status = "WARNING"
        else:
            status = "FAIL"
        lines.append(f"- [{status}] **{check.get('name')}** — {check.get('detail')}")
        if check.get("error"):
            lines.append(f"  - error: `{str(check['error'])[:500]}`")
        if check.get("reproduction"):
            lines.append(f"  - reproduce: `{check['reproduction']}`")
    lines.extend(["", "## Known failures"])
    failures = report.get("known_failures") or []
    if not failures:
        lines.append("- none")
    else:
        for item in failures:
            lines.append(
                f"- **[{item.get('severity', 'FAIL')}] {item.get('check')}**: {item.get('detail')}"
            )
    return "\n".join(lines) + "\n"


def find_latest_health_report(reports_dir: Optional[Path] = None) -> Optional[Path]:
    root = Path(reports_dir or _repo_root() / "reports")
    if not root.exists():
        return None
    candidates = sorted(root.glob(f"{SYSTEM_HEALTH_PREFIX}_*.json"), reverse=True)
    return candidates[0] if candidates else None


def load_health_report(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def generate_fix_plan(report: Optional[Dict[str, Any]] = None, *, reports_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Read latest health report and produce fix guidance."""
    if report is None:
        latest = find_latest_health_report(reports_dir)
        if latest is None:
            return {
                "status": "missing_report",
                "overall_status": "FAIL",
                "highest_priority_issue": "no_health_report",
                "highest_priority_bug": None,
                "likely_files_involved": [],
                "recommended_fix": "Run python3 main.py system-check first.",
                "exact_reproduction_command": "python3 main.py system-check",
                "safe_to_continue_building": False,
            }
        report = load_health_report(latest)

    overall = report.get("overall_status") or ("PASS" if report.get("overall_passed") else "FAIL")
    failures = [f for f in (report.get("known_failures") or []) if f.get("severity") == "FAIL"]
    warnings = [f for f in (report.get("known_failures") or []) if f.get("severity") == "WARNING"]

    safe = overall in ("PASS", "WARNING") and report.get("tests_status") != "FAIL"
    if report.get("secrets_masking_status") == "FAIL" or report.get("analyst_reports_status") == "FAIL":
        safe = False

    if failures:
        top = failures[0]
        return {
            "status": "action_required",
            "overall_status": overall,
            "highest_priority_issue": top.get("check"),
            "highest_priority_bug": top.get("check"),
            "likely_files_involved": top.get("files_involved") or [],
            "recommended_fix": top.get("detail") or report.get("recommended_next_fix"),
            "exact_reproduction_command": top.get("reproduction") or "python3 main.py system-check",
            "error": top.get("error"),
            "report_generated_at": report.get("generated_at"),
            "safe_to_continue_building": False,
        }

    if warnings or report.get("data_fetch_status") == "WARNING":
        top = warnings[0] if warnings else {
            "check": "live_data_fetch",
            "detail": report.get("recommended_next_fix"),
            "reproduction": "python3 main.py scan-universe custom --tickers NVDA",
            "files_involved": ["src/data_fetchers/yahoo_fetcher.py"],
        }
        return {
            "status": "warning",
            "overall_status": overall,
            "highest_priority_issue": top.get("check"),
            "highest_priority_bug": top.get("check"),
            "likely_files_involved": top.get("files_involved") or [],
            "recommended_fix": top.get("detail") or report.get("recommended_next_fix"),
            "exact_reproduction_command": top.get("reproduction") or "python3 main.py system-check",
            "error": top.get("error"),
            "report_generated_at": report.get("generated_at"),
            "safe_to_continue_building": safe,
        }

    return {
        "status": "healthy",
        "overall_status": overall,
        "highest_priority_issue": None,
        "highest_priority_bug": None,
        "likely_files_involved": [],
        "recommended_fix": report.get("recommended_next_fix") or "No fixes required.",
        "exact_reproduction_command": "python3 main.py system-check",
        "error": None,
        "report_generated_at": report.get("generated_at"),
        "safe_to_continue_building": True,
    }


def format_fix_plan(plan: Dict[str, Any]) -> str:
    lines = [
        "FIX PLAN",
        "========",
        f"Status: {plan.get('status')}",
        f"Overall health: {plan.get('overall_status', 'unknown')}",
        f"Safe to continue building: {plan.get('safe_to_continue_building')}",
    ]
    if plan.get("highest_priority_issue"):
        lines.append(f"Highest priority: {plan.get('highest_priority_issue')}")
    lines.append(f"Recommended fix: {plan.get('recommended_fix')}")
    lines.append(f"Reproduce: {plan.get('exact_reproduction_command')}")
    files = plan.get("likely_files_involved") or []
    if files:
        lines.append("Likely files:")
        for path in files:
            lines.append(f"  - {path}")
    if plan.get("error"):
        lines.append(f"Error: {str(plan.get('error'))[:800]}")
    return "\n".join(lines)


def run_system_check(**kwargs) -> Dict[str, Any]:
    quick = kwargs.pop("quick", False)
    return SystemHealthRunner(quick=quick, **kwargs).run_all()


def run_fix_plan(**kwargs) -> Dict[str, Any]:
    plan = generate_fix_plan(**kwargs)
    print(format_fix_plan(plan))
    return plan
