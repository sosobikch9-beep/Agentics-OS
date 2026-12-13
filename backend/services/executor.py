"""Task execution.

A task only becomes `completed` after a real model response is received and
stored. Any failure is recorded as `failed` with the actual error. Tasks marked
as external actions cannot run until a human approval exists.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from ..database import Database, fetch_all, fetch_one, utc_now
from ..serializers import approval_public, task_public
from ..tenancy import DEFAULT_WORKSPACE_ID
from .activity import log_activity
from .approvals import ApprovalConflict, ensure_approval, has_approved
from .llm import LLMError, LLMProvider

logger = logging.getLogger(__name__)


class TaskNotFound(LookupError):
    pass


class TaskConflict(RuntimeError):
    pass


TASK_SELECT = """
    SELECT t.*,
           a.name AS agent_name,
           a.title AS agent_title,
           a.color AS agent_color,
           a.system_prompt AS agent_prompt,
           o.title AS objective_title,
           o.description AS objective_description
    FROM tasks t
    LEFT JOIN agents a ON a.id = t.agent_id
    LEFT JOIN objectives o ON o.id = t.objective_id
"""


def _get_task(db: Database, task_id: str, workspace_id: str = DEFAULT_WORKSPACE_ID) -> dict[str, Any]:
    with db.session() as conn:
        task = fetch_one(
            conn,
            TASK_SELECT + " WHERE t.id = ? AND t.workspace_id = ?",
            (task_id, workspace_id),
        )
    if not task:
        raise TaskNotFound("Task not found.")
    return task


def _prompt(task: dict[str, Any], memories: list[dict[str, Any]]) -> list[dict[str, str]]:
    system = (
        (task.get("agent_prompt") or "You are a specialist agent inside Agentics OS.")
        + "\n\nYou are executing one assigned task inside Agentics OS. "
        "Follow the task exactly. Never claim that an action was performed, published, sent, "
        "deployed, purchased, or measured unless the task result itself proves it. "
        "External actions require explicit human approval and must be presented as drafts."
    )
    memory_block = ""
    if memories:
        memory_block = "\n\nRelevant company memory (may be incomplete — verify before relying on it):\n" + "\n".join(
            f"- {m['title']}: {m['content'][:600]}" for m in memories
        )
    objective = task.get("objective_title") or "Standalone task (no parent objective)"
    description = task.get("objective_description") or ""
    user = f"""OBJECTIVE: {objective}
{f"Objective context: {description}" if description else ""}

TASK: {task['title']}
TASK BRIEF: {task.get('description') or '(no extra detail)'}
{memory_block}

Produce the actual deliverable for this task in Markdown. Be concrete and useful.
If the task would require an external action, provide the draft/material and clearly state that it awaits human approval.
Do not describe these instructions. Do not claim any unperformed action.
"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _fail_task(
    db: Database,
    task: dict[str, Any],
    message: str,
    *,
    activity_type: str = "task.failed",
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        conn.execute(
            "UPDATE tasks SET status = 'failed', error = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
            (message[:2000], now, task["id"], workspace_id),
        )
        log_activity(
            conn,
            activity_type,
            f"Task “{task['title']}” failed: {message[:300]}",
            agent_id=task.get("agent_id"),
            task_id=task["id"],
            objective_id=task.get("objective_id"),
            metadata={"error": message[:500]},
            workspace_id=workspace_id,
        )
        row = fetch_one(
            conn,
            TASK_SELECT + " WHERE t.id = ? AND t.workspace_id = ?",
            (task["id"], workspace_id),
        )
    return {
        "task": task_public(row),  # type: ignore[arg-type]
        "approval": None,
        "message": message,
    }


