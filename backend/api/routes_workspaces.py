"""Workspace, team, role and onboarding endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from ..saas_models import (
    MemberInvite,
    MemberRoleUpdate,
    OnboardingUpdate,
    WorkspaceCreate,
    WorkspaceUpdate,
)
from ..services import workspaces as workspace_service
from ..services.auth import memberships_for_user
from ..services.subscriptions import PlanLimitExceeded
from ..tenancy import (
    DEFAULT_WORKSPACE_ID,
    get_auth_session,
    get_current_user,
    require_permission,
)
from .deps import get_db

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def _require_user(request: Request) -> dict:
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return user


def _active_workspace(request: Request, workspace_id: str, permission: str) -> tuple[str, dict | None]:
    """Reconcile the path workspace with the active session.

    A bearer token always targets the workspace it was issued for. Legacy
    anonymous access may only target the ``default`` workspace. This prevents a
    token for one workspace from silently mutating another.
    """
    session = get_auth_session(request)
    if not session:
        if workspace_id == DEFAULT_WORKSPACE_ID and getattr(
            request.app.state, "allow_anonymous_default", True
        ):
            return DEFAULT_WORKSPACE_ID, None
        raise HTTPException(status_code=401, detail="Authentication required.")
    if session["workspace_id"] != workspace_id:
        raise HTTPException(
            status_code=403,
            detail="Switch to that workspace before making changes to it.",
        )
    return require_permission(request, permission), session


def _error(exc: Exception) -> HTTPException:
    if isinstance(exc, PlanLimitExceeded):
        return HTTPException(
            status_code=402,
            detail={
                "message": str(exc),
                "metric": exc.metric,
                "used": exc.used,
                "limit": exc.limit,
                "plan": exc.plan_name,
            },
        )
    if isinstance(exc, (workspace_service.WorkspaceNotFound, workspace_service.MembershipNotFound)):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, workspace_service.PermissionDenied):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, workspace_service.WorkspaceConflict):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@router.get("")
def list_workspaces(request: Request):
    session = get_auth_session(request)
    if not session:
        return {
            "workspaces": [
                {
                    "id": DEFAULT_WORKSPACE_ID,
                    "name": "Default workspace",
                    "slug": "default",
                    "role": "legacy",
                    "member_count": None,
                }
            ],
            "total": 1,
        }
    rows = memberships_for_user(get_db(request), session["user"]["id"])
    return {"workspaces": rows, "total": len(rows)}


@router.get("/permissions")
def role_permissions(request: Request):
    with get_db(request).session() as conn:
        return {
            "roles": list(workspace_service.ROLES),
            "permissions": workspace_service.permission_matrix(conn),
        }


@router.post("", status_code=201)
def create_workspace(payload: WorkspaceCreate, request: Request):
    user = _require_user(request)
    try:
        return workspace_service.create_workspace(get_db(request), user["id"], payload.name)
    except Exception as exc:  # mapped below
        raise _error(exc) from exc


@router.get("/{workspace_id}")
def get_workspace(workspace_id: str, request: Request):
    user = get_current_user(request)
    if not user:
        if workspace_id != DEFAULT_WORKSPACE_ID:
            raise HTTPException(status_code=401, detail="Authentication required.")
        with get_db(request).session() as conn:
            from ..database import fetch_one

            row = fetch_one(conn, "SELECT * FROM workspaces WHERE id = ?", (DEFAULT_WORKSPACE_ID,))
            if not row:
                raise HTTPException(status_code=404, detail="Workspace not found.")
            from ..services.subscriptions import subscription_public, usage_summary

            return {
                "id": row["id"],
                "name": row["name"],
                "slug": row["slug"],
                "role": "legacy",
                "onboarding_completed": True,
                "subscription": subscription_public(conn, DEFAULT_WORKSPACE_ID),
                "usage": usage_summary(conn, DEFAULT_WORKSPACE_ID),
                "permissions": ["*"],
            }
    try:
        return workspace_service.get_workspace(get_db(request), workspace_id, user["id"])
    except Exception as exc:
        raise _error(exc) from exc


@router.patch("/{workspace_id}")
def update_workspace(workspace_id: str, payload: WorkspaceUpdate, request: Request):
    workspace_id, _session = _active_workspace(request, workspace_id, "workspace.update")
    user = _require_user(request)
    try:
        return workspace_service.update_workspace(
            get_db(request), workspace_id, user["id"], payload.name
        )
    except Exception as exc:
        raise _error(exc) from exc


@router.get("/{workspace_id}/members")
def members(workspace_id: str, request: Request):
    user = _require_user(request)
    try:
        rows = workspace_service.list_members(get_db(request), workspace_id, user["id"])
    except Exception as exc:
        raise _error(exc) from exc
    return {"members": rows, "total": len(rows)}


@router.post("/{workspace_id}/members", status_code=201)
def invite_member(workspace_id: str, payload: MemberInvite, request: Request):
    workspace_id, _session = _active_workspace(request, workspace_id, "member.invite")
    user = _require_user(request)
    try:
        return workspace_service.add_member(
            get_db(request),
            workspace_id,
            user["id"],
            email=payload.email,
            role=payload.role,
        )
    except Exception as exc:
        raise _error(exc) from exc


@router.patch("/{workspace_id}/members/{member_id}")
def update_member(workspace_id: str, member_id: str, payload: MemberRoleUpdate, request: Request):
    workspace_id, _session = _active_workspace(request, workspace_id, "member.role")
    user = _require_user(request)
    try:
        return workspace_service.update_member_role(
            get_db(request), workspace_id, user["id"], member_id, payload.role
        )
    except Exception as exc:
        raise _error(exc) from exc


@router.delete("/{workspace_id}/members/{member_id}")
def delete_member(workspace_id: str, member_id: str, request: Request):
    workspace_id, _session = _active_workspace(request, workspace_id, "member.remove")
    user = _require_user(request)
    try:
        return workspace_service.remove_member(get_db(request), workspace_id, user["id"], member_id)
    except Exception as exc:
        raise _error(exc) from exc


@router.get("/{workspace_id}/onboarding")
def onboarding(workspace_id: str, request: Request):
    user = _require_user(request)
    try:
        return workspace_service.onboarding_state(get_db(request), workspace_id, user["id"])
    except Exception as exc:
        raise _error(exc) from exc


@router.post("/{workspace_id}/onboarding")
def update_onboarding(workspace_id: str, payload: OnboardingUpdate, request: Request):
    user = _require_user(request)
    try:
        return workspace_service.update_onboarding(
            get_db(request),
            workspace_id,
            user["id"],
            step=payload.step,
            value=payload.value,
        )
    except Exception as exc:
        raise _error(exc) from exc


@router.post("/{workspace_id}/switch")
def switch_workspace(workspace_id: str, request: Request):
    user = _require_user(request)
    try:
        return workspace_service.switch_workspace(get_db(request), user["id"], workspace_id)
    except Exception as exc:
        raise _error(exc) from exc
