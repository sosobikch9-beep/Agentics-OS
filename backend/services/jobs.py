"""Durable job queue (Phase D).

SQLite-backed and dependency-free. The queue is intentionally conservative:
claiming is atomic, leases expire, retries use exponential backoff, exhausted
jobs move to a dead-letter state, idempotency keys prevent duplicate enqueue,
and dependencies must succeed before a job becomes claimable.

A worker only receives the leased job payload. It never receives an API session,
so it cannot bypass workspace permissions; every job carries its own
``workspace_id`` and handlers must scope reads/writes with it.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from ..database import fetch_all, fetch_one, utc_now

TERMINAL_STATUSES = ("succeeded", "dead", "cancelled")
ACTIVE_STATUSES = ("claimed", "running")


class JobNotFound(LookupError):
    pass


class JobConflict(RuntimeError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "workspace_id": row["workspace_id"],
        "queue": row["queue"],
        "job_type": row["job_type"],
        "payload": _json(row.get("payload_json"), {}),
        "status": row["status"],
        "priority": int(row.get("priority") or 5),
        "idempotency_key": row.get("idempotency_key"),
        "attempts": int(row.get("attempts") or 0),
        "max_attempts": int(row.get("max_attempts") or 3),
        "backoff_seconds": int(row.get("backoff_seconds") or 30),
        "run_after": row.get("run_after"),
        "depends_on": _json(row.get("depends_on_json"), []),
        "locked_by": row.get("locked_by"),
        "lease_expires_at": row.get("lease_expires_at"),
        "result": _json(row.get("result_json"), None),
        "last_error": row.get("last_error"),
        "error_class": row.get("error_class"),
        "created_by": row.get("created_by"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "started_at": row.get("started_at"),
        "completed_at": row.get("completed_at"),
    }


def enqueue(
    db,
    workspace_id: str,
    *,
    job_type: str,
    payload: dict[str, Any] | None = None,
    queue: str = "default",
    priority: int = 5,
    max_attempts: int = 3,
    backoff_seconds: int = 30,
    run_after: str | None = None,
    idempotency_key: str | None = None,
    depends_on: list[str] | None = None,
    created_by: str | None = None,
) -> dict[str, Any]:
    cleaned_type = job_type.strip()
    if not cleaned_type:
        raise JobConflict("job_type is required.")
    if max_attempts < 1:
        raise JobConflict("max_attempts must be at least 1.")
    if backoff_seconds < 0:
        raise JobConflict("backoff_seconds cannot be negative.")
    now = utc_now()
    with db.session() as conn:
        if idempotency_key:
            existing = fetch_one(
                conn,
                "SELECT * FROM jobs WHERE workspace_id = ? AND idempotency_key = ?",
                (workspace_id, idempotency_key),
            )
            if existing:
                return _public(existing)
        job_id = uuid.uuid4().hex
        conn.execute(
            """
            INSERT INTO jobs
                (id, workspace_id, queue, job_type, payload_json, status, priority,
                 idempotency_key, attempts, max_attempts, backoff_seconds, run_after,
                 depends_on_json, created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, 0, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                workspace_id,
                (queue or "default").strip()[:60],
                cleaned_type[:80],
                json.dumps(payload or {}),
                int(priority),
                idempotency_key,
                max(1, int(max_attempts)),
                max(0, int(backoff_seconds)),
                run_after or now,
                json.dumps(list(depends_on or [])),
                created_by,
                now,
                now,
            ),
        )
        _event(conn, job_id, workspace_id, "enqueued", f"Job {cleaned_type} enqueued.", created_by or "system")
        row = fetch_one(conn, "SELECT * FROM jobs WHERE id = ?", (job_id,))
    assert row is not None
    return _public(row)


def get_job(db, workspace_id: str, job_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM jobs WHERE id = ? AND workspace_id = ?",
            (job_id, workspace_id),
        )
    if not row:
        raise JobNotFound("Job not found.")
    return _public(row)


