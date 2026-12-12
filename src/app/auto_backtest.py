"""
SOXL Ultimate Auto-Backtest & Retrain Scheduler v1.0

Canonical location: ``src.app.auto_backtest``
"""

import os
import sys
import time
import logging
import subprocess
import json
import signal
import schedule
from datetime import datetime
from typing import Optional


def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# Ensure repo root is on path
sys.path.insert(0, _repo_root())

STOP_FLAG = os.path.join(_repo_root(), ".stop_auto")
# THESIQ_LOGS_DIR (also read by src/app/storage.py) moves these logs; the test suite points it at a temporary folder.
BACKTEST_LOG_DIR = os.environ.get("THESIQ_LOGS_DIR", "").strip() or os.path.join(_repo_root(), "logs")
AUTOMATION_LOG = os.path.join(BACKTEST_LOG_DIR, "automation.log")
AUTOMATION_RECEIPT = os.path.join(BACKTEST_LOG_DIR, "automation_last_run.json")
DEFAULT_JOB_TIMEOUT_SECONDS = 60 * 60
os.makedirs(BACKTEST_LOG_DIR, exist_ok=True)

# Setup logger
logger = logging.getLogger("auto_backtest")
logger.setLevel(logging.INFO)
formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")

# File handler
fh = logging.FileHandler(AUTOMATION_LOG)
fh.setFormatter(formatter)
logger.addHandler(fh)

# Console handler
ch = logging.StreamHandler()
ch.setFormatter(formatter)
logger.addHandler(ch)


