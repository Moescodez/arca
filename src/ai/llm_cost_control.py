"""TERMINAL-8 — LLM cost controls and usage tracking."""

from __future__ import annotations

import json
import os
import fcntl
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
USAGE_FILE = ROOT / "data" / "ai_cache" / "_usage.json"
LOCK_FILE = ROOT / "data" / "ai_cache" / "_usage.lock"

DEFAULT_MAX_CALLS = 25
DEFAULT_BATCH_LIMIT = 5


def _load_usage_unlocked() -> Dict[str, Any]:
    if USAGE_FILE.exists():
        try:
            return json.loads(USAGE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"date": "", "calls": 0, "estimated_usd": 0.0}


def _save_usage_unlocked(data: Dict[str, Any]) -> None:
    USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
    USAGE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _normalise_day(usage: Dict[str, Any]) -> Dict[str, Any]:
    if usage.get("date") != _today():
        return {"date": _today(), "calls": 0, "estimated_usd": 0.0}
    return usage


@contextmanager
def _locked_usage(*, save: bool = False):
    """Serialize usage updates across concurrent workers and local processes."""
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOCK_FILE.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        usage = _normalise_day(_load_usage_unlocked())
        try:
            yield usage
            if save:
                _save_usage_unlocked(usage)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _estimated_cost(prompt_tokens: int, completion_tokens: int) -> float:
    # Conservative local estimate only; provider billing remains authoritative.
    return max(0, int(prompt_tokens)) * 0.000001 + max(0, int(completion_tokens)) * 0.000002


def record_call(*, model_alias: str, prompt_tokens: int = 0, completion_tokens: int = 0) -> None:
    with _locked_usage(save=True) as usage:
        usage["calls"] = int(usage.get("calls") or 0) + 1
        usage["estimated_usd"] = round(
            float(usage.get("estimated_usd") or 0)
            + _estimated_cost(prompt_tokens, completion_tokens),
            6,
        )
        usage["last_model_alias"] = model_alias


def reserve_call(*, model_alias: str) -> tuple[bool, str, float]:
    """Atomically reserve one provider call before any network await.

    The small dollar reservation prevents a burst of concurrent workers from
    all passing the final budget check. A successful response later settles
    the reservation to measured SDK usage; failed calls retain it because the
    provider may still have incurred usage.
    """
    try:
        reservation = max(
            0.0,
            float(os.getenv("THESIQ_LLM_ESTIMATED_COST_PER_CALL_USD") or "0.02"),
        )
    except ValueError:
        reservation = 0.02
    with _locked_usage(save=True) as usage:
        max_calls = int(os.getenv("THESIQ_LLM_MAX_CALLS_PER_DAY") or DEFAULT_MAX_CALLS)
        if int(usage.get("calls") or 0) >= max_calls:
            return False, "daily_call_limit_reached", 0.0
        budget = os.getenv("THESIQ_LLM_DAILY_BUDGET_USD")
        if budget:
            try:
                if float(usage.get("estimated_usd") or 0) + reservation > float(budget):
                    return False, "daily_budget_would_be_exceeded", 0.0
            except ValueError:
                pass
        usage["calls"] = int(usage.get("calls") or 0) + 1
        usage["estimated_usd"] = round(
            float(usage.get("estimated_usd") or 0) + reservation,
            6,
        )
        usage["last_model_alias"] = model_alias
        usage["last_reservation_usd"] = reservation
        return True, "OK", reservation


def settle_reserved_call(
    *,
    model_alias: str,
    reserved_usd: float,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
) -> None:
    """Replace one successful call reservation with measured token usage."""
    actual = _estimated_cost(prompt_tokens, completion_tokens)
    with _locked_usage(save=True) as usage:
        current = float(usage.get("estimated_usd") or 0)
        usage["estimated_usd"] = round(max(0.0, current - max(0.0, reserved_usd)) + actual, 6)
        usage["last_model_alias"] = model_alias
        usage["last_prompt_tokens"] = max(0, int(prompt_tokens))
        usage["last_completion_tokens"] = max(0, int(completion_tokens))


def can_call(*, batch: bool = False) -> tuple[bool, str]:
    with _locked_usage() as usage:
        max_calls = int(os.getenv("THESIQ_LLM_MAX_CALLS_PER_DAY") or DEFAULT_MAX_CALLS)
        if int(usage.get("calls") or 0) >= max_calls:
            return False, "daily_call_limit_reached"
        budget = os.getenv("THESIQ_LLM_DAILY_BUDGET_USD")
        if budget:
            try:
                if float(usage.get("estimated_usd") or 0) >= float(budget):
                    return False, "daily_budget_exceeded"
            except ValueError:
                pass
        if batch:
            limit = int(os.getenv("THESIQ_LLM_BATCH_LIMIT") or DEFAULT_BATCH_LIMIT)
            if int(usage.get("calls") or 0) + limit > max_calls:
                return False, "batch_would_exceed_limit"
        return True, "OK"


def cost_report() -> Dict[str, Any]:
    with _locked_usage() as usage:
        return {
            "date": usage.get("date") or _today(),
            "calls_today": usage.get("calls") or 0,
            "estimated_usd": usage.get("estimated_usd") or 0.0,
            "daily_budget_usd": os.getenv("THESIQ_LLM_DAILY_BUDGET_USD", "not_set"),
            "max_calls_per_day": os.getenv("THESIQ_LLM_MAX_CALLS_PER_DAY") or DEFAULT_MAX_CALLS,
            "research_only": True,
        }
