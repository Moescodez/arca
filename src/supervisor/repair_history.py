"""Retry unresolved repairs with bounded backoff and explicit escalation."""
from datetime import datetime, timedelta, timezone

from configs.supervisor import SUPERVISOR_DATA_DIR
from src.supervisor.improvement_store import read_state, write_state

HISTORY_PATH = SUPERVISOR_DATA_DIR / "repair_history.json"


def eligible_actions(queue, *, now=None):
    now = now or datetime.now(timezone.utc)
    history = read_state(HISTORY_PATH).get("actions", {})
    ready, deferred = [], []
    for action in queue:
        entry = history.get(f"{action['ticker']}:{action['gap']}", {})
        retry = entry.get("retry_after")
        if retry and datetime.fromisoformat(retry) > now:
            deferred.append({**action, "retry_after": retry,
                             "reason": "unresolved_repair_backoff",
                             "needs_review": entry.get("consecutive_unresolved", 0) >= 3})
        else:
            ready.append(action)
    # Equal-priority work that has never run gets an opportunity before repeats.
    ready.sort(key=lambda a: (a.get("priority", 99),
                             history.get(f"{a['ticker']}:{a['gap']}", {}).get("last_attempt", ""),
                             a["ticker"]))
    return ready, deferred


def record_repair(result, *, now=None):
    if result.get("dry_run") or result.get("status") == "planned":
        return
    now = now or datetime.now(timezone.utc)
    state = read_state(HISTORY_PATH)
    actions = state.setdefault("actions", {})
    key = f"{result['ticker']}:{result['gap']}"
    old = actions.get(key, {})
    resolved = result.get("verification") == "resolved" and result.get("status") == "ok"
    count = 0 if resolved else int(old.get("consecutive_unresolved", 0)) + 1
    actions[key] = {"ticker": result["ticker"], "gap": result["gap"],
                    "last_attempt": now.isoformat(), "verification": result.get("verification", "unverified"),
                    "consecutive_unresolved": count, "needs_review": count >= 3,
                    "retry_after": None if resolved else (now + timedelta(hours=min(4 * 2 ** min(count - 1, 4), 48))).isoformat()}
    write_state(HISTORY_PATH, state)
