"""Data Trust Engine (Phase G).

Tracks the customer's data sources, their freshness and any recorded quality
issues. Nothing here invents a source, a sync or a correction: freshness is
computed from the stored ``last_synced_at`` and ``freshness_seconds`` values,
and an issue only exists if it was recorded through the API.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ..database import fetch_all, fetch_one, utc_now

SOURCE_KINDS = ("manual", "import", "crm", "integration", "webhook")
ISSUE_TYPES = ("stale", "duplicate", "missing", "conflict", "unverified", "corrected")
SEVERITIES = ("info", "warning", "critical")


class DataSourceNotFound(LookupError):
    pass


class DataSourceConflict(RuntimeError):
    pass


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _age_seconds(last_synced_at: str | None) -> int | None:
    moment = _parse(last_synced_at)
    if not moment:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return max(0, int((datetime.now(timezone.utc) - moment).total_seconds()))


def _source_public(row: dict[str, Any]) -> dict[str, Any]:
    age = _age_seconds(row.get("last_synced_at"))
    freshness_seconds = row.get("freshness_seconds")
    stale = None
    if age is not None and freshness_seconds is not None:
        stale = age > int(freshness_seconds)
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row.get("kind", "manual"),
        "owner": row.get("owner", ""),
        "freshness_seconds": freshness_seconds,
        "last_synced_at": row.get("last_synced_at"),
        "age_seconds": age,
        "stale": stale,
        "verified": bool(row.get("verified", 0)),
        "confidence": float(row.get("confidence") or 0),
        "notes": row.get("notes", ""),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _issue_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "source_id": row.get("source_id"),
        "issue_type": row["issue_type"],
        "severity": row.get("severity", "warning"),
        "description": row.get("description", ""),
        "status": row.get("status", "open"),
        "resolved_at": row.get("resolved_at"),
        "created_at": row.get("created_at"),
    }


def list_sources(db, workspace_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM data_sources WHERE workspace_id = ? ORDER BY created_at DESC",
            (workspace_id,),
        )
    return [_source_public(row) for row in rows]


def get_source(db, workspace_id: str, source_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM data_sources WHERE id = ? AND workspace_id = ?",
            (source_id, workspace_id),
        )
    if not row:
        raise DataSourceNotFound("Data source not found.")
    return _source_public(row)


def create_source(
    db,
    workspace_id: str,
    *,
    name: str,
    kind: str = "manual",
    owner: str = "",
    freshness_seconds: int | None = None,
    verified: bool = False,
    confidence: float = 0,
    notes: str = "",
) -> dict[str, Any]:
    cleaned = name.strip()
    if len(cleaned) < 2:
        raise DataSourceConflict("Data source name must be at least 2 characters.")
    if kind not in SOURCE_KINDS:
        raise DataSourceConflict(f"Unknown data source kind '{kind}'.")
    now = utc_now()
    source_id = uuid.uuid4().hex
    with db.session() as conn:
        existing = fetch_one(
            conn,
            "SELECT id FROM data_sources WHERE workspace_id = ? AND name = ?",
            (workspace_id, cleaned),
        )
        if existing:
            raise DataSourceConflict("A data source with that name already exists in this workspace.")
        conn.execute(
            """
            INSERT INTO data_sources
                (id, workspace_id, name, kind, owner, freshness_seconds,
                 last_synced_at, verified, confidence, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)
            """,
            (
                source_id,
                workspace_id,
                cleaned[:120],
                kind,
                owner.strip()[:120],
                int(freshness_seconds) if freshness_seconds is not None else None,
                1 if verified else 0,
                max(0.0, min(1.0, float(confidence))),
                notes[:2000],
                now,
                now,
            ),
        )
        row = fetch_one(conn, "SELECT * FROM data_sources WHERE id = ?", (source_id,))
    assert row is not None
    return _source_public(row)


def update_source(db, workspace_id: str, source_id: str, **fields: Any) -> dict[str, Any]:
    allowed = {"name", "owner", "freshness_seconds", "verified", "confidence", "notes", "mark_synced"}
    updates = {key: value for key, value in fields.items() if key in allowed and value is not None}
    if not updates:
        raise DataSourceConflict("No data source fields to update.")
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM data_sources WHERE id = ? AND workspace_id = ?",
            (source_id, workspace_id),
        )
        if not row:
            raise DataSourceNotFound("Data source not found.")
        assignments: list[str] = []
        params: list[Any] = []
        if "name" in updates:
            cleaned = str(updates["name"]).strip()
            if len(cleaned) < 2:
                raise DataSourceConflict("Data source name must be at least 2 characters.")
            assignments.append("name = ?")
            params.append(cleaned[:120])
        if "owner" in updates:
            assignments.append("owner = ?")
            params.append(str(updates["owner"]).strip()[:120])
        if "freshness_seconds" in updates:
            assignments.append("freshness_seconds = ?")
            params.append(int(updates["freshness_seconds"]))
        if "verified" in updates:
            assignments.append("verified = ?")
            params.append(1 if updates["verified"] else 0)
        if "confidence" in updates:
            assignments.append("confidence = ?")
            params.append(max(0.0, min(1.0, float(updates["confidence"]))))
        if "notes" in updates:
            assignments.append("notes = ?")
            params.append(str(updates["notes"])[:2000])
        if updates.get("mark_synced"):
            assignments.append("last_synced_at = ?")
            params.append(now)
        assignments.append("updated_at = ?")
        params.append(now)
        params.extend([source_id, workspace_id])
        conn.execute(
            f"UPDATE data_sources SET {', '.join(assignments)} WHERE id = ? AND workspace_id = ?",
            tuple(params),
        )
        updated = fetch_one(conn, "SELECT * FROM data_sources WHERE id = ?", (source_id,))
    assert updated is not None
    return _source_public(updated)


def delete_source(db, workspace_id: str, source_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT id FROM data_sources WHERE id = ? AND workspace_id = ?",
            (source_id, workspace_id),
        )
        if not row:
            raise DataSourceNotFound("Data source not found.")
        conn.execute(
            "DELETE FROM data_sources WHERE id = ? AND workspace_id = ?",
            (source_id, workspace_id),
        )
    return {"deleted": True, "id": source_id}


def record_issue(
    db,
    workspace_id: str,
    *,
    source_id: str | None,
    issue_type: str,
    severity: str = "warning",
    description: str = "",
) -> dict[str, Any]:
    if issue_type not in ISSUE_TYPES:
        raise DataSourceConflict(f"Unknown issue type '{issue_type}'.")
    if severity not in SEVERITIES:
        raise DataSourceConflict(f"Unknown severity '{severity}'.")
    if source_id:
        get_source(db, workspace_id, source_id)
    now = utc_now()
    issue_id = uuid.uuid4().hex
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO data_quality_events
                (id, workspace_id, source_id, issue_type, severity, description,
                 status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'open', ?)
            """,
            (
                issue_id,
                workspace_id,
                source_id,
                issue_type,
                severity,
                description[:2000],
                now,
            ),
        )
        row = fetch_one(conn, "SELECT * FROM data_quality_events WHERE id = ?", (issue_id,))
    assert row is not None
    return _issue_public(row)


