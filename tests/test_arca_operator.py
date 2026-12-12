"""The operator must stop before registering on a bad check, and report failures as they are."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd
import pytest

from src.arca_mcp import research_operator as operator
from src.arca_mcp import tools
from src.research import experiment_registry as registry

ROOT = Path(__file__).parents[1]
SPEC = ROOT / "reports/futures/trade_first/mnq_htf_discovery/v1/STRATEGY_SPECIFICATIONS.md"
needs_data = pytest.mark.skipif(not SPEC.exists(), reason="Admitted development evidence is not on this machine")
REQUEST = dict(market="MNQ", family="TREND_PULLBACK", timeframe_minutes=5, exit_rule="3R", entry="RESTING", hypothesis="A test hypothesis written before results.", approved=True)
JOB = "a" * 24


def code_of(call, *args, **kwargs):
    with pytest.raises(tools.ArcaToolError) as refused:
        call(*args, **kwargs)
    return refused.value.code


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "PATH", tmp_path / "registry.jsonl")
    monkeypatch.setattr(tools, "MCP_FOLDER", tmp_path / "reports/futures/claude_research/mcp_v1")
    monkeypatch.setattr(tools, "ROOT", tmp_path)
    monkeypatch.setattr(operator, "service_status", lambda: {"reachable": False, "detail": "test"})
    return tmp_path


def binding(**changes):
    return {"scheduled_sessions": ["d1", "d2", "d3"], "admitted_sessions": ["d1", "d2"], "excluded_sessions": [{"session_end_date": "d3", "reason": "early close"}], "roll_sessions": ["d2"], "sha256": "x", **changes}


def bars(sessions=("2025-05-01", "2025-05-02"), minutes=390):
    rows = []
    for day in sessions:
        start = pd.Timestamp(f"{day} 09:30", tz="America/New_York")
        for i in range(minutes):
            stamp = start + pd.Timedelta(minutes=i)
            rows.append({"session_end_date": day, "bar_start_et": stamp, "bar_start_utc": stamp.tz_convert("UTC"), "open": 100., "high": 101., "low": 99., "close": 100.5, "selected_contract": "MNQM5"})
    return pd.DataFrame(rows)


def problems_in(frame):
    return operator.bar_coverage(frame, {"admitted_sessions": ["2025-05-01", "2025-05-02"]})["problems"]


def test_record_coverage_passes_a_clean_window():
    report = operator.record_coverage(binding(), ["d1", "d2"])
    assert report["problems"] == [] and report["roll_sessions_skipped_in_window"] == ["d2"] and report["excluded_sessions"] == {"d3": "early close"}


@pytest.mark.parametrize("info,window", [(binding(admitted_sessions=["d1", "d2", "d9"]), ["d1"]), (binding(excluded_sessions=[]), ["d1"]), (binding(), ["d1", "d8"]), (binding(), ["d3"])])
def test_record_coverage_reports_gaps_in_the_records(info, window):
    assert operator.record_coverage(info, window)["problems"]


def test_clean_bars_pass():
    report = operator.bar_coverage(bars(), {"admitted_sessions": ["2025-05-01", "2025-05-02"]})
    assert report["result"] == "PASSED" and report["rows"] == 780 and report["contracts"] == ["MNQM5"]


def test_bar_coverage_finds_each_kind_of_defect():
    clean = bars()
    assert any("do not have 390" in p and "have a gap" not in p for p in problems_in(clean.drop(index=[5])))
    assert any("have a gap" in p for p in problems_in(clean.drop(index=[5])))
    assert any("duplicate" in p for p in problems_in(pd.concat([clean, clean.iloc[[0]]])))
    assert any("differ from the admitted" in p for p in problems_in(clean[clean.session_end_date == "2025-05-01"]))
    mixed = clean.copy()
    mixed.loc[0, "selected_contract"] = "MNQU5"
    assert any("mix contracts" in p for p in problems_in(mixed))
    negative = clean.copy()
    negative.loc[3, "close"] = -1.
    assert any("non-positive" in p for p in problems_in(negative))
    inverted = clean.copy()
    inverted.loc[3, "high"] = 90.
    assert any("does not contain" in p for p in problems_in(inverted))


def test_approval_is_required_and_nothing_is_written(isolated):
    assert code_of(operator.arca_operator_start, **{**REQUEST, "approved": False}) == "APPROVAL_REQUIRED"
    assert registry.read_registry() == []


@needs_data
@pytest.mark.parametrize("patch,code", [("_active_job", "ENGINE_BUSY"), ("_controller_busy", "ENGINE_BUSY")])
def test_a_busy_engine_registers_nothing(isolated, monkeypatch, patch, code):
    monkeypatch.setattr(tools, patch, lambda: "busy")
    assert code_of(operator.arca_operator_start, **REQUEST) == code
    assert registry.read_registry() == [] and not tools.MCP_FOLDER.exists()


@needs_data
def test_an_enabled_broker_registers_nothing(isolated, monkeypatch):
    monkeypatch.setattr(operator, "service_status", lambda: {"reachable": True, "broker_enabled": True})
    assert code_of(operator.arca_operator_start, **REQUEST) == "BROKER_ENABLED"
    assert registry.read_registry() == []


@needs_data
def test_a_failed_coverage_record_registers_nothing(isolated, monkeypatch):
    monkeypatch.setattr(operator, "record_coverage", lambda info, window: {"problems": ["a gap"]})
    assert code_of(operator.arca_operator_start, **REQUEST) == "COVERAGE_FAILED"
    assert registry.read_registry() == [] and not tools.MCP_FOLDER.exists()


@needs_data
def test_reserved_dates_are_refused_before_anything_else(isolated):
    assert code_of(operator.arca_operator_start, **{**REQUEST, "date_from": "2023-12-01", "date_to": "2024-02-01"}) == "RESERVED_DATA"
    assert registry.read_registry() == []


@needs_data
def test_a_worker_that_cannot_start_is_reported_and_the_trial_stays_counted(isolated, monkeypatch):
    def refuse(*args):
        raise tools.ArcaToolError("ENGINE_BUSY", "apiKey=abcdefghijklmnopqrstuvwxyz123456 busy")
    def register(*args):
        (tools.MCP_FOLDER / JOB).mkdir(parents=True)
        return {"job_id": JOB, "strategy_id": "TF-TEST", "plan_sha256": "p" * 64, "window": {"from": "a", "to": "b", "evaluation_sessions": 179}}
    monkeypatch.setattr(tools, "arca_register_experiment", register)
    monkeypatch.setattr(tools, "arca_run_development_backtest", refuse)
    result = operator.arca_operator_start(**REQUEST)
    assert result["state"] == "start_failed" and result["counted_trial"] is True and "abcdefghijkl" not in json.dumps(result)
    saved = tools._read(operator._operator_path(JOB))
    assert [s["status"] for s in saved["steps"]] == ["passed", "passed", "failed"] and saved["tradingview_used"] is False


def make_job(state, log="", **fields):
    folder = tools.MCP_FOLDER / JOB
    folder.mkdir(parents=True)
    (folder / "registration.json").write_text(json.dumps({"plan_sha256": "p" * 64}))
    (folder / "job.json").write_text(json.dumps({"job_id": JOB, "state": state, "pid": None, "max_seconds": 300, "started_at": "2026-11-02T00:00:00+00:00", **fields}))
    (folder / "worker.log").write_text(log)
    return folder


def test_a_failed_job_reports_its_detail_and_masked_log(isolated):
    make_job("failed", log="Traceback\napiKey=abcdefghijklmnopqrstuvwxyz123456\nValueError: bad\n", detail="Bar coverage failed")
    view = operator.arca_operator_inspect(JOB)
    assert view["failure"]["detail"] == "Bar coverage failed" and view["failure"]["outcome_recorded"] is False
    assert "ValueError: bad" in view["failure"]["worker_log_tail"] and "abcdefghijkl" not in json.dumps(view)


def test_a_dead_worker_is_reported_as_abandoned_not_running(isolated):
    make_job("running", pid=999999)
    view = operator.arca_operator_inspect(JOB)
    assert view["state"] == "abandoned" and "failure" in view


def test_a_failed_job_cannot_be_evaluated(isolated):
    folder = make_job("failed", detail="Stopped")
    result = operator.arca_operator_evaluate(JOB)
    assert result["evaluated"] is False and result["detail"] == "Stopped" and not (folder / "evaluation.json").exists()
    assert registry.read_registry() == []


def test_a_running_job_cannot_be_evaluated(isolated):
    make_job("registered")
    (tools.MCP_FOLDER / JOB / "job.json").unlink()
    assert operator.arca_operator_evaluate(JOB)["evaluated"] is False


def test_an_altered_evaluation_is_refused(isolated, monkeypatch):
    folder = make_job("completed")
    monkeypatch.setattr(tools, "arca_get_job_status", lambda job: {"state": "completed"})
    (folder / "evaluation.json").write_text("{}")
    (folder / "CHECKSUMS.json").write_text(json.dumps({"evaluation.json": "0" * 64}))
    assert code_of(operator.arca_operator_evaluate, JOB) == "EVIDENCE_INTEGRITY_FAILED"


def test_cancel_stops_a_job_during_verification(isolated, monkeypatch):
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        make_job("verifying", pid=process.pid)
        assert tools.arca_cancel_research_job(JOB)["state"] == "cancelling"
        assert process.wait(timeout=5) != 0
    finally:
        if process.poll() is None:
            process.kill()


def test_an_unreachable_service_is_reported_not_raised():
    assert operator.service_status("http://127.0.0.1:9/none")["reachable"] is False


def test_the_operator_has_no_route_to_tradingview_or_a_broker():
    source = Path(operator.__file__).read_text() + (ROOT / "src/arca_mcp/job.py").read_text()
    for banned in ("import tradingview", "tradingview_workflow", "tradingview_desktop", "operator_v9", "osascript", "pyautogui", "guarded_session"):
        assert banned not in source