async def execute_task(
    db: Database,
    task_id: str,
    provider: LLMProvider | None,
    settings: dict[str, Any],
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> dict[str, Any]:
    task = _get_task(db, task_id, workspace_id)

    if task["status"] == "completed":
        raise TaskConflict("This task is already completed. Re-run is not allowed.")
    if task["status"] == "running":
        raise TaskConflict("This task is already running.")
    if task["status"] == "cancelled":
        raise TaskConflict("This task was cancelled and cannot be executed.")

    # Approval gate: checked before any model call.
    if task.get("approval_required"):
        with db.session() as conn:
            approved = has_approved(conn, task_id, workspace_id)
            if not approved:
                approval = ensure_approval(
                    conn,
                    task,
                    reason=task.get("approval_reason"),
                    workspace_id=workspace_id,
                )
                row = fetch_one(
                    conn,
                    TASK_SELECT + " WHERE t.id = ? AND t.workspace_id = ?",
                    (task_id, workspace_id),
                )
                approval_row = fetch_one(
                    conn,
                    """
                    SELECT ap.*, t.title AS task_title, t.agent_id, t.objective_id, t.status AS task_status
                    FROM approvals ap JOIN tasks t ON t.id = ap.task_id
                    WHERE ap.id = ? AND ap.workspace_id = ?
                    """,
                    (approval["id"], workspace_id),
                )
            else:
                approval_row = None
        if not approved:
            return {
                "task": task_public(row),  # type: ignore[arg-type]
                "approval": approval_public(approval_row) if approval_row else None,
                "message": "This task requires human approval before execution. It is now waiting in the Approval Center.",
            }

    with db.session() as conn:
        now = utc_now()
        updated = conn.execute(
            """
            UPDATE tasks SET status = 'running', error = NULL, started_at = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ? AND status IN ('pending', 'failed', 'waiting_approval')
            """,
            (now, now, task_id, workspace_id),
        ).rowcount
        if not updated:
            current = fetch_one(
                conn,
                "SELECT status FROM tasks WHERE id = ? AND workspace_id = ?",
                (task_id, workspace_id),
            )
            status = current["status"] if current else "unknown"
            raise TaskConflict(f"Task cannot be started from status '{status}'.")
        log_activity(
            conn,
            "task.started",
            f"{task.get('agent_name') or 'An agent'} started “{task['title']}”.",
            agent_id=task.get("agent_id"),
            task_id=task_id,
            objective_id=task.get("objective_id"),
            workspace_id=workspace_id,
        )
        memories = fetch_all(
            conn,
            "SELECT title, content FROM memories WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 4",
            (workspace_id,),
        )

    if provider is None:
        return _fail_task(
            db,
            task,
            "The model provider is disabled. Enable Ollama in Settings before running tasks.",
            workspace_id=workspace_id,
        )

    try:
        output = await provider.chat(
            _prompt(task, memories),
            max_tokens=int(settings.get("max_tokens", 1400)),
        )
    except LLMError as exc:
        return _fail_task(db, task, str(exc), workspace_id=workspace_id)
    except Exception as exc:  # keep the task state honest on unexpected provider bugs
        logger.exception("Unexpected execution error for task %s", task_id)
        return _fail_task(
            db,
            task,
            f"Unexpected execution error: {type(exc).__name__}.",
            workspace_id=workspace_id,
        )

    if not output or not output.strip():
        return _fail_task(
            db,
            task,
            "The model returned an empty response; no deliverable was stored.",
            workspace_id=workspace_id,
        )

    now = utc_now()
    memory_id = uuid.uuid4().hex
    with db.session() as conn:
        conn.execute(
            """
            UPDATE tasks
            SET status = 'completed', output = ?, error = NULL, completed_at = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (output, now, now, task_id, workspace_id),
        )
        if task.get("objective_id"):
            conn.execute(
                """
                UPDATE objectives SET status = 'active', updated_at = ?
                WHERE id = ? AND workspace_id = ? AND status IN ('new', 'planned')
                """,
                (now, task["objective_id"], workspace_id),
            )
        conn.execute(
            """
            INSERT INTO memories
                (id, workspace_id, title, content, category, source, agent_id, created_at)
            VALUES (?, ?, ?, ?, 'task_output', ?, ?, ?)
            """,
            (
                memory_id,
                workspace_id,
                f"{task.get('agent_name') or task.get('agent_id') or 'Agent'}: {task['title']}"[:160],
                output[:20000],
                f"task:{task_id}",
                task.get("agent_id"),
                now,
            ),
        )
        log_activity(
            conn,
            "task.completed",
            f"{task.get('agent_name') or 'An agent'} completed “{task['title']}”.",
            agent_id=task.get("agent_id"),
            task_id=task_id,
            objective_id=task.get("objective_id"),
            metadata={"characters": len(output), "memory_id": memory_id},
            workspace_id=workspace_id,
        )
        row = fetch_one(
            conn,
            TASK_SELECT + " WHERE t.id = ? AND t.workspace_id = ?",
            (task_id, workspace_id),
        )

    return {
        "task": task_public(row),  # type: ignore[arg-type]
        "approval": None,
        "message": "Task completed and its output was saved to company memory.",
    }
