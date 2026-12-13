"""Workspace-scoped projects, department communication and reports.

Department definitions and permission rows are global. Everything created by a
workspace (projects, messages, task assignments and performance reports) is
filtered by ``workspace_id`` so one tenant can never read another tenant's
records.
"""

from __future__ import annotations

import json
from typing import Any

from ..agents.department_registry import agent_can, get_department
from ..database import Database, fetch_all, fetch_one, utc_now
from ..executive_serializers import message_public, project_public, report_public
from ..tenancy import new_id
from .activity import log_activity
from .subscriptions import check_limit, record_usage

PROJECT_STATUSES = {
    "new",
    "delegated",
    "active",
    "awaiting_approval",
    "review",
    "reviewed",
    "cancelled",
}


class ProjectNotFound(LookupError):
    pass


class DepartmentNotFound(LookupError):
    pass


class MessageNotFound(LookupError):
    pass


class DepartmentPermissionDenied(PermissionError):
    pass


class ProjectConflict(RuntimeError):
    pass


def _project_row(conn, workspace_id: str, project_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT p.*,
               (SELECT COUNT(*) FROM tasks t
                WHERE t.workspace_id = p.workspace_id AND t.objective_id = p.objective_id) AS task_count,
               (SELECT COUNT(*) FROM tasks t
                WHERE t.workspace_id = p.workspace_id AND t.objective_id = p.objective_id
                  AND t.status = 'completed') AS completed_count,
               (SELECT COUNT(*) FROM department_reports r
                WHERE r.workspace_id = p.workspace_id AND r.project_id = p.id) AS report_count
        FROM projects p WHERE p.id = ? AND p.workspace_id = ?
        """,
        (project_id, workspace_id),
    )
    if not row:
        raise ProjectNotFound("Project not found.")
    return row


def create_project(
    db: Database,
    workspace_id: str,
    title: str,
    description: str = "",
    objective_id: str | None = None,
    owner_agent_id: str = "ceo",
) -> dict[str, Any]:
    with db.session() as conn:
        if objective_id and not fetch_one(
            conn,
            "SELECT id FROM objectives WHERE id = ? AND workspace_id = ?",
            (objective_id, workspace_id),
        ):
            raise ProjectConflict("Objective not found in this workspace.")
        project_id = new_id()
        now = utc_now()
        check_limit(conn, workspace_id, "projects", 1)
        conn.execute(
            """
            INSERT INTO projects
                (id, workspace_id, objective_id, title, description, status,
                 owner_agent_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'new', ?, ?, ?)
            """,
            (project_id, workspace_id, objective_id, title, description, owner_agent_id, now, now),
        )
        log_activity(
            conn,
            "project.created",
            f"Project created: “{title}”.",
            agent_id=owner_agent_id,
            objective_id=objective_id,
            metadata={"project_id": project_id},
            workspace_id=workspace_id,
        )
        record_usage(
            conn, workspace_id, "projects", 1, metadata={"project_id": project_id}
        )
        row = _project_row(conn, workspace_id, project_id)
    return project_public(row)


def get_project(db: Database, workspace_id: str, project_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = _project_row(conn, workspace_id, project_id)
    return project_public(row)


def list_projects(db: Database, workspace_id: str, limit: int = 100) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            """
            SELECT p.*,
                   (SELECT COUNT(*) FROM tasks t
                    WHERE t.workspace_id = p.workspace_id AND t.objective_id = p.objective_id) AS task_count,
                   (SELECT COUNT(*) FROM tasks t
                    WHERE t.workspace_id = p.workspace_id AND t.objective_id = p.objective_id
                      AND t.status = 'completed') AS completed_count,
                   (SELECT COUNT(*) FROM department_reports r
                    WHERE r.workspace_id = p.workspace_id AND r.project_id = p.id) AS report_count
            FROM projects p WHERE p.workspace_id = ?
            ORDER BY p.created_at DESC LIMIT ?
            """,
            (workspace_id, limit),
        )
    return [project_public(row) for row in rows]


def update_project(
    db: Database,
    workspace_id: str,
    project_id: str,
    *,
    title: str | None = None,
    description: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    if status is not None and status not in PROJECT_STATUSES:
        raise ProjectConflict(f"Unknown project status: {status}.")
    fields: list[str] = []
    values: list[Any] = []
    if title is not None:
        fields.append("title = ?")
        values.append(title)
    if description is not None:
        fields.append("description = ?")
        values.append(description)
    if status is not None:
        fields.append("status = ?")
        values.append(status)
    if not fields:
        raise ProjectConflict("No project fields to update.")
    fields.append("updated_at = ?")
    values.append(utc_now())
    values.extend([project_id, workspace_id])
    with db.session() as conn:
        changed = conn.execute(
            f"UPDATE projects SET {', '.join(fields)} WHERE id = ? AND workspace_id = ?",
            tuple(values),
        ).rowcount
        if not changed:
            raise ProjectNotFound("Project not found.")
        log_activity(
            conn,
            "project.updated",
            f"Project updated: “{title or project_id}”.",
            metadata={"project_id": project_id, "status": status},
            workspace_id=workspace_id,
        )
        row = _project_row(conn, workspace_id, project_id)
    return project_public(row)


def list_project_tasks(db: Database, workspace_id: str, project_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        project = _project_row(conn, workspace_id, project_id)
        if not project.get("objective_id"):
            return []
        rows = fetch_all(
            conn,
            """
            SELECT t.*, a.name AS agent_name, a.title AS agent_title, a.color AS agent_color
            FROM tasks t LEFT JOIN agents a ON a.id = t.agent_id
            WHERE t.workspace_id = ? AND t.objective_id = ?
            ORDER BY t.position, t.created_at
            """,
            (workspace_id, project["objective_id"]),
        )
    return rows


def department_task_history(
    db: Database, workspace_id: str, department_id: str, limit: int = 100
) -> list[dict[str, Any]]:
    with db.session() as conn:
        if not get_department(conn, department_id):
            raise DepartmentNotFound("Department not found.")
        return fetch_all(
            conn,
            """
            SELECT t.*, a.name AS agent_name, a.title AS agent_title, a.color AS agent_color
            FROM tasks t LEFT JOIN agents a ON a.id = t.agent_id
            WHERE t.workspace_id = ? AND t.department_id = ?
            ORDER BY t.created_at DESC LIMIT ?
            """,
            (workspace_id, department_id, limit),
        )


def department_performance(db: Database, workspace_id: str, department_id: str) -> dict[str, Any]:
    with db.session() as conn:
        if not get_department(conn, department_id):
            raise DepartmentNotFound("Department not found.")
        rows = fetch_all(
            conn,
            "SELECT status, COUNT(*) AS count FROM tasks WHERE workspace_id = ? AND department_id = ? GROUP BY status",
            (workspace_id, department_id),
        )
        counts = {row["status"]: int(row["count"]) for row in rows}
        total = sum(counts.values())
        completed = counts.get("completed", 0)
        reports = fetch_one(
            conn,
            "SELECT COUNT(*) AS count FROM department_reports WHERE workspace_id = ? AND department_id = ?",
            (workspace_id, department_id),
        )
    return {
        "department_id": department_id,
        "total_tasks": total,
        "completed": completed,
        "failed": counts.get("failed", 0),
        "waiting_approval": counts.get("waiting_approval", 0),
        "pending": counts.get("pending", 0),
        "running": counts.get("running", 0),
        "cancelled": counts.get("cancelled", 0),
        "completion_rate": round((completed / total) * 100, 1) if total else 0.0,
        "report_count": int((reports or {}).get("count") or 0),
        "source": "stored task rows",
    }


def insert_message(
    conn,
    workspace_id: str,
    *,
    from_agent_id: str,
    subject: str,
    body: str,
    to_department_id: str | None = None,
    to_agent_id: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    if not to_department_id and not to_agent_id:
        raise ProjectConflict("Provide a department or agent recipient.")
    if not fetch_one(conn, "SELECT id FROM agents WHERE id = ?", (from_agent_id,)):
        raise DepartmentNotFound("Sender agent not found.")
    if to_department_id and not get_department(conn, to_department_id):
        raise DepartmentNotFound("Recipient department not found.")
    if to_agent_id and not fetch_one(conn, "SELECT id FROM agents WHERE id = ?", (to_agent_id,)):
        raise DepartmentNotFound("Recipient agent not found.")
    if project_id and not fetch_one(
        conn,
        "SELECT id FROM projects WHERE id = ? AND workspace_id = ?",
        (project_id, workspace_id),
    ):
        raise ProjectNotFound("Project not found.")
    allowed = any(
        agent_can(conn, from_agent_id, action)
        for action in ("report", "coordinate", "delegate")
    )
    if not allowed:
        raise DepartmentPermissionDenied(
            f"Agent {from_agent_id} does not have communication permission."
        )

    message_id = new_id()
    now = utc_now()
    conn.execute(
        """
        INSERT INTO department_messages
            (id, workspace_id, project_id, from_agent_id, to_department_id, to_agent_id,
             subject, body, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            message_id,
            workspace_id,
            project_id,
            from_agent_id,
            to_department_id,
            to_agent_id,
            subject[:200],
            body[:20000],
            now,
        ),
    )
    log_activity(
        conn,
        "department.message",
        f"{from_agent_id} messaged {to_department_id or to_agent_id}: {subject[:120]}.",
        agent_id=from_agent_id,
        metadata={"message_id": message_id, "project_id": project_id},
        workspace_id=workspace_id,
    )
    return message_public(
        fetch_one(
            conn,
            "SELECT * FROM department_messages WHERE id = ? AND workspace_id = ?",
            (message_id, workspace_id),
        )
    )