def resolve_issue(db, workspace_id: str, issue_id: str) -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM data_quality_events WHERE id = ? AND workspace_id = ?",
            (issue_id, workspace_id),
        )
        if not row:
            raise DataSourceNotFound("Data quality issue not found.")
        conn.execute(
            "UPDATE data_quality_events SET status = 'resolved', resolved_at = ? "
            "WHERE id = ? AND workspace_id = ?",
            (now, issue_id, workspace_id),
        )
        updated = fetch_one(conn, "SELECT * FROM data_quality_events WHERE id = ?", (issue_id,))
    assert updated is not None
    return _issue_public(updated)


def list_issues(db, workspace_id: str, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    clauses = ["workspace_id = ?"]
    params: list[Any] = [workspace_id]
    if status:
        clauses.append("status = ?")
        params.append(status)
    params.append(max(1, min(300, int(limit))))
    with db.session() as conn:
        rows = fetch_all(
            conn,
            f"SELECT * FROM data_quality_events WHERE {' AND '.join(clauses)} "
            "ORDER BY created_at DESC LIMIT ?",
            tuple(params),
        )
    return [_issue_public(row) for row in rows]


def summary(db, workspace_id: str) -> dict[str, Any]:
    sources = list_sources(db, workspace_id)
    with db.session() as conn:
        issue_rows = fetch_all(
            conn,
            "SELECT status, severity, COUNT(*) AS c FROM data_quality_events "
            "WHERE workspace_id = ? GROUP BY status, severity",
            (workspace_id,),
        )
    open_issues = sum(int(row["c"]) for row in issue_rows if row["status"] == "open")
    resolved_issues = sum(int(row["c"]) for row in issue_rows if row["status"] == "resolved")
    confidence_values = [source["confidence"] for source in sources if source["confidence"]]
    return {
        "sources_total": len(sources),
        "sources_verified": sum(1 for source in sources if source["verified"]),
        "sources_stale": sum(1 for source in sources if source["stale"] is True),
        "sources_never_synced": sum(1 for source in sources if source["age_seconds"] is None),
        "average_confidence": round(sum(confidence_values) / len(confidence_values), 3)
        if confidence_values
        else None,
        "open_issues": open_issues,
        "resolved_issues": resolved_issues,
        "issues_by_severity": {
            row["severity"]: int(row["c"]) for row in issue_rows if row["status"] == "open"
        },
        "sources": sources,
    }
