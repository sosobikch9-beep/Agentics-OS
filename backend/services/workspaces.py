"""Multi-tenant workspaces, team membership and role permissions.

Every workspace-scoped table is filtered by ``workspace_id``. Membership checks
run before workspace routes return data, and role permissions gate write
operations. The owner role is a superset of every seeded permission.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from ..database import Database, fetch_all, fetch_one, utc_now
from .activity import log_activity
from .auth import AuthError, _create_workspace, create_session, memberships_for_user
from .security import append_event
from .subscriptions import (
    check_limit,
    create_subscription,
    subscription_public,
    usage_summary,
)

ROLES = ("owner", "admin", "member", "viewer", "client")

ROLE_PERMISSIONS: dict[str, list[str]] = {
    "owner": [
        "workspace.read",
        "workspace.update",
        "workspace.delete",
        "settings.read",
        "settings.write",
        "member.invite",
        "member.remove",
        "member.role",
        "billing.read",
        "billing.manage",
        "lead.read",
        "lead.write",
        "campaign.read",
        "campaign.write",
        "objective.read",
        "objective.write",
        "task.read",
        "task.write",
        "task.execute",
        "approval.read",
        "approval.decide",
        "project.read",
        "project.write",
        "memory.read",
        "memory.write",
        "report.generate",
        "activity.read",
        "platform.read",
        "platform.write",
        "platform.execute",
        "business.read",
        "business.write",
        "business.execute",
        "integration.read",
        "integration.write",
        "outcome.read",
        "outcome.write",
        "outcome.execute",
        "security.read",
        "security.write",
        "security.audit",
        "privacy.read",
        "privacy.write",
        "privacy.execute",
        "secret.read",
        "secret.write",
        "threat.read",
        "threat.write",
        "security.report.read",
        "security.report.generate",
    ],
    "admin": [
        "workspace.read",
        "workspace.update",
        "settings.read",
        "settings.write",
        "member.invite",
        "member.remove",
        "billing.read",
        "lead.read",
        "lead.write",
        "campaign.read",
        "campaign.write",
        "objective.read",
        "objective.write",
        "task.read",
        "task.write",
        "task.execute",
        "approval.read",
        "approval.decide",
        "project.read",
        "project.write",
        "memory.read",
        "memory.write",
        "report.generate",
        "activity.read",
        "platform.read",
        "platform.write",
        "platform.execute",
        "business.read",
        "business.write",
        "business.execute",
        "integration.read",
        "integration.write",
        "outcome.read",
        "outcome.write",
        "security.read",
        "security.write",
        "security.audit",
        "privacy.read",
        "privacy.write",
        "privacy.execute",
        "secret.read",
        "secret.write",
        "threat.read",
        "threat.write",
        "security.report.read",
        "security.report.generate",
    ],
    "member": [
        "workspace.read",
        "settings.read",
        "billing.read",
        "lead.read",
        "lead.write",
        "campaign.read",
        "campaign.write",
        "objective.read",
        "objective.write",
        "task.read",
        "task.write",
        "task.execute",
        "approval.read",
        "approval.decide",
        "project.read",
        "project.write",
        "memory.read",
        "memory.write",
        "report.generate",
        "activity.read",
        "business.read",
        "business.write",
        "integration.read",
        "integration.write",
        "outcome.read",
        "outcome.write",
        "security.read",
        "privacy.read",
        "threat.read",
        "security.report.read",
    ],
    "viewer": [
        "workspace.read",
        "settings.read",
        "billing.read",
        "lead.read",
        "campaign.read",
        "objective.read",
        "task.read",
        "approval.read",
        "project.read",
        "memory.read",
        "activity.read",
        "platform.read",
        "business.read",
        "integration.read",
        "outcome.read",
        "security.read",
        "threat.read",
        "security.report.read",
    ],
    # A client is an external customer invited into their own workspace. The
    # role is deliberately read-only and excludes internal administration,
    # security, billing management and platform operations.
    "client": [
        "workspace.read",
        "settings.read",
        "billing.read",
        "project.read",
        "task.read",
        "approval.read",
        "activity.read",
        "outcome.read",
    ],
}

ONBOARDING_STEPS = ("profile", "workspace", "plan", "first_objective")


class WorkspaceNotFound(LookupError):
    pass


class MembershipNotFound(LookupError):
    pass


class WorkspaceConflict(RuntimeError):
    pass


class PermissionDenied(PermissionError):
    pass


def seed_role_permissions(conn) -> None:
    for role, permissions in ROLE_PERMISSIONS.items():
        for permission in permissions:
            conn.execute(
                """
                INSERT INTO role_permissions (role, permission, allowed, description)
                VALUES (?, ?, 1, '')
                ON CONFLICT(role, permission) DO UPDATE SET allowed = 1
                """,
                (role, permission),
            )


def permissions_for_role(conn, role: str) -> list[str]:
    rows = fetch_all(
        conn,
        "SELECT permission FROM role_permissions WHERE role = ? AND allowed = 1 ORDER BY permission",
        (role,),
    )
    return [row["permission"] for row in rows]


def permission_matrix(conn) -> dict[str, list[str]]:
    return {role: permissions_for_role(conn, role) for role in ROLES}


def membership(conn, workspace_id: str, user_id: str) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        """
        SELECT m.*, w.name AS workspace_name, w.slug
        FROM workspace_members m JOIN workspaces w ON w.id = m.workspace_id
        WHERE m.workspace_id = ? AND m.user_id = ? AND m.status = 'active'
        """,
        (workspace_id, user_id),
    )


def has_permission(conn, workspace_id: str, user_id: str, permission: str) -> bool:
    row = membership(conn, workspace_id, user_id)
    if not row:
        return False
    allowed = set(permissions_for_role(conn, row["role"]))
    return permission in allowed


def require_membership(db: Database, workspace_id: str, user_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = membership(conn, workspace_id, user_id)
    if not row:
        raise WorkspaceNotFound("Workspace not found.")
    return row


def _workspace_row(conn, workspace_id: str) -> dict[str, Any]:
    row = fetch_one(conn, "SELECT * FROM workspaces WHERE id = ?", (workspace_id,))
    if not row:
        raise WorkspaceNotFound("Workspace not found.")
    return row


def _workspace_public(conn, row: dict[str, Any], *, role: str | None = None) -> dict[str, Any]:
    members = fetch_one(
        conn,
        "SELECT COUNT(*) AS c FROM workspace_members WHERE workspace_id = ? AND status = 'active'",
        (row["id"],),
    )
    data = {
        "id": row["id"],
        "name": row["name"],
        "slug": row["slug"],
        "owner_user_id": row.get("owner_user_id"),
        "onboarding_completed": bool(row.get("onboarding_completed")),
        "member_count": int((members or {}).get("c") or 0),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }
    if role:
        data["role"] = role
    return data


def list_workspaces(db: Database, user_id: str) -> list[dict[str, Any]]:
    return memberships_for_user(db, user_id)


def get_workspace(db: Database, workspace_id: str, user_id: str) -> dict[str, Any]:
    with db.session() as conn:
        member = membership(conn, workspace_id, user_id)
        if not member:
            raise WorkspaceNotFound("Workspace not found.")
        row = _workspace_row(conn, workspace_id)
        data = _workspace_public(conn, row, role=member["role"])
        data["subscription"] = subscription_public(conn, workspace_id)
        data["usage"] = usage_summary(conn, workspace_id)
        data["permissions"] = permissions_for_role(conn, member["role"])
    return data


def create_workspace(db: Database, user_id: str, name: str) -> dict[str, Any]:
    with db.session() as conn:
        row = _create_workspace(conn, user_id, name)
        data = _workspace_public(conn, row, role="owner")
        data["subscription"] = subscription_public(conn, row["id"])
    return data


def update_workspace(db: Database, workspace_id: str, user_id: str, name: str) -> dict[str, Any]:
    cleaned = name.strip()
    if len(cleaned) < 2:
        raise WorkspaceConflict("Workspace name must be at least 2 characters.")
    with db.session() as conn:
        member = membership(conn, workspace_id, user_id)
        if not member:
            raise WorkspaceNotFound("Workspace not found.")
        conn.execute(
            "UPDATE workspaces SET name = ?, updated_at = ? WHERE id = ?",
            (cleaned[:120], utc_now(), workspace_id),
        )
        row = _workspace_row(conn, workspace_id)
        data = _workspace_public(conn, row, role=member["role"])
    return data


def list_members(db: Database, workspace_id: str, user_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        if not membership(conn, workspace_id, user_id):
            raise WorkspaceNotFound("Workspace not found.")
        rows = fetch_all(
            conn,
            """
            SELECT m.id, m.role, m.status, m.created_at, u.id AS user_id,
                   u.email, u.name, u.last_login_at
            FROM workspace_members m JOIN users u ON u.id = m.user_id
            WHERE m.workspace_id = ? AND m.status = 'active'
            ORDER BY CASE m.role
                WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 WHEN 'member' THEN 2 ELSE 3 END,
                u.name ASC
            """,
            (workspace_id,),
        )
    return [
        {
            "id": row["id"],
            "user_id": row["user_id"],
            "email": row["email"],
            "name": row["name"],
            "role": row["role"],
            "status": row["status"],
            "last_login_at": row.get("last_login_at"),
            "created_at": row.get("created_at"),
        }
        for row in rows
    ]


def _owner_count(conn, workspace_id: str) -> int:
    row = fetch_one(
        conn,
        "SELECT COUNT(*) AS c FROM workspace_members WHERE workspace_id = ? AND role = 'owner' AND status = 'active'",
        (workspace_id,),
    )
    return int((row or {}).get("c") or 0)


def add_member(
    db: Database,
    workspace_id: str,
    actor_user_id: str,
    *,
    email: str,
    role: str = "member",
) -> dict[str, Any]:
    if role not in ROLES or role == "owner":
        raise WorkspaceConflict("New members can be invited as admin, member, viewer, or client.")
    with db.session() as conn:
        actor = membership(conn, workspace_id, actor_user_id)
        if not actor:
            raise WorkspaceNotFound("Workspace not found.")
        user = fetch_one(conn, "SELECT * FROM users WHERE email = ? AND is_active = 1", (email.strip().lower(),))
        if not user:
            raise MembershipNotFound("No registered account uses that email address.")
        existing = fetch_one(
            conn,
            "SELECT id FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
            (workspace_id, user["id"]),
        )
        if existing:
            raise WorkspaceConflict("That person is already a member of this workspace.")
        check_limit(conn, workspace_id, "members", 1)
        now = utc_now()
        member_id = uuid.uuid4().hex
        conn.execute(
            """
            INSERT INTO workspace_members
                (id, workspace_id, user_id, role, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'active', ?, ?)
            """,
            (member_id, workspace_id, user["id"], role, now, now),
        )
        log_activity(
            conn,
            "workspace.member_added",
            f"{user.get('name') or user['email']} joined the workspace as {role}.",
            metadata={"member_id": member_id, "role": role},
            workspace_id=workspace_id,
        )
        append_event(
            conn,
            workspace_id,
            "access.member_added",
            f"A member joined the workspace as {role}.",
            severity="notice",
            actor_user_id=actor_user_id,
            metadata={"member_id": member_id, "role": role},
        )
        row = fetch_one(
            conn,
            """
            SELECT m.id, m.role, m.status, m.created_at, u.id AS user_id,
                   u.email, u.name, u.last_login_at
            FROM workspace_members m JOIN users u ON u.id = m.user_id
            WHERE m.id = ? AND m.workspace_id = ?
            """,
            (member_id, workspace_id),
        )
    return row  # type: ignore[return-value]


def update_member_role(
    db: Database,
    workspace_id: str,
    actor_user_id: str,
    member_id: str,
    role: str,
) -> dict[str, Any]:
    if role not in ROLES:
        raise WorkspaceConflict("Unknown role.")
    with db.session() as conn:
        if not membership(conn, workspace_id, actor_user_id):
            raise WorkspaceNotFound("Workspace not found.")
        row = fetch_one(
            conn,
            "SELECT * FROM workspace_members WHERE id = ? AND workspace_id = ? AND status = 'active'",
            (member_id, workspace_id),
        )
        if not row:
            raise MembershipNotFound("Member not found.")
        if row["role"] == "owner" and role != "owner" and _owner_count(conn, workspace_id) <= 1:
            raise WorkspaceConflict("A workspace must keep at least one owner.")
        conn.execute(
            "UPDATE workspace_members SET role = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
            (role, utc_now(), member_id, workspace_id),
        )
        log_activity(
            conn,
            "workspace.member_role_changed",
            f"A member's role was changed to {role}.",
            metadata={"member_id": member_id, "role": role},
            workspace_id=workspace_id,
        )
        append_event(
            conn,
            workspace_id,
            "access.member_role_changed",
            f"A member's role was changed to {role}.",
            severity="warning",
            actor_user_id=actor_user_id,
            metadata={"member_id": member_id, "role": role},
        )
        updated = fetch_one(
            conn,
            """
            SELECT m.id, m.role, m.status, m.created_at, u.id AS user_id,
                   u.email, u.name, u.last_login_at
            FROM workspace_members m JOIN users u ON u.id = m.user_id
            WHERE m.id = ? AND m.workspace_id = ?
            """,
            (member_id, workspace_id),
        )
    return updated  # type: ignore[return-value]


def remove_member(
    db: Database,
    workspace_id: str,
    actor_user_id: str,
    member_id: str,
) -> dict[str, Any]:
    with db.session() as conn:
        if not membership(conn, workspace_id, actor_user_id):
            raise WorkspaceNotFound("Workspace not found.")
        row = fetch_one(
            conn,
            "SELECT * FROM workspace_members WHERE id = ? AND workspace_id = ? AND status = 'active'",
            (member_id, workspace_id),
        )
        if not row:
            raise MembershipNotFound("Member not found.")
        if row["role"] == "owner" and _owner_count(conn, workspace_id) <= 1:
            raise WorkspaceConflict("A workspace must keep at least one owner.")
        conn.execute(
            "UPDATE workspace_members SET status = 'removed', updated_at = ? WHERE id = ? AND workspace_id = ?",
            (utc_now(), member_id, workspace_id),
        )
        log_activity(
            conn,
            "workspace.member_removed",
            "A member was removed from the workspace.",
            metadata={"member_id": member_id},
            workspace_id=workspace_id,
        )
        append_event(
            conn,
            workspace_id,
            "access.member_removed",
            "A member was removed from the workspace.",
            severity="warning",
            actor_user_id=actor_user_id,
            metadata={"member_id": member_id},
        )
    return {"removed": True, "id": member_id}


def onboarding_state(db: Database, workspace_id: str, user_id: str) -> dict[str, Any]:
    with db.session() as conn:
        if not membership(conn, workspace_id, user_id):
            raise WorkspaceNotFound("Workspace not found.")
        row = _workspace_row(conn, workspace_id)
        try:
            steps = json.loads(row.get("onboarding_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            steps = {}
    return {
        "workspace_id": workspace_id,
        "completed": bool(row.get("onboarding_completed")),
        "steps": {step: bool(steps.get(step, False)) for step in ONBOARDING_STEPS},
        "next_step": next((step for step in ONBOARDING_STEPS if not steps.get(step)), None),
    }


def update_onboarding(
    db: Database,
    workspace_id: str,
    user_id: str,
    *,
    step: str,
    value: bool = True,
) -> dict[str, Any]:
    if step not in ONBOARDING_STEPS:
        raise WorkspaceConflict("Unknown onboarding step.")
    with db.session() as conn:
        if not membership(conn, workspace_id, user_id):
            raise WorkspaceNotFound("Workspace not found.")
        row = _workspace_row(conn, workspace_id)
        try:
            steps = json.loads(row.get("onboarding_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            steps = {}
        steps[step] = bool(value)
        completed = all(steps.get(item) for item in ONBOARDING_STEPS)
        conn.execute(
            """
            UPDATE workspaces
            SET onboarding_json = ?, onboarding_completed = ?, updated_at = ?
            WHERE id = ?
            """,
            (json.dumps(steps), 1 if completed else 0, utc_now(), workspace_id),
        )
        log_activity(
            conn,
            "workspace.onboarding",
            f"Onboarding step “{step}” was {'completed' if value else 'reopened'}.",
            metadata={"step": step, "completed": completed},
            workspace_id=workspace_id,
        )
    return onboarding_state(db, workspace_id, user_id)


def switch_workspace(db: Database, user_id: str, workspace_id: str) -> dict[str, Any]:
    with db.session() as conn:
        member = membership(conn, workspace_id, user_id)
        if not member:
            raise WorkspaceNotFound("Workspace not found.")
    token = create_session(db, user_id, workspace_id)
    return {"token": token, "workspace_id": workspace_id, "role": member["role"]}
