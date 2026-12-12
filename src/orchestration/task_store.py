"""Durable SQLite job, event, and approval store for standalone orchestration."""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

from .models import OrchestrationError


JOB_STATUSES = {
    "queued",
    "working",
    "review",
    "blocked",
    "completed",
    "failed",
    "cancelled",
}
_FORBIDDEN_ACTION_WORDS = {
    "broker",
    "credential",
    "password",
    "place order",
    "route order",
    "execute order",
    "live trade",
    "evaluation account",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _decode_json(value: str | None, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return fallback


class TaskStoreError(OrchestrationError):
    """Raised on invalid task lifecycle operations."""


class TaskStore:
    """Small durable queue with one connection per transaction.

    WAL mode supports a UI reader while bounded workers append state. FULL
    synchronous mode favors evidence durability over throughput.
    """

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Yield one transaction and always release its file descriptors.

        A ``sqlite3.Connection`` context commits or rolls back but does not
        close itself. The standalone UI polls this store, so the old helper
        leaked the database and WAL descriptors until launchd's process limit
        was exhausted.
        """
        connection = sqlite3.connect(self.path, timeout=10.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=10000")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    requested_by TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    context_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    assigned_role TEXT NOT NULL,
                    final_response_owner TEXT NOT NULL,
                    authority_mode TEXT NOT NULL CHECK(authority_mode = 'research_only'),
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL,
                    next_attempt_at TEXT,
                    provider TEXT,
                    ai_call_occurred INTEGER NOT NULL DEFAULT 0,
                    result_json TEXT,
                    error TEXT
                );
                CREATE INDEX IF NOT EXISTS jobs_status_next_idx
                    ON jobs(status, next_attempt_at, created_at);

                CREATE TABLE IF NOT EXISTS events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS events_job_idx ON events(job_id, event_id);

                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    action TEXT NOT NULL,
                    requested_by TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    decided_by TEXT,
                    rationale TEXT,
                    grants_execution_authority INTEGER NOT NULL DEFAULT 0
                        CHECK(grants_execution_authority = 0)
                );
                CREATE INDEX IF NOT EXISTS approvals_job_idx ON approvals(job_id, created_at);
                """
            )

    def journal_mode(self) -> str:
        with self._connect() as connection:
            row = connection.execute("PRAGMA journal_mode").fetchone()
        return str(row[0]).lower()

    def create_job(
        self,
        goal: str,
        *,
        context: Mapping[str, Any] | None = None,
        requested_by: str = "human",
        assigned_role: str = "nexus_vp",
        max_attempts: int = 3,
        job_id: str | None = None,
    ) -> dict[str, Any]:
        goal = str(goal).strip()
        if not goal:
            raise TaskStoreError("A research goal is required")
        if not 1 <= int(max_attempts) <= 5:
            raise TaskStoreError("max_attempts must be between 1 and 5")
        identifier = job_id or uuid.uuid4().hex
        now = _utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO jobs (
                    job_id, created_at, updated_at, requested_by, goal, context_json,
                    status, assigned_role, final_response_owner, authority_mode,
                    max_attempts, next_attempt_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, 'nexus_vp', 'research_only', ?, ?)
                """,
                (
                    identifier,
                    now,
                    now,
                    str(requested_by),
                    goal,
                    _json(dict(context or {})),
                    assigned_role,
                    int(max_attempts),
                    now,
                ),
            )
            connection.execute(
                "INSERT INTO events(job_id, created_at, event_type, actor, payload_json) "
                "VALUES (?, ?, 'job_queued', ?, ?)",
                (identifier, now, str(requested_by), _json({"authority_mode": "research_only"})),
            )
            connection.commit()
        return self.get_job(identifier)

    def claim_job(self, job_id: str, *, worker: str = "orchestrator") -> dict[str, Any] | None:
        now = _utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                connection.rollback()
                raise TaskStoreError(f"Unknown job: {job_id}")
            if row["status"] != "queued" or (row["next_attempt_at"] and row["next_attempt_at"] > now):
                connection.rollback()
                return None
            connection.execute(
                """
                UPDATE jobs
                SET status='working', updated_at=?, attempt_count=attempt_count+1, error=NULL
                WHERE job_id=? AND status='queued'
                """,
                (now, job_id),
            )
            connection.execute(
                "INSERT INTO events(job_id, created_at, event_type, actor, payload_json) "
                "VALUES (?, ?, 'job_claimed', ?, '{}')",
                (job_id, now, worker),
            )
            connection.commit()
        return self.get_job(job_id)

    def set_review(self, job_id: str, *, actor: str = "nexus_vp") -> dict[str, Any]:
        return self._transition(job_id, {"working"}, "review", actor, "job_review")

    def complete_job(
        self,
        job_id: str,
        result: Mapping[str, Any],
        *,
        provider: str,
        ai_call_occurred: bool,
        actor: str = "nexus_vp",
    ) -> dict[str, Any]:
        now = _utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT status FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                connection.rollback()
                raise TaskStoreError(f"Unknown job: {job_id}")
            if row["status"] not in {"working", "review"}:
                connection.rollback()
                raise TaskStoreError(f"Job {job_id} cannot complete from {row['status']}")
            connection.execute(
                """
                UPDATE jobs SET status='completed', updated_at=?, result_json=?, provider=?,
                    ai_call_occurred=?, error=NULL, next_attempt_at=NULL
                WHERE job_id=?
                """,
                (now, _json(dict(result)), provider, int(ai_call_occurred), job_id),
            )
            connection.execute(
                "INSERT INTO events(job_id, created_at, event_type, actor, payload_json) "
                "VALUES (?, ?, 'job_completed', ?, ?)",
                (job_id, now, actor, _json({"provider": provider, "ai_call_occurred": ai_call_occurred})),
            )
            connection.commit()
        return self.get_job(job_id)

    def fail_job(
        self,
        job_id: str,
        error: str,
        *,
        retryable: bool,
        backoff_seconds: int = 0,
        actor: str = "orchestrator",
    ) -> dict[str, Any]:
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status, attempt_count, max_attempts FROM jobs WHERE job_id=?", (job_id,)
            ).fetchone()
            if row is None:
                connection.rollback()
                raise TaskStoreError(f"Unknown job: {job_id}")
            if row["status"] not in {"working", "review"}:
                connection.rollback()
                raise TaskStoreError(f"Job {job_id} cannot fail from {row['status']}")
            will_retry = bool(retryable and row["attempt_count"] < row["max_attempts"])
            status = "queued" if will_retry else "failed"
            next_attempt = (
                (now_dt + timedelta(seconds=max(0, int(backoff_seconds)))).isoformat()
                if will_retry
                else None
            )
            connection.execute(
                "UPDATE jobs SET status=?, updated_at=?, next_attempt_at=?, error=? WHERE job_id=?",
                (status, now, next_attempt, str(error)[:2000], job_id),
            )
            connection.execute(
                "INSERT INTO events(job_id, created_at, event_type, actor, payload_json) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    job_id,
                    now,
                    "job_retry_scheduled" if will_retry else "job_failed",
                    actor,
                    _json({"retryable": retryable, "next_attempt_at": next_attempt}),
                ),
            )
            connection.commit()
        return self.get_job(job_id)

    def add_event(
        self,
        job_id: str,
        event_type: str,
        payload: Mapping[str, Any] | None = None,
        *,
        actor: str,
    ) -> dict[str, Any]:
        now = _utc_now()
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO events(job_id, created_at, event_type, actor, payload_json) "
                "VALUES (?, ?, ?, ?, ?)",
                (job_id, now, str(event_type), str(actor), _json(dict(payload or {}))),
            )
            event_id = cursor.lastrowid
        return {
            "event_id": event_id,
            "job_id": job_id,
            "created_at": now,
            "event_type": str(event_type),
            "actor": str(actor),
            "payload": dict(payload or {}),
        }

    def list_events(self, job_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM events WHERE job_id=? ORDER BY event_id", (job_id,)
            ).fetchall()
        return [self._event_row(row) for row in rows]

    def request_approval(
        self,
        job_id: str,
        action: str,
        *,
        requested_by: str = "nexus_vp",
    ) -> dict[str, Any]:
        action = str(action).strip()
        lowered = action.lower()
        if not action or any(word in lowered for word in _FORBIDDEN_ACTION_WORDS):
            raise TaskStoreError("Only bounded research approvals may be requested")
        approval_id = uuid.uuid4().hex
        now = _utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO approvals(
                    approval_id, job_id, created_at, updated_at, action,
                    requested_by, decision, grants_execution_authority
                ) VALUES (?, ?, ?, ?, ?, ?, 'pending', 0)
                """,
                (approval_id, job_id, now, now, action, requested_by),
            )
        self.add_event(
            job_id,
            "approval_requested",
            {"approval_id": approval_id, "action": action, "grants_execution_authority": False},
            actor=requested_by,
        )
        return self.get_approval(approval_id)

    def decide_approval(
        self,
        approval_id: str,
        *,
        decision: str,
        decided_by: str,
        rationale: str = "",
    ) -> dict[str, Any]:
        if decision not in {"approved", "rejected"}:
            raise TaskStoreError("Approval decision must be approved or rejected")
        now = _utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT job_id, decision FROM approvals WHERE approval_id=?", (approval_id,)
            ).fetchone()
            if row is None:
                connection.rollback()
                raise TaskStoreError(f"Unknown approval: {approval_id}")
            if row["decision"] != "pending":
                connection.rollback()
                raise TaskStoreError("Approval has already been decided")
            connection.execute(
                """
                UPDATE approvals SET decision=?, decided_by=?, rationale=?, updated_at=?
                WHERE approval_id=?
                """,
                (decision, decided_by, rationale, now, approval_id),
            )
            connection.commit()
            job_id = str(row["job_id"])
        self.add_event(
            job_id,
            "approval_decided",
            {"approval_id": approval_id, "decision": decision, "grants_execution_authority": False},
            actor=decided_by,
        )
        return self.get_approval(approval_id)

    def get_approval(self, approval_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM approvals WHERE approval_id=?", (approval_id,)
            ).fetchone()
        if row is None:
            raise TaskStoreError(f"Unknown approval: {approval_id}")
        return dict(row)

    def list_approvals(self, job_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM approvals WHERE job_id=? ORDER BY created_at", (job_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if row is None:
            raise TaskStoreError(f"Unknown job: {job_id}")
        return self._job_row(row)

    def list_jobs(self, statuses: Iterable[str] | None = None) -> list[dict[str, Any]]:
        selected = tuple(statuses or ())
        if selected and any(status not in JOB_STATUSES for status in selected):
            raise TaskStoreError("Unknown job status filter")
        with self._connect() as connection:
            if selected:
                marks = ",".join("?" for _ in selected)
                rows = connection.execute(
                    f"SELECT * FROM jobs WHERE status IN ({marks}) ORDER BY created_at", selected
                ).fetchall()
            else:
                rows = connection.execute("SELECT * FROM jobs ORDER BY created_at").fetchall()
        return [self._job_row(row) for row in rows]

    def status_counts(self) -> dict[str, int]:
        """Count jobs without loading or decoding their stored context/results."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT status, COUNT(*) AS count FROM jobs GROUP BY status"
            ).fetchall()
        return {str(row["status"]): int(row["count"]) for row in rows}

    def recent_job_metadata(self, *, limit: int = 20) -> list[dict[str, Any]]:
        """Return bounded UI metadata, excluding potentially large JSON columns."""
        bounded = max(0, min(int(limit), 100))
        if bounded == 0:
            return []
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT job_id, goal, status, assigned_role, updated_at,
                       ai_call_occurred
                FROM jobs
                ORDER BY updated_at DESC, created_at DESC
                LIMIT ?
                """,
                (bounded,),
            ).fetchall()
        return [
            {
                "job_id": str(row["job_id"]),
                "goal": str(row["goal"]),
                "status": str(row["status"]),
                "assigned_role": str(row["assigned_role"]),
                "updated_at": str(row["updated_at"]),
                "ai_call_occurred": bool(row["ai_call_occurred"]),
            }
            for row in rows
        ]

    def _transition(
        self,
        job_id: str,
        allowed_from: set[str],
        target: str,
        actor: str,
        event_type: str,
    ) -> dict[str, Any]:
        now = _utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT status FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                connection.rollback()
                raise TaskStoreError(f"Unknown job: {job_id}")
            if row["status"] not in allowed_from:
                connection.rollback()
                raise TaskStoreError(f"Job {job_id} cannot move to {target} from {row['status']}")
            connection.execute(
                "UPDATE jobs SET status=?, updated_at=? WHERE job_id=?", (target, now, job_id)
            )
            connection.execute(
                "INSERT INTO events(job_id, created_at, event_type, actor, payload_json) "
                "VALUES (?, ?, ?, ?, '{}')",
                (job_id, now, event_type, actor),
            )
            connection.commit()
        return self.get_job(job_id)

    @staticmethod
    def _job_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["context"] = _decode_json(item.pop("context_json", None), {})
        item["result"] = _decode_json(item.pop("result_json", None), None)
        item["ai_call_occurred"] = bool(item.get("ai_call_occurred"))
        return item

    @staticmethod
    def _event_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["payload"] = _decode_json(item.pop("payload_json", None), {})
        return item