def _run_command(
    cmd: list,
    log_file: Optional[str] = None,
    *,
    timeout_seconds: float = DEFAULT_JOB_TIMEOUT_SECONDS,
) -> bool:
    """Run a subprocess command and optionally tee to log_file."""
    logger.info(f"Running: {' '.join(cmd)}")
    try:
        if log_file:
            with open(log_file, "a") as lf:
                lf.write(f"\n{'='*60}\n{datetime.now().isoformat()} | {' '.join(cmd)}\n{'='*60}\n")
                result = _run_subprocess(
                    cmd,
                    stdout=lf,
                    stderr=subprocess.STDOUT,
                    capture_output=False,
                    text=False,
                    timeout=timeout_seconds,
                )
        else:
            result = _run_subprocess(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
            if result.stdout:
                logger.info(result.stdout.strip())
            if result.stderr:
                logger.warning(result.stderr.strip())

        if result.returncode != 0:
            logger.error(f"Command failed with exit code {result.returncode}: {' '.join(cmd)}")
            return False
        return True
    except subprocess.TimeoutExpired:
        logger.error("Command timed out after %s seconds: %s", timeout_seconds, " ".join(cmd))
        return False
    except KeyboardInterrupt:
        logger.error("Command interrupted: %s", " ".join(cmd))
        return False
    except Exception as e:
        logger.error(f"Exception running command: {e}")
        return False


def _run_subprocess(
    cmd: list,
    *,
    capture_output: bool,
    text: bool,
    timeout: float,
    stdout=None,
    stderr=None,
) -> subprocess.CompletedProcess:
    """Run one isolated process group and terminate the whole group on timeout."""
    if capture_output:
        stdout, stderr = subprocess.PIPE, subprocess.PIPE
    process = subprocess.Popen(
        cmd,
        stdout=stdout,
        stderr=stderr,
        cwd=_repo_root(),
        text=text,
        start_new_session=(os.name == "posix"),
    )
    process_group_id = process.pid if os.name == "posix" else None

    def signal_group(sig: int) -> None:
        if os.name == "posix":
            # The group may outlive its leader while a descendant still holds
            # stdout/stderr pipes.  Signal the retained PGID regardless of the
            # leader's poll() state.
            try:
                os.killpg(process_group_id, sig)
            except ProcessLookupError:
                pass
            return
        if process.poll() is None:
            process.terminate() if sig == signal.SIGTERM else process.kill()

    def terminate_group() -> None:
        signal_group(signal.SIGTERM)

    def kill_group() -> None:
        signal_group(signal.SIGKILL)

    try:
        output, errors = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        terminate_group()
        try:
            output, errors = process.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            kill_group()
            output, errors = process.communicate()
        raise subprocess.TimeoutExpired(cmd, timeout, output=output, stderr=errors)
    except KeyboardInterrupt:
        terminate_group()
        try:
            process.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            kill_group()
            process.communicate()
        raise
    return subprocess.CompletedProcess(cmd, process.returncode, output, errors)


def nightly_backtest() -> bool:
    """Run backtest for 90-day period and log to dated file."""
    date_str = datetime.now().strftime("%Y%m%d")
    log_path = os.path.join(BACKTEST_LOG_DIR, f"backtest_{date_str}.log")
    logger.info("📊 Starting nightly backtest...")
    success = _run_command(
        [sys.executable, "main.py", "backtest", "--period", "90d"],
        log_file=log_path,
    )
    if success:
        logger.info("✅ Nightly backtest completed")
    else:
        logger.error("❌ Nightly backtest failed")
    return success


def weekly_retrain() -> bool:
    """Train and register a model candidate without production promotion."""
    logger.info("🤖 Starting weekly candidate-only retrain...")
    success = _run_command(
        [
            sys.executable,
            "main.py",
            "train",
            "--model",
            "random_forest",
            "--candidate-only",
        ],
    )
    if success:
        logger.info("✅ Weekly candidate registered; production pointer unchanged")
    else:
        logger.error("❌ Weekly retrain failed")
    return success


def premarket_brief() -> bool:
    """Generate and distribute the pre-market briefing at 8:30 AM ET."""
    logger.info("📡 Starting pre-market briefing...")
    success = _run_command(
        [sys.executable, "src/output/premarket_briefing.py"],
    )
    if success:
        logger.info("✅ Pre-market briefing completed")
    else:
        logger.error("❌ Pre-market briefing failed")
    return success


def health_check() -> bool:
    """Verify API keys and data source responsiveness."""
    logger.info("🏥 Starting health check...")
    issues = []

    # Check API keys
    keys = {
        "POLYGON_API_KEY": os.getenv("POLYGON_API_KEY"),
        "FINNHUB_API_KEY": os.getenv("FINNHUB_API_KEY"),
        "NEWS_API_KEY": os.getenv("NEWS_API_KEY"),
    }
    for name, value in keys.items():
        if not value:
            issues.append(f"{name} is not set")

    # Check Yahoo Finance responsiveness
    try:
        from src.data import YahooDataFetcher
        fetcher = YahooDataFetcher()
        df = fetcher.get_data("SPY", "5d", "1d")
        if df.empty:
            issues.append("Yahoo Finance returned empty data for SPY")
    except Exception as e:
        issues.append(f"Yahoo Finance check failed: {e}")

    if issues:
        logger.warning(f"⚠️ Health check issues: {issues}")
    else:
        logger.info("✅ Health check passed — all systems operational")
    return not issues


def prospective_futures_collect() -> bool:
    """Collect completed ES/NQ evidence, then the frozen M2K research shadow."""
    logger.info("📥 Starting prospective futures collection...")
    futures_success = _run_command(
        [sys.executable, "-m", "src.research.prospective_futures_collector"]
    )
    shadow_success = _run_command(
        [sys.executable, "-m", "src.research.m2k_shadow_pipeline"]
    )
    if futures_success and shadow_success:
        logger.info("✅ Prospective futures and M2K research-shadow collection completed")
        return True
    else:
        logger.error(
            "❌ Prospective collection failed: ES/NQ=%s M2K-shadow=%s",
            futures_success,
            shadow_success,
        )
        return False


def create_stop_flag():
    """Create .stop flag file for graceful daemon shutdown."""
    with open(STOP_FLAG, "w") as f:
        f.write(datetime.now().isoformat())
    logger.info("🛑 Stop flag created. Daemon will exit after current cycle.")


def clear_stop_flag():
    """Remove .stop flag file if present."""
    if os.path.exists(STOP_FLAG):
        os.remove(STOP_FLAG)


def _write_automation_receipt(receipt: dict, path: str = AUTOMATION_RECEIPT) -> None:
    """Atomically persist the coordinator outcome; never publish partial success."""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    temporary = f"{path}.{os.getpid()}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(receipt, handle, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _run_required_job(name: str, function) -> dict:
    try:
        success = function() is True
        return {"name": name, "required": True, "status": "PASS" if success else "FAIL"}
    except KeyboardInterrupt:
        return {"name": name, "required": True, "status": "INTERRUPTED"}
    except BaseException as exc:
        return {
            "name": name,
            "required": True,
            "status": "ERROR",
            "error_type": type(exc).__name__,
        }


def run_all_once(*, receipt_path: Optional[str] = None) -> dict:
    """Run all scheduled tasks immediately (non-daemon mode)."""
    clear_stop_flag()
    jobs = [
        _run_required_job("health_check", health_check),
        _run_required_job("nightly_backtest", nightly_backtest),
        _run_required_job("weekly_retrain", weekly_retrain),
    ]
    passed = all(job["status"] == "PASS" for job in jobs)
    receipt = {
        "schema_version": "thesisforge_automation_receipt_v1",
        "recorded_at": datetime.now().astimezone().isoformat(),
        "status": "PASS" if passed else "FAIL",
        "success": passed,
        "jobs": jobs,
    }
    _write_automation_receipt(receipt, receipt_path or AUTOMATION_RECEIPT)
    return receipt


def run_daemon():
    """Run scheduler in infinite loop until .stop flag appears."""
    clear_stop_flag()
    logger.info("🚀 Auto-backtest daemon started")
    logger.info("   Schedule: prospective futures daily @ 18:30 ET | backtest daily @ 20:00 ET | retrain Sundays @ 06:00 ET | health daily @ 08:00 ET | pre-market brief daily @ 08:30 ET")

    # Set schedule
    schedule.every().day.at("20:00").do(nightly_backtest)
    schedule.every().sunday.at("06:00").do(weekly_retrain)
    schedule.every().day.at("08:00").do(health_check)
    schedule.every().day.at("08:30").do(premarket_brief)
    schedule.every().day.at("18:30").do(prospective_futures_collect)

    while True:
        if os.path.exists(STOP_FLAG):
            logger.info("🛑 Stop flag detected. Shutting down daemon gracefully.")
            clear_stop_flag()
            break
        schedule.run_pending()
        time.sleep(60)


def run_prospective_daemon():
    """Run only the low-cost prospective collector; no backtests or retraining."""
    clear_stop_flag()
    logger.info("📥 Prospective-only scheduler started; daily collection @ 18:30 ET")
    schedule.clear()
    schedule.every().day.at("18:30").do(prospective_futures_collect)
    while True:
        if os.path.exists(STOP_FLAG):
            logger.info("🛑 Stop flag detected. Prospective scheduler stopping.")
            clear_stop_flag()
            break
        schedule.run_pending()
        time.sleep(60)


def main():
    if len(sys.argv) < 2:
        print("Usage: python -m src.app.auto_backtest [--daemon | --once | --stop | --prospective-once | --prospective-daemon]")
        sys.exit(1)

    flag = sys.argv[1].lower()
    if flag == "--daemon":
        run_daemon()
    elif flag == "--once":
        if not run_all_once()["success"]:
            sys.exit(1)
    elif flag == "--stop":
        create_stop_flag()
    elif flag == "--prospective-once":
        if not prospective_futures_collect():
            sys.exit(1)
    elif flag == "--prospective-daemon":
        run_prospective_daemon()
    else:
        print(f"Unknown flag: {flag}")
        sys.exit(1)


if __name__ == "__main__":
    main()
