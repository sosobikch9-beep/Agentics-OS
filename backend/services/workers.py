"""Worker registration and health (Phase D).

Workers are platform processes, not tenant sessions. Registration requires an
operator permission at the API layer; the worker itself only leases jobs and
never receives a workspace session. Stale heartbeats are reported honestly.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from ..database import fetch_all, fetch_one, utc_now

WORKER_KINDS = ("worker", "ai", "automation", "scheduler", "monitor")
STALE_AFTER_SECONDS = 120


class WorkerNotFound(LookupError):
    pass


class WorkerConflict(RuntimeError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _online(row: dict[str, Any]) -> bool:
    if row.get("status") != "online":
        return False
    heartbeat = row.get("last_heartbeat_at")
    if not heartbeat:
        return False
    try:
        moment = datetime.fromisoformat(heartbeat)
    except ValueError:
        return False
    return moment >= _now() - timedelta(seconds=STALE_AFTER_SECONDS)


def _public(row: dict[str, Any]) -> dict[str, Any]:
    try:
        metadata = json.loads(row.get("metadata_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        metadata = {}
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "status": row["status"],
        "online": _online(row),
        "concurrency_limit": int(row.get("concurrency_limit") or 1),
        "active_jobs": int(row.get("active_jobs") or 0),
        "hostname": row.get("hostname", ""),
        "version": row.get("version", ""),
        "last_heartbeat_at": row.get("last_heartbeat_at"),
        "registered_by_workspace_id": row.get("registered_by_workspace_id"),
        "metadata": metadata,
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def register_worker(
    db,
    *,
    name: str,
    kind: str = "worker",
    concurrency_limit: int = 4,
    hostname: str = "",
    version: str = "",
    registered_by_workspace_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cleaned = name.strip()
    if not cleaned:
        raise WorkerConflict("Worker name is required.")
    if kind not in WORKER_KINDS:
        raise WorkerConflict("Unknown worker kind.")
    now = utc_now()
    with db.session() as conn:
        existing = fetch_one(conn, "SELECT * FROM workers WHERE name = ?", (cleaned,))
        if existing:
            worker_id = existing["id"]
            conn.execute(
                """
                UPDATE workers SET kind = ?, status = 'online', concurrency_limit = ?,
                    hostname = ?, version = ?, last_heartbeat_at = ?,
                    metadata_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    kind,
                    max(1, int(concurrency_limit)),
                    hostname.strip()[:160],
                    version.strip()[:40],
                    now,
                    json.dumps(metadata or {}),
                    now,
                    worker_id,
                ),
            )
        else:
            worker_id = uuid.uuid4().hex
            conn.execute(
                """
                INSERT INTO workers
                    (id, name, kind, status, concurrency_limit, active_jobs, hostname,
                     version, last_heartbeat_at, registered_by_workspace_id,
                     metadata_json, created_at, updated_at)
                VALUES (?, ?, ?, 'online', ?, 0, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    worker_id,
                    cleaned[:120],
                    kind,
                    max(1, int(concurrency_limit)),
                    hostname.strip()[:160],
                    version.strip()[:40],
                    now,
                    registered_by_workspace_id,
                    json.dumps(metadata or {}),
                    now,
                    now,
                ),
            )
        row = fetch_one(conn, "SELECT * FROM workers WHERE id = ?", (worker_id,))
    assert row is not None
    return _public(row)


def heartbeat_worker(db, worker_id: str, *, active_jobs: int | None = None) -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM workers WHERE id = ?", (worker_id,))
        if not row:
            raise WorkerNotFound("Worker not found.")
        if active_jobs is None:
            conn.execute(
                "UPDATE workers SET status = 'online', last_heartbeat_at = ?, updated_at = ? WHERE id = ?",
                (now, now, worker_id),
            )
        else:
            conn.execute(
                "UPDATE workers SET status = 'online', last_heartbeat_at = ?, active_jobs = ?, updated_at = ? WHERE id = ?",
                (now, max(0, int(active_jobs)), now, worker_id),
            )
        updated = fetch_one(conn, "SELECT * FROM workers WHERE id = ?", (worker_id,))
    assert updated is not None
    return _public(updated)


def set_worker_status(db, worker_id: str, status: str) -> dict[str, Any]:
    if status not in ("online", "draining", "offline"):
        raise WorkerConflict("Unknown worker status.")
    with db.session() as conn:
        row = fetch_one(conn, "SELECT id FROM workers WHERE id = ?", (worker_id,))
        if not row:
            raise WorkerNotFound("Worker not found.")
        conn.execute(
            "UPDATE workers SET status = ?, updated_at = ? WHERE id = ?",
            (status, utc_now(), worker_id),
        )
        updated = fetch_one(conn, "SELECT * FROM workers WHERE id = ?", (worker_id,))
    assert updated is not None
    return _public(updated)


def list_workers(db, workspace_id: str | None = None) -> list[dict[str, Any]]:
    with db.session() as conn:
        if workspace_id:
            rows = fetch_all(
                conn,
                "SELECT * FROM workers WHERE registered_by_workspace_id IS NULL "
                "OR registered_by_workspace_id = ? ORDER BY status, last_heartbeat_at DESC",
                (workspace_id,),
            )
        else:
            rows = fetch_all(conn, "SELECT * FROM workers ORDER BY status, last_heartbeat_at DESC")
    return [_public(row) for row in rows]


def worker_summary(db, workspace_id: str | None = None) -> dict[str, Any]:
    workers = list_workers(db, workspace_id)
    online = [worker for worker in workers if worker["online"]]
    return {
        "workers_total": len(workers),
        "workers_online": len(online),
        "workers_draining": sum(1 for worker in workers if worker["status"] == "draining"),
        "workers_stale": sum(1 for worker in workers if worker["status"] == "online" and not worker["online"]),
        "capacity_slots": sum(worker["concurrency_limit"] for worker in online),
        "active_jobs": sum(worker["active_jobs"] for worker in online),
        "by_kind": {
            kind: sum(1 for worker in workers if worker["kind"] == kind)
            for kind in WORKER_KINDS
        },
        "workers": workers,
    }


def remove_worker(db, worker_id: str, workspace_id: str | None = None) -> dict[str, Any]:
    with db.session() as conn:
        if workspace_id:
            row = fetch_one(
                conn,
                "SELECT * FROM workers WHERE id = ? AND registered_by_workspace_id = ?",
                (worker_id, workspace_id),
            )
        else:
            row = fetch_one(conn, "SELECT * FROM workers WHERE id = ?", (worker_id,))
        if not row:
            raise WorkerNotFound("Worker not found.")
        if int(row.get("active_jobs") or 0) > 0:
            raise WorkerConflict("Worker still reports active jobs; drain it first.")
        conn.execute("DELETE FROM workers WHERE id = ?", (worker_id,))
    return {"deleted": True, "id": worker_id}
