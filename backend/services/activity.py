"""Append-only company activity log."""

from __future__ import annotations

import json
from typing import Any

from ..database import utc_now
from ..tenancy import DEFAULT_WORKSPACE_ID


def log_activity(
    conn,
    activity_type: str,
    message: str,
    *,
    agent_id: str | None = None,
    task_id: str | None = None,
    objective_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> None:
    conn.execute(
        """
        INSERT INTO activities
            (workspace_id, type, message, agent_id, task_id, objective_id, metadata, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            workspace_id,
            activity_type,
            message,
            agent_id,
            task_id,
            objective_id,
            json.dumps(metadata or {}),
            utc_now(),
        ),
    )
