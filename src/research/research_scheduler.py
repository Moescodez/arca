"""Background research scheduler — refreshes ticker pipelines on a timer."""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, time as dt_time
from typing import Any, Dict, List, Optional

import pytz

from configs.settings import SCHEDULER_TICKERS
from src.app.deployment_config import scheduler_enabled
from src.utils.market_session import SessionPhase, get_market_session

logger = logging.getLogger(__name__)

ET = pytz.timezone("US/Eastern")
INTERVAL_HOURS = 2
SCHEDULER_TICKER_DELAY_SEC = 2.5
MARKET_CLOSE = dt_time(16, 0)
DAILY_RUN_END = dt_time(16, 5)
POLL_SECONDS = 60

_thread: Optional[threading.Thread] = None
_stop_event = threading.Event()
_last_run: Optional[datetime] = None
_last_daily_run_date: Optional[str] = None
_lock = threading.Lock()


def get_scheduler_mode() -> str:
    mode = os.getenv("THESIQ_SCHEDULER_MODE", "interval").strip().lower()
    return mode if mode in ("interval", "daily") else "interval"


def get_scheduler_tickers() -> List[str]:
    raw = os.getenv("THESIQ_SCHEDULER_TICKERS", "").strip()
    if raw:
        return [t.strip().upper() for t in raw.split(",") if t.strip()]
    return list(SCHEDULER_TICKERS)


def _now_et() -> datetime:
    return datetime.now(ET)


def _in_regular_session(now: datetime) -> bool:
    return get_market_session(now).phase == SessionPhase.REGULAR


def _should_run_interval(now: datetime) -> bool:
    if not _in_regular_session(now):
        return False
    if _last_run is None:
        return True
    return (now - _last_run).total_seconds() >= INTERVAL_HOURS * 3600


def _should_run_daily(now: datetime) -> bool:
    if now.weekday() >= 5:
        return False
    t = now.time()
    if not (MARKET_CLOSE <= t < DAILY_RUN_END):
        return False
    date_key = now.strftime("%Y-%m-%d")
    return _last_daily_run_date != date_key


def run_ticker_batch(
    *, tickers: Optional[List[str]] = None, stop_event: Optional[threading.Event] = None
) -> Dict[str, Any]:
    """Run research pipeline for each ticker; one failure does not stop others.

    With stop_event (the background loop passes its own), the batch ends before the next ticker once the event is
    set, so stop_background_scheduler() is not outlived by a batch still in progress.
    """
    from src.research.ticker_orchestrator import run_ticker_research

    syms = tickers or get_scheduler_tickers()
    results: List[Dict[str, Any]] = []
    for idx, sym in enumerate(syms):
        if stop_event is not None and stop_event.is_set():
            logger.info("Scheduler: stop requested; %d of %d tickers not run", len(syms) - idx, len(syms))
            break
        try:
            logger.info("Scheduler: running research for %s", sym)
            result = run_ticker_research(sym)
            results.append(
                {
                    "ticker": sym,
                    "status": "ok",
                    "trend": result.get("trend"),
                    "path": result.get("path"),
                }
            )
        except Exception as exc:
            logger.error("Scheduler: %s failed: %s", sym, exc)
            results.append({"ticker": sym, "status": "error", "message": str(exc)[:200]})
        if idx < len(syms) - 1:
            time.sleep(SCHEDULER_TICKER_DELAY_SEC)

    ok_count = sum(1 for r in results if r.get("status") == "ok")
    return {
        "status": "OK",
        "generated_at": datetime.now(pytz.UTC).replace(microsecond=0).isoformat(),
        "tickers_processed": len(results),
        "tickers_ok": ok_count,
        "stopped_early": len(results) < len(syms),
        "results": results,
        "research_only": True,
    }


def _scheduler_loop() -> None:
    global _last_run, _last_daily_run_date

    logger.info(
        "Research background scheduler started (mode=%s, tickers=%s)",
        get_scheduler_mode(),
        ",".join(get_scheduler_tickers()),
    )
    while not _stop_event.is_set():
        if not scheduler_enabled():
            _stop_event.wait(POLL_SECONDS)
            continue

        now = _now_et()
        mode = get_scheduler_mode()
        should_run = False

        with _lock:
            if mode == "daily":
                should_run = _should_run_daily(now)
                if should_run:
                    _last_daily_run_date = now.strftime("%Y-%m-%d")
                    _last_run = now
            elif _should_run_interval(now):
                should_run = True
                _last_run = now

        if should_run:
            try:
                run_ticker_batch(stop_event=_stop_event)
            except Exception as exc:
                logger.error("Scheduler batch error: %s", exc)

        _stop_event.wait(POLL_SECONDS)

    logger.info("Research background scheduler stopped")


def start_background_scheduler() -> bool:
    """Start daemon thread when enabled. Non-blocking; safe to call at startup."""
    global _thread

    if not scheduler_enabled():
        logger.info("Background scheduler disabled (THESIQ_SCHEDULER_ENABLED=false)")
        return False

    if _thread is not None and _thread.is_alive():
        return True

    _stop_event.clear()
    _thread = threading.Thread(target=_scheduler_loop, name="research-scheduler", daemon=True)
    _thread.start()
    return True


def stop_background_scheduler() -> None:
    """Signal scheduler thread to stop (used on app shutdown)."""
    global _thread

    _stop_event.set()
    if _thread is not None:
        _thread.join(timeout=5)
        _thread = None


def get_background_scheduler_status() -> Dict[str, Any]:
    return {
        "enabled": scheduler_enabled(),
        "mode": get_scheduler_mode(),
        "interval_hours": INTERVAL_HOURS,
        "tickers": get_scheduler_tickers(),
        "thread_alive": _thread is not None and _thread.is_alive(),
        "last_run": _last_run.isoformat() if _last_run else None,
        "research_only": True,
    }
