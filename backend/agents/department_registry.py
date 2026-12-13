"""Department registry.

Departments and their permission matrix are data-driven so the executive
structure can be extended without changing route or orchestration code. The
definitions are seeded into SQLite on startup; project data, messages, task
history and reports remain workspace-scoped.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..database import Database, PostgresDatabase, fetch_all, fetch_one, utc_now

DEPARTMENTS_PATH = Path(__file__).resolve().parent / "departments.json"
REQUIRED_FIELDS = ("id", "name", "description", "head_agent_id", "agents", "powers")


def load_definitions() -> dict[str, Any]:
    try:
        data = json.loads(DEPARTMENTS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid department definition: {exc}") from exc

    departments = data.get("departments")
    permissions = data.get("permissions")
    if not isinstance(departments, list) or not departments:
        raise ValueError("Department definitions must contain a non-empty departments list.")
    if not isinstance(permissions, dict):
        raise ValueError("Department definitions must contain a permissions object.")

    seen: set[str] = set()
    for item in departments:
        missing = [field for field in REQUIRED_FIELDS if not item.get(field)]
        if missing:
            raise ValueError(f"Department is missing: {', '.join(missing)}")
        if item["id"] in seen:
            raise ValueError(f"Duplicate department id: {item['id']}")
        if not isinstance(item["agents"], list) or not item["agents"]:
            raise ValueError(f"Department {item['id']} must list at least one agent.")
        if item["head_agent_id"] not in item["agents"]:
            raise ValueError(f"Department {item['id']} head must be one of its agents.")
        if not isinstance(item["powers"], list):
            raise ValueError(f"Department {item['id']} powers must be a list.")
        seen.add(item["id"])
    return data


def _department_columns(db: Database | PostgresDatabase, conn) -> set[str]:
    """Return the existing ``departments`` column names for either backend."""

    if getattr(db, "is_postgres", False):
        rows = fetch_all(
            conn,
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = current_schema() AND table_name = 'departments'
            """,
        )
        return {row["column_name"] for row in rows}
    return {row[1] for row in conn.execute("PRAGMA table_info(departments)")}


def _ensure_columns(db: Database | PostgresDatabase, conn) -> None:
    """Add later v0.3 definition columns to databases created from 002."""

    columns = _department_columns(db, conn)
    if "instructions" not in columns:
        conn.execute("ALTER TABLE departments ADD COLUMN instructions TEXT NOT NULL DEFAULT ''")
    if "agents" not in columns:
        conn.execute("ALTER TABLE departments ADD COLUMN agents TEXT NOT NULL DEFAULT '[]'")


def seed_departments(db: Database | PostgresDatabase) -> None:
    definitions = load_definitions()
    now = utc_now()
    with db.session() as conn:
        _ensure_columns(db, conn)
        for department in definitions["departments"]:
            conn.execute(
                """
                INSERT INTO departments
                    (id, name, description, instructions, head_agent_id, agents, powers,
                     color, sort_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    instructions = excluded.instructions,
                    head_agent_id = excluded.head_agent_id,
                    agents = excluded.agents,
                    powers = excluded.powers,
                    color = excluded.color,
                    sort_order = excluded.sort_order,
                    updated_at = excluded.updated_at
                """,
                (
                    department["id"],
                    department["name"],
                    department["description"],
                    department.get("instructions", ""),
                    department["head_agent_id"],
                    json.dumps(department["agents"]),
                    json.dumps(department["powers"]),
                    department.get("color", "#6C8CFF"),
                    int(department.get("sort_order", 0)),
                    now,
                    now,
                ),
            )

        for agent_id, actions in definitions["permissions"].items():
            if not isinstance(actions, list):
                raise ValueError(f"Permissions for {agent_id} must be a list.")
            for action in actions:
                conn.execute(
                    """
                    INSERT INTO agent_permissions (agent_id, action, allowed, description)
                    VALUES (?, ?, 1, '')
                    ON CONFLICT(agent_id, action) DO UPDATE SET allowed = 1
                    """,
                    (agent_id, str(action)),
                )

    # Make sure every department head is a real seeded agent.
    with db.session() as conn:
        for department in definitions["departments"]:
            row = fetch_one(
                conn,
                "SELECT id FROM agents WHERE id = ?",
                (department["head_agent_id"],),
            )
            if not row:
                raise ValueError(
                    f"Department {department['id']} head agent "
                    f"{department['head_agent_id']} is not registered."
                )


def _decode(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return fallback


def get_department(conn, department_id: str) -> dict[str, Any] | None:
    row = fetch_one(conn, "SELECT * FROM departments WHERE id = ?", (department_id,))
    if not row:
        return None
    row["agents"] = _decode(row.get("agents"), [])
    row["powers"] = _decode(row.get("powers"), [])
    return row


def list_departments(conn, workspace_id: str | None = None) -> list[dict[str, Any]]:
    rows = fetch_all(conn, "SELECT * FROM departments ORDER BY sort_order ASC, name ASC")
    for row in rows:
        row["agents"] = _decode(row.get("agents"), [])
        row["powers"] = _decode(row.get("powers"), [])
        if workspace_id:
            counts = fetch_one(
                conn,
                """
                SELECT COUNT(*) AS task_count,
                       SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed_count,
                       SUM(CASE WHEN status IN ('pending', 'running', 'waiting_approval') THEN 1 ELSE 0 END) AS active_count
                FROM tasks WHERE workspace_id = ? AND department_id = ?
                """,
                (workspace_id, row["id"]),
            )
            row["task_count"] = int((counts or {}).get("task_count") or 0)
            row["completed_count"] = int((counts or {}).get("completed_count") or 0)
            row["active_count"] = int((counts or {}).get("active_count") or 0)
            report = fetch_one(
                conn,
                "SELECT COUNT(*) AS count FROM department_reports WHERE workspace_id = ? AND department_id = ?",
                (workspace_id, row["id"]),
            )
            row["report_count"] = int((report or {}).get("count") or 0)
    return rows


def department_agents(conn, department: dict[str, Any]) -> list[dict[str, Any]]:
    agent_ids = department.get("agents") or []
    agents: list[dict[str, Any]] = []
    for agent_id in agent_ids:
        row = fetch_one(conn, "SELECT * FROM agents WHERE id = ?", (agent_id,))
        if not row:
            continue
        row["permissions"] = sorted(list_permissions(conn, agent_id))
        agents.append(row)
    return agents


def list_permissions(conn, agent_id: str) -> set[str]:
    rows = fetch_all(
        conn,
        "SELECT action FROM agent_permissions WHERE agent_id = ? AND allowed = 1",
        (agent_id,),
    )
    return {row["action"] for row in rows}


def agent_can(conn, agent_id: str, action: str) -> bool:
    return action in list_permissions(conn, agent_id)


def department_for_agent(conn, agent_id: str) -> dict[str, Any] | None:
    for department in list_departments(conn):
        if agent_id in department["agents"]:
            return department
    return None
