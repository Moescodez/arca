import json
import subprocess
import sys
import time

import pytest

from src.app import auto_backtest


def test_runner_reports_nonzero_exception_timeout_and_interrupt(monkeypatch, tmp_path):
    class Result:
        returncode = 7
        stdout = ""
        stderr = "failed"

    monkeypatch.setattr(auto_backtest, "_run_subprocess", lambda *a, **k: Result())
    assert auto_backtest._run_command(["disposable"]) is False

    monkeypatch.setattr(auto_backtest, "_run_subprocess", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert auto_backtest._run_command(["disposable"]) is False

    monkeypatch.setattr(auto_backtest, "_run_subprocess", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("x", 1)))
    assert auto_backtest._run_command(["disposable"], timeout_seconds=1) is False

    monkeypatch.setattr(auto_backtest, "_run_subprocess", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    assert auto_backtest._run_command(["disposable"]) is False


def test_runner_uses_real_disposable_nonzero_and_timeout_children():
    assert auto_backtest._run_command([sys.executable, "-c", "raise SystemExit(9)"]) is False
    assert auto_backtest._run_command(
        [sys.executable, "-c", "import time; time.sleep(5)"], timeout_seconds=0.05
    ) is False


@pytest.mark.skipif(auto_backtest.os.name != "posix", reason="POSIX process-group regression")
def test_timeout_terminates_descendant_after_group_leader_exits():
    child_code = "import time; time.sleep(10)"
    parent_code = (
        "import subprocess,sys; "
        f"subprocess.Popen([sys.executable, '-c', {child_code!r}]); "
        "raise SystemExit(0)"
    )
    started = time.monotonic()
    assert auto_backtest._run_command(
        [sys.executable, "-c", parent_code], timeout_seconds=0.05
    ) is False
    assert time.monotonic() - started < 3.0


def test_coordinator_persists_mixed_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(auto_backtest, "clear_stop_flag", lambda: None)
    monkeypatch.setattr(auto_backtest, "health_check", lambda: True)
    monkeypatch.setattr(auto_backtest, "nightly_backtest", lambda: False)
    monkeypatch.setattr(auto_backtest, "weekly_retrain", lambda: True)
    path = tmp_path / "receipt.json"
    receipt = auto_backtest.run_all_once(receipt_path=str(path))
    assert receipt["success"] is False
    assert receipt["status"] == "FAIL"
    assert [row["status"] for row in receipt["jobs"]] == ["PASS", "FAIL", "PASS"]
    assert json.loads(path.read_text())["status"] == "FAIL"


def test_main_once_exits_nonzero_on_required_failure(monkeypatch):
    monkeypatch.setattr(auto_backtest, "run_all_once", lambda: {"success": False})
    monkeypatch.setattr(auto_backtest.sys, "argv", ["auto_backtest", "--once"])
    with pytest.raises(SystemExit) as caught:
        auto_backtest.main()
    assert caught.value.code == 1


def test_coordinator_captures_job_exception_without_stopping_batch(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(auto_backtest, "clear_stop_flag", lambda: None)
    monkeypatch.setattr(auto_backtest, "health_check", lambda: (_ for _ in ()).throw(RuntimeError("no")))
    monkeypatch.setattr(auto_backtest, "nightly_backtest", lambda: calls.append("backtest") or True)
    monkeypatch.setattr(auto_backtest, "weekly_retrain", lambda: calls.append("train") or True)
    receipt = auto_backtest.run_all_once(receipt_path=str(tmp_path / "receipt.json"))
    assert receipt["jobs"][0]["status"] == "ERROR"
    assert calls == ["backtest", "train"]
    assert receipt["success"] is False

