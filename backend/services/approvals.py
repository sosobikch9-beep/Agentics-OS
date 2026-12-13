"""Human approval workflow.

Any task flagged as an external action is blocked until a human explicitly
approves it. Rejecting an approval cancels the task. There is deliberately no
setting to bypass this gate in v0.1.
"""

from __future__ import annotations

import uuid

from ..database import Database, fetch_one, utc_now
from ..serializers import approval_public
from ..tenancy import DEFAULT_WORKSPACE_ID
from .activity import log_activity


class ApprovalNotFound(LookupError):
    pass


class ApprovalConflict(RuntimeError):
    pass


def get_pending_approval(conn, task_id: str, workspace_id: str = DEFAULT_WORKSPACE_ID):
    return fetch_one(
        conn,
        "SELECT * FROM approvals WHERE task_id = ? AND workspace_id = ? AND status = 'pending'",
        (task_id, workspace_id),
    )


def has_approved(conn, task_id: str, workspace_id: str = DEFAULT_WORKSPACE_ID) -> bool:
    row = fetch_one(
        conn,
        "SELECT id FROM approvals WHERE task_id = ? AND workspace_id = ? AND status = 'approved' LIMIT 1",
        (task_id, workspace_id),
    )
    return row is not None


def ensure_approval(
    conn,
    task: dict,
    *,
    reason: str | None = None,
    requested_by: str = "ceo",
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> dict:
    """Create a pending approval for a task and move it to waiting_approval."""
    existing = get_pending_approval(conn, task["id"], workspace_id)
    if existing:
        conn.execute(
            "UPDATE tasks SET status = 'waiting_approval', updated_at = ? WHERE id = ? AND workspace_id = ? AND status != 'completed'",
            (utc_now(), task["id"], workspace_id),
        )
        return existing

    approval_id = uuid.uuid4().hex
    now = utc_now()
    summary = f"Approve external action for task: {task['title']}"
    conn.execute(
        """
        INSERT INTO approvals
            (id, workspace_id, task_id, action_type, summary, status, requested_by, created_at)
        VALUES (?, ?, ?, 'external_action', ?, 'pending', ?, ?)
        """,
        (approval_id, workspace_id, task["id"], summary, requested_by, now),
    )
    conn.execute(
        "UPDATE tasks SET status = 'waiting_approval', updated_at = ? WHERE id = ? AND workspace_id = ? AND status != 'completed'",
        (now, task["id"], workspace_id),
    )
    log_activity(
        conn,
        "approval.requested",
        f"Human approval requested for “{task['title']}”.",
        task_id=task["id"],
        objective_id=task.get("objective_id"),
        agent_id=task.get("agent_id"),
        metadata={"approval_id": approval_id, "reason": reason or task.get("approval_reason")},
        workspace_id=workspace_id,
    )
    return fetch_one(
        conn,
        "SELECT * FROM approvals WHERE id = ? AND workspace_id = ?",
        (approval_id, workspace_id),
    )  # type: ignore[return-value]


def decide_approval(
    db: Database,
    approval_id: str,
    decision: str,
    note: str = "",
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> dict:
    if decision not in ("approved", "rejected"):
        raise ApprovalConflict("Decision must be 'approved' or 'rejected'.")

    with db.session() as conn:
        approval = fetch_one(
            conn,
            "SELECT * FROM approvals WHERE id = ? AND workspace_id = ?",
            (approval_id, workspace_id),
        )
        if not approval:
            raise ApprovalNotFound("Approval not found.")
        if approval["status"] != "pending":
            raise ApprovalConflict("This approval has already been decided.")
        task = fetch_one(
            conn,
            "SELECT * FROM tasks WHERE id = ? AND workspace_id = ?",
            (approval["task_id"], workspace_id),
        )
        if not task:
            raise ApprovalNotFound("Approval task not found.")

        now = utc_now()
        conn.execute(
            """
            UPDATE approvals
            SET status = ?, decided_by = 'human', decision_note = ?, decided_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (decision, note, now, approval_id, workspace_id),
        )

        if decision == "approved":
            if task["status"] == "waiting_approval":
                conn.execute(
                    "UPDATE tasks SET status = 'pending', updated_at = ? WHERE id = ? AND workspace_id = ?",
                    (now, task["id"], workspace_id),
                )
            message = f"Human approved external action for “{task['title']}”."
            activity_type = "approval.approved"
        else:
            if task["status"] not in ("completed", "running"):
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'cancelled', error = ?, updated_at = ?
                    WHERE id = ? AND workspace_id = ?
                    """,
                    ("External action rejected by human reviewer.", now, task["id"], workspace_id),
                )
            message = f"Human rejected external action for “{task['title']}”; task cancelled."
            activity_type = "approval.rejected"

        log_activity(
            conn,
            activity_type,
            message,
            task_id=task["id"],
            objective_id=task.get("objective_id"),
            agent_id=task.get("agent_id"),
            metadata={"approval_id": approval_id, "note": note},
            workspace_id=workspace_id,
        )
        row = fetch_one(
            conn,
            """
            SELECT ap.*, t.title AS task_title, t.agent_id, t.objective_id, t.status AS task_status
            FROM approvals ap JOIN tasks t ON t.id = ap.task_id
            WHERE ap.id = ? AND ap.workspace_id = ?
            """,
            (approval_id, workspace_id),
        )
        return approval_public(row)  # type: ignore[arg-type]
