"""Agent registry.

Agents are data-driven JSON definitions so the roster can grow to 40+ without
touching application code. Definitions are validated and upserted into SQLite
on startup; human-edited status fields are preserved across restarts.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..database import Database, fetch_all, utc_now

DEFINITIONS_DIR = Path(__file__).resolve().parent / "definitions"
REQUIRED_FIELDS = ("id", "name", "title", "description", "system_prompt", "responsibilities")


def load_definitions() -> list[dict[str, Any]]:
    definitions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in sorted(DEFINITIONS_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid agent definition {path.name}: {exc}") from exc
        missing = [field for field in REQUIRED_FIELDS if not data.get(field)]
        if missing:
            raise ValueError(f"Agent definition {path.name} is missing: {', '.join(missing)}")
        if data["id"] in seen:
            raise ValueError(f"Duplicate agent id: {data['id']}")
        if not isinstance(data["responsibilities"], list):
            raise ValueError(f"Agent {data['id']}: responsibilities must be a list")
        seen.add(data["id"])
        definitions.append(data)
    if not definitions:
        raise ValueError("No agent definitions found")
    return definitions


def seed_agents(db: Database) -> None:
    now = utc_now()
    with db.session() as conn:
        for definition in load_definitions():
            conn.execute(
                """
                INSERT INTO agents
                    (id, name, title, description, system_prompt, responsibilities,
                     status, color, sort_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    title = excluded.title,
                    description = excluded.description,
                    system_prompt = excluded.system_prompt,
                    responsibilities = excluded.responsibilities,
                    color = excluded.color,
                    sort_order = excluded.sort_order,
                    updated_at = excluded.updated_at
                """,
                (
                    definition["id"],
                    definition["name"],
                    definition["title"],
                    definition["description"],
                    definition["system_prompt"],
                    json.dumps(definition["responsibilities"]),
                    definition.get("color", "#6C8CFF"),
                    int(definition.get("sort_order", 0)),
                    now,
                    now,
                ),
            )


def list_agents(conn, workspace_id: str | None = None) -> list[dict[str, Any]]:
    if workspace_id:
        return fetch_all(
            conn,
            """
            SELECT a.*,
                   COUNT(t.id) AS task_count,
                   SUM(CASE WHEN t.status = 'completed' THEN 1 ELSE 0 END) AS completed_count,
                   SUM(CASE WHEN t.status IN ('pending', 'running', 'waiting_approval') THEN 1 ELSE 0 END) AS active_count
            FROM agents a
            LEFT JOIN tasks t ON t.agent_id = a.id AND t.workspace_id = ?
            GROUP BY a.id
            ORDER BY a.sort_order ASC, a.name ASC
            """,
            (workspace_id,),
        )
    return fetch_all(
        conn,
        """
        SELECT a.*,
               COUNT(t.id) AS task_count,
               SUM(CASE WHEN t.status = 'completed' THEN 1 ELSE 0 END) AS completed_count,
               SUM(CASE WHEN t.status IN ('pending', 'running', 'waiting_approval') THEN 1 ELSE 0 END) AS active_count
        FROM agents a
        LEFT JOIN tasks t ON t.agent_id = a.id
        GROUP BY a.id
        ORDER BY a.sort_order ASC, a.name ASC
        """,
    )
