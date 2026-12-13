"""Self-monitoring and real database backups for the execution layer."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import uuid
from pathlib import Path
from typing import Any

from ..database import fetch_all, fetch_one, utc_now
from .execution_engine import create_alert, record_event


class BackupFailed(RuntimeError):
    pass


def _public(row: dict[str, Any], json_key: str) -> dict[str, Any]:
    row = dict(row)
    raw = row.pop(json_key, "{}")
    try:
        row[json_key.replace("_json", "")] = json.loads(raw or "{}")
    except Exception:
        row[json_key.replace("_json", "")] = {}
    return row


def record_health_check(
    db,
    workspace_id: str,
    *,
    check_type: str,
    status: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    check_id = uuid.uuid4().hex
    now = utc_now()
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO health_checks (id, workspace_id, check_type, status, details_json, checked_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (check_id, workspace_id, check_type[:80], status[:40], json.dumps(details or {}), now),
        )
        row = fetch_one(conn, "SELECT * FROM health_checks WHERE id = ?", (check_id,))
        assert row is not None
        return _public(row, "details_json")


def _database_integrity(db, conn) -> tuple[Any, bool, str]:
    """Return ``(reported_value, ok, scope)`` for the active database backend.

    SQLite exposes ``PRAGMA integrity_check``. PostgreSQL has no unprivileged
    equivalent, so it is verified with a read-only connectivity probe and the
    scope is recorded explicitly instead of pretending a full scan happened.
    """

    if getattr(db, "is_postgres", False):
        try:
            probe = fetch_one(conn, "SELECT 1 AS ok")
            ok = bool(probe and probe["ok"] == 1)
        except Exception as exc:  # noqa: BLE001 - reported, never swallowed
            return f"connectivity_probe_failed: {exc}", False, "postgresql_connectivity"
        return "connectivity_ok", ok, "postgresql_connectivity"
    value = conn.execute("PRAGMA integrity_check").fetchone()[0]
    return value, str(value).lower() == "ok", "sqlite_integrity_check"


def run_basic_health_check(db, workspace_id: str) -> dict[str, Any]:
    """Run a real, read-only health check and store the result."""
    with db.session() as conn:
        integrity, db_ok, integrity_scope = _database_integrity(db, conn)
        counts = {
            "active_workflows": fetch_one(
                conn,
                "SELECT COUNT(*) AS c FROM workflow_runs WHERE workspace_id = ? AND status IN ('pending','running')",
                (workspace_id,),
            )["c"],
            "failed_workflows": fetch_one(
                conn,
                "SELECT COUNT(*) AS c FROM workflow_runs WHERE workspace_id = ? AND status = 'failed'",
                (workspace_id,),
            )["c"],
            "open_alerts": fetch_one(
                conn,
                "SELECT COUNT(*) AS c FROM alerts WHERE workspace_id = ? AND status = 'open'",
                (workspace_id,),
            )["c"],
            "pending_approvals": fetch_one(
                conn,
                "SELECT COUNT(*) AS c FROM approvals WHERE workspace_id = ? AND status = 'pending'",
                (workspace_id,),
            )["c"],
            "tool_failures": fetch_one(
                conn,
                "SELECT COUNT(*) AS c FROM tool_executions WHERE workspace_id = ? AND status IN ('failed','denied')",
                (workspace_id,),
            )["c"],
        }
        status = "healthy" if db_ok else "unhealthy"
        details = {"integrity_check": integrity, "integrity_scope": integrity_scope, **counts}

    result = record_health_check(db, workspace_id, check_type="database_and_execution", status=status, details=details)
    with db.session() as conn:
        record_event(
            conn,
            workspace_id,
            event_type="health.check",
            message=f"Health check {status}: integrity={integrity}, open_alerts={counts['open_alerts']}.",
            level="info" if db_ok else "error",
            metadata=details,
        )
        if not db_ok:
            create_alert(
                conn,
                workspace_id,
                title=(
                    "Database connectivity check failed"
                    if getattr(db, "is_postgres", False)
                    else "Database integrity check failed"
                ),
                message=str(integrity),
                severity="critical",
                source_type="health_check",
                source_id=result["id"],
            )
    return result


def list_health_checks(db, workspace_id: str, limit: int = 100) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM health_checks WHERE workspace_id = ? ORDER BY checked_at DESC LIMIT ?",
            (workspace_id, limit),
        )
        return [_public(row, "details_json") for row in rows]


def create_backup(db, workspace_id: str) -> dict[str, Any]:
    """Create a real backup of the configured database.

    SQLite uses the online backup API. PostgreSQL shells out to ``pg_dump`` when
    it is installed; if it is not, the backup is recorded as failed rather than
    pretending a backup exists.
    """

    if getattr(db, "is_postgres", False):
        from ..config import get_config

        backup_dir = Path(get_config().data_dir) / "backups"
    else:
        backup_dir = Path(db.path).parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_id = uuid.uuid4().hex
    now = utc_now()

    if getattr(db, "is_postgres", False):
        target = backup_dir / f"agentics-{backup_id}.sql"
        try:
            subprocess.run(
                ["pg_dump", "--no-owner", "--no-privileges", "--file", str(target), db.url],
                check=True,
                capture_output=True,
                timeout=600,
            )
            size = target.stat().st_size
            if size == 0:
                raise BackupFailed("Backup file is empty.")
        except Exception as exc:
            with db.session() as conn:
                conn.execute(
                    """
                    INSERT INTO backups (id, workspace_id, file_path, size_bytes, status, error, created_at)
                    VALUES (?, ?, ?, 0, 'failed', ?, ?)
                    """,
                    (backup_id, workspace_id, str(target), str(exc), now),
                )
            raise BackupFailed(f"PostgreSQL backup failed: {exc}") from exc
    else:
        target = backup_dir / f"agentics-{backup_id}.db"
        try:
            source = sqlite3.connect(str(db.path), timeout=15)
            try:
                destination = sqlite3.connect(str(target), timeout=15)
                try:
                    source.backup(destination)
                finally:
                    destination.close()
            finally:
                source.close()
            size = target.stat().st_size
            if size == 0:
                raise BackupFailed("Backup file is empty.")
        except Exception as exc:
            with db.session() as conn:
                conn.execute(
                    """
                    INSERT INTO backups (id, workspace_id, file_path, size_bytes, status, error, created_at)
                    VALUES (?, ?, ?, 0, 'failed', ?, ?)
                    """,
                    (backup_id, workspace_id, str(target), str(exc), now),
                )
            raise BackupFailed(f"Backup failed: {exc}") from exc

    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO backups (id, workspace_id, file_path, size_bytes, status, error, created_at)
            VALUES (?, ?, ?, ?, 'completed', NULL, ?)
            """,
            (backup_id, workspace_id, str(target), size, now),
        )
        row = fetch_one(conn, "SELECT * FROM backups WHERE id = ?", (backup_id,))
        assert row is not None
        record_event(conn, workspace_id, event_type="backup.created", message=f"Database backup created ({size} bytes).", metadata={"backup_id": backup_id})
        return dict(row)


def list_backups(db, workspace_id: str, limit: int = 50) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM backups WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
            (workspace_id, limit),
        )
        return [dict(row) for row in rows]