def list_jobs(
    db,
    workspace_id: str,
    *,
    status: str | None = None,
    queue: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    clauses = ["workspace_id = ?"]
    params: list[Any] = [workspace_id]
    if status:
        clauses.append("status = ?")
        params.append(status)
    if queue:
        clauses.append("queue = ?")
        params.append(queue)
    params.append(max(1, min(300, int(limit))))
    with db.session() as conn:
        rows = fetch_all(
            conn,
            f"SELECT * FROM jobs WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?",
            tuple(params),
        )
    return [_public(row) for row in rows]


def dead_letter(db, workspace_id: str, limit: int = 100) -> list[dict[str, Any]]:
    return list_jobs(db, workspace_id, status="dead", limit=limit)


def _event(conn, job_id: str, workspace_id: str, event_type: str, message: str, actor: str = "system") -> None:
    conn.execute(
        """
        INSERT INTO job_events (id, job_id, workspace_id, event_type, message, actor, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (uuid.uuid4().hex, job_id, workspace_id, event_type, message[:500], actor, utc_now()),
    )


def _dependencies_satisfied(conn, workspace_id: str, depends_on: list[str]) -> bool:
    for job_id in depends_on:
        row = fetch_one(
            conn,
            "SELECT status FROM jobs WHERE id = ? AND workspace_id = ?",
            (job_id, workspace_id),
        )
        if not row or row["status"] != "succeeded":
            return False
    return True


def _reclaim_expired(conn, now: str) -> None:
    rows = fetch_all(
        conn,
        "SELECT id, workspace_id FROM jobs WHERE status IN ('claimed','running') "
        "AND lease_expires_at IS NOT NULL AND lease_expires_at < ?",
        (now,),
    )
    for row in rows:
        conn.execute(
            """
            UPDATE jobs SET status = 'pending', locked_by = NULL, locked_at = NULL,
                lease_expires_at = NULL, updated_at = ?
            WHERE id = ? AND status IN ('claimed','running')
            """,
            (now, row["id"]),
        )
        _event(conn, row["id"], row["workspace_id"], "lease_expired", "Worker lease expired; job requeued.")


def claim_next(
    db,
    worker_id: str,
    *,
    queues: list[str] | None = None,
    workspace_id: str | None = None,
    lease_seconds: int = 60,
) -> dict[str, Any] | None:
    now = _now()
    now_iso = _iso(now)
    lease_iso = _iso(now + timedelta(seconds=max(5, int(lease_seconds))))
    with db.session() as conn:
        _reclaim_expired(conn, now_iso)
        clauses = ["status = 'pending'", "run_after <= ?"]
        params: list[Any] = [now_iso]
        if queues:
            placeholders = ",".join("?" for _ in queues)
            clauses.append(f"queue IN ({placeholders})")
            params.extend(queues)
        if workspace_id:
            clauses.append("workspace_id = ?")
            params.append(workspace_id)
        candidates = fetch_all(
            conn,
            f"SELECT * FROM jobs WHERE {' AND '.join(clauses)} "
            "ORDER BY priority ASC, run_after ASC, created_at ASC LIMIT 50",
            tuple(params),
        )
        for candidate in candidates:
            depends_on = _json(candidate.get("depends_on_json"), [])
            if depends_on and not _dependencies_satisfied(conn, candidate["workspace_id"], depends_on):
                continue
            cur = conn.execute(
                """
                UPDATE jobs
                SET status = 'claimed', locked_by = ?, locked_at = ?,
                    lease_expires_at = ?, attempts = attempts + 1,
                    started_at = COALESCE(started_at, ?), updated_at = ?
                WHERE id = ? AND status = 'pending'
                """,
                (worker_id, now_iso, lease_iso, now_iso, now_iso, candidate["id"]),
            )
            if cur.rowcount == 0:
                continue
            conn.execute(
                """
                INSERT INTO job_attempts
                    (id, job_id, workspace_id, worker_id, attempt, status, started_at)
                VALUES (?, ?, ?, ?, ?, 'running', ?)
                """,
                (
                    uuid.uuid4().hex,
                    candidate["id"],
                    candidate["workspace_id"],
                    worker_id,
                    int(candidate.get("attempts") or 0) + 1,
                    now_iso,
                ),
            )
            _event(conn, candidate["id"], candidate["workspace_id"], "claimed", f"Claimed by {worker_id}.", worker_id)
            row = fetch_one(conn, "SELECT * FROM jobs WHERE id = ?", (candidate["id"],))
            return _public(row) if row else None
    return None


def heartbeat(db, worker_id: str, job_id: str, lease_seconds: int = 60) -> bool:
    now = _now()
    with db.session() as conn:
        cur = conn.execute(
            """
            UPDATE jobs SET lease_expires_at = ?, updated_at = ?
            WHERE id = ? AND locked_by = ? AND status IN ('claimed','running')
            """,
            (_iso(now + timedelta(seconds=max(5, int(lease_seconds)))), _iso(now), job_id, worker_id),
        )
        return cur.rowcount > 0


def mark_running(db, worker_id: str, job_id: str) -> bool:
    now = utc_now()
    with db.session() as conn:
        cur = conn.execute(
            """
            UPDATE jobs SET status = 'running', updated_at = ?
            WHERE id = ? AND locked_by = ? AND status = 'claimed'
            """,
            (now, job_id, worker_id),
        )
        return cur.rowcount > 0


def complete(
    db,
    worker_id: str,
    job_id: str,
    result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM jobs WHERE id = ?", (job_id,))
        if not row:
            raise JobNotFound("Job not found.")
        if row["status"] == "succeeded":
            return _public(row)
        if row["status"] != "running" or row.get("locked_by") != worker_id:
            raise JobConflict("Job is not running under this worker.")
        conn.execute(
            """
            UPDATE jobs SET status = 'succeeded', result_json = ?, locked_by = NULL,
                locked_at = NULL, lease_expires_at = NULL, error_class = NULL,
                last_error = NULL, completed_at = ?, updated_at = ?
            WHERE id = ? AND status = 'running' AND locked_by = ?
            """,
            (json.dumps(result or {}), now, now, job_id, worker_id),
        )
        _finish_attempt(conn, job_id, worker_id, "succeeded")
        _event(conn, job_id, row["workspace_id"], "succeeded", "Job completed.", worker_id)
        updated = fetch_one(conn, "SELECT * FROM jobs WHERE id = ?", (job_id,))
    assert updated is not None
    return _public(updated)


def _finish_attempt(conn, job_id: str, worker_id: str, status: str, error_class: str | None = None, error: str | None = None) -> None:
    now = utc_now()
    row = fetch_one(
        conn,
        "SELECT * FROM job_attempts WHERE job_id = ? AND worker_id = ? AND status = 'running' "
        "ORDER BY started_at DESC LIMIT 1",
        (job_id, worker_id),
    )
    if not row:
        return
    try:
        started = datetime.fromisoformat(row["started_at"])
        duration = int((datetime.now(timezone.utc) - started).total_seconds() * 1000)
    except (TypeError, ValueError):
        duration = None
    conn.execute(
        """
        UPDATE job_attempts SET status = ?, error_class = ?, error = ?, finished_at = ?, duration_ms = ?
        WHERE id = ?
        """,
        (status, error_class, (error or "")[:1000] or None, now, duration, row["id"]),
    )


def fail(
    db,
    worker_id: str,
    job_id: str,
    *,
    error: str,
    error_class: str = "unknown",
    retryable: bool = True,
) -> dict[str, Any]:
    now = _now()
    now_iso = _iso(now)
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM jobs WHERE id = ?", (job_id,))
        if not row:
            raise JobNotFound("Job not found.")
        if row["status"] in TERMINAL_STATUSES:
            return _public(row)
        _finish_attempt(conn, job_id, worker_id, "failed", error_class, error)
        attempts = int(row.get("attempts") or 0)
        max_attempts = int(row.get("max_attempts") or 1)
        if not retryable or attempts >= max_attempts:
            conn.execute(
                """
                UPDATE jobs SET status = 'dead', last_error = ?, error_class = ?,
                    locked_by = NULL, locked_at = NULL, lease_expires_at = NULL,
                    completed_at = ?, updated_at = ?
                WHERE id = ? AND status IN ('claimed','running')
                """,
                (error[:1000], error_class, now_iso, now_iso, job_id),
            )
            _event(conn, job_id, row["workspace_id"], "dead_letter", f"Job moved to dead-letter: {error[:200]}", worker_id)
        else:
            backoff = int(row.get("backoff_seconds") or 0) * (2 ** max(0, attempts - 1))
            backoff = min(backoff, 3600)
            run_after = _iso(now + timedelta(seconds=backoff))
            conn.execute(
                """
                UPDATE jobs SET status = 'pending', last_error = ?, error_class = ?,
                    run_after = ?, locked_by = NULL, locked_at = NULL,
                    lease_expires_at = NULL, updated_at = ?
                WHERE id = ? AND status IN ('claimed','running')
                """,
                (error[:1000], error_class, run_after, now_iso, job_id),
            )
            _event(
                conn,
                job_id,
                row["workspace_id"],
                "retry_scheduled",
                f"Retry {attempts + 1}/{max_attempts} in {backoff}s after {error_class}.",
                worker_id,
            )
        updated = fetch_one(conn, "SELECT * FROM jobs WHERE id = ?", (job_id,))
    assert updated is not None
    return _public(updated)


def cancel(db, workspace_id: str, job_id: str, *, actor: str = "owner") -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM jobs WHERE id = ? AND workspace_id = ?",
            (job_id, workspace_id),
        )
        if not row:
            raise JobNotFound("Job not found.")
        if row["status"] in TERMINAL_STATUSES:
            raise JobConflict(f"A {row['status']} job cannot be cancelled.")
        conn.execute(
            """
            UPDATE jobs SET status = 'cancelled', locked_by = NULL, locked_at = NULL,
                lease_expires_at = NULL, completed_at = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (now, now, job_id, workspace_id),
        )
        _finish_attempt(conn, job_id, str(row.get("locked_by") or ""), "failed", "cancelled", "Cancelled by operator.")
        _event(conn, job_id, workspace_id, "cancelled", "Job cancelled.", actor)
        updated = fetch_one(conn, "SELECT * FROM jobs WHERE id = ?", (job_id,))
    assert updated is not None
    return _public(updated)


def retry(db, workspace_id: str, job_id: str, *, actor: str = "owner") -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM jobs WHERE id = ? AND workspace_id = ?",
            (job_id, workspace_id),
        )
        if not row:
            raise JobNotFound("Job not found.")
        if row["status"] not in ("dead", "failed", "cancelled"):
            raise JobConflict("Only failed, dead or cancelled jobs can be retried.")
        conn.execute(
            """
            UPDATE jobs SET status = 'pending', attempts = 0, run_after = ?,
                locked_by = NULL, locked_at = NULL, lease_expires_at = NULL,
                last_error = NULL, error_class = NULL, completed_at = NULL, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (now, now, job_id, workspace_id),
        )
        _event(conn, job_id, workspace_id, "retried", "Job reset for retry.", actor)
        updated = fetch_one(conn, "SELECT * FROM jobs WHERE id = ?", (job_id,))
    assert updated is not None
    return _public(updated)


def attempts_for(db, workspace_id: str, job_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM job_attempts WHERE workspace_id = ? AND job_id = ? ORDER BY attempt",
            (workspace_id, job_id),
        )
    return rows


def events_for(db, workspace_id: str, job_id: str, limit: int = 100) -> list[dict[str, Any]]:
    with db.session() as conn:
        return fetch_all(
            conn,
            "SELECT event_type, message, actor, created_at FROM job_events "
            "WHERE workspace_id = ? AND job_id = ? ORDER BY created_at DESC LIMIT ?",
            (workspace_id, job_id, limit),
        )


def stats(db, workspace_id: str) -> dict[str, Any]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT status, COUNT(*) AS c FROM jobs WHERE workspace_id = ? GROUP BY status",
            (workspace_id,),
        )
        by_queue = fetch_all(
            conn,
            """
            SELECT queue, COUNT(*) AS total,
                   COALESCE(SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END), 0) AS pending,
                   COALESCE(SUM(CASE WHEN status IN ('claimed','running') THEN 1 ELSE 0 END), 0) AS active,
                   COALESCE(SUM(CASE WHEN status = 'dead' THEN 1 ELSE 0 END), 0) AS dead
            FROM jobs WHERE workspace_id = ? GROUP BY queue
            """,
            (workspace_id,),
        )
        attempt = fetch_one(
            conn,
            "SELECT COALESCE(AVG(duration_ms), 0) AS avg_duration FROM job_attempts "
            "WHERE workspace_id = ? AND status = 'succeeded'",
            (workspace_id,),
        )
        oldest = fetch_one(
            conn,
            "SELECT MIN(run_after) AS oldest FROM jobs WHERE workspace_id = ? AND status = 'pending'",
            (workspace_id,),
        )
        workers = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM workers WHERE status = 'online' "
            "AND last_heartbeat_at >= ? "
            "AND (registered_by_workspace_id IS NULL OR registered_by_workspace_id = ?)",
            (_iso(_now() - timedelta(seconds=120)), workspace_id),
        )
    counts = {row["status"]: int(row["c"]) for row in rows}
    return {
        "counts": counts,
        "pending": counts.get("pending", 0),
        "active": counts.get("claimed", 0) + counts.get("running", 0),
        "succeeded": counts.get("succeeded", 0),
        "failed": counts.get("failed", 0),
        "dead": counts.get("dead", 0),
        "cancelled": counts.get("cancelled", 0),
        "queue_depth": counts.get("pending", 0),
        "by_queue": [
            {
                "queue": row["queue"],
                "total": int(row["total"]),
                "pending": int(row["pending"]),
                "active": int(row["active"]),
                "dead": int(row["dead"]),
            }
            for row in by_queue
        ],
        "avg_duration_ms": round(float((attempt or {}).get("avg_duration") or 0), 1),
        "oldest_pending_at": (oldest or {}).get("oldest"),
        "workers_online": int((workers or {}).get("c") or 0),
    }