def add_message(
    db: Database,
    workspace_id: str,
    *,
    from_agent_id: str,
    subject: str,
    body: str,
    to_department_id: str | None = None,
    to_agent_id: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    with db.session() as conn:
        return insert_message(
            conn,
            workspace_id,
            from_agent_id=from_agent_id,
            subject=subject,
            body=body,
            to_department_id=to_department_id,
            to_agent_id=to_agent_id,
            project_id=project_id,
        )


def list_messages(
    db: Database,
    workspace_id: str,
    *,
    project_id: str | None = None,
    department_id: str | None = None,
    agent_id: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    where = ["workspace_id = ?"]
    params: list[Any] = [workspace_id]
    if project_id:
        where.append("project_id = ?")
        params.append(project_id)
    if department_id:
        where.append(
            "(to_department_id = ? OR from_agent_id = "
            "(SELECT head_agent_id FROM departments WHERE id = ?))"
        )
        params.extend([department_id, department_id])
    if agent_id:
        where.append("(to_agent_id = ? OR from_agent_id = ?)")
        params.extend([agent_id, agent_id])
    params.append(limit)
    with db.session() as conn:
        rows = fetch_all(
            conn,
            f"SELECT * FROM department_messages WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?",
            tuple(params),
        )
    return [message_public(row) for row in rows]


def mark_message_read(db: Database, workspace_id: str, message_id: str) -> dict[str, Any]:
    with db.session() as conn:
        now = utc_now()
        changed = conn.execute(
            "UPDATE department_messages SET read_at = ? WHERE id = ? AND workspace_id = ?",
            (now, message_id, workspace_id),
        ).rowcount
        if not changed:
            raise MessageNotFound("Message not found.")
        row = fetch_one(
            conn,
            "SELECT * FROM department_messages WHERE id = ? AND workspace_id = ?",
            (message_id, workspace_id),
        )
    return message_public(row)  # type: ignore[arg-type]


def insert_report(
    conn,
    workspace_id: str,
    *,
    project_id: str,
    department_id: str,
    report: str,
    report_mode: str = "local",
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not get_department(conn, department_id):
        raise DepartmentNotFound("Department not found.")
    if not fetch_one(
        conn,
        "SELECT id FROM projects WHERE id = ? AND workspace_id = ?",
        (project_id, workspace_id),
    ):
        raise ProjectNotFound("Project not found.")
    report_id = new_id()
    conn.execute(
        """
        INSERT INTO department_reports
            (id, workspace_id, project_id, department_id, report, report_mode,
             metrics_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            report_id,
            workspace_id,
            project_id,
            department_id,
            report,
            report_mode,
            json.dumps(metrics or {}),
            utc_now(),
        ),
    )
    log_activity(
        conn,
        "department.reported",
        f"{department_id} submitted a performance report for project {project_id}.",
        metadata={"report_id": report_id, "project_id": project_id, "mode": report_mode},
        workspace_id=workspace_id,
    )
    return report_public(
        fetch_one(
            conn,
            "SELECT * FROM department_reports WHERE id = ? AND workspace_id = ?",
            (report_id, workspace_id),
        )
    )


def save_report(
    db: Database,
    workspace_id: str,
    *,
    project_id: str,
    department_id: str,
    report: str,
    report_mode: str = "local",
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    with db.session() as conn:
        return insert_report(
            conn,
            workspace_id,
            project_id=project_id,
            department_id=department_id,
            report=report,
            report_mode=report_mode,
            metrics=metrics,
        )


def list_reports(
    db: Database,
    workspace_id: str,
    *,
    project_id: str | None = None,
    department_id: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    where = ["workspace_id = ?"]
    params: list[Any] = [workspace_id]
    if project_id:
        where.append("project_id = ?")
        params.append(project_id)
    if department_id:
        where.append("department_id = ?")
        params.append(department_id)
    params.append(limit)
    with db.session() as conn:
        rows = fetch_all(
            conn,
            f"SELECT * FROM department_reports WHERE {' AND '.join(where)} ORDER BY created_at DESC LIMIT ?",
            tuple(params),
        )
    return [report_public(row) for row in rows]
