"""Workspace resolution shared by every data-access module.

Legacy v0.1 requests without a bearer token are mapped to the ``default``
workspace so existing databases and automations keep working. Set
``AGENTICS_ALLOW_ANONYMOUS_DEFAULT=false`` to require authentication.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request

DEFAULT_WORKSPACE_ID = "default"


def bearer_token(request: Request) -> str | None:
    """Return an explicitly supplied ``Authorization: Bearer`` token, if any."""

    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        token = header[7:].strip()
        return token or None
    return None


def session_token(request: Request) -> str | None:
    """Resolve a session from the Authorization header or the secure cookie.

    Bearer tokens remain the primary API mechanism. The HttpOnly cookie is an
    additive convenience for the same-origin browser client.
    """

    token = bearer_token(request)
    if token:
        return token
    cookie_name = getattr(request.app.state, "cookie_name", "agentics_session")
    if cookie_name:
        cookie = request.cookies.get(cookie_name)
        if cookie and cookie.strip():
            return cookie.strip()
    return None


def get_workspace_id(request: Request) -> str:
    token = session_token(request)
    if token:
        # Imported lazily so the auth module can use tenancy helpers too.
        from .services.auth import resolve_session

        session = resolve_session(request.app.state.db, token)
        if not session:
            raise HTTPException(status_code=401, detail="Invalid or expired session.")
        return session["workspace_id"]

    if getattr(request.app.state, "allow_anonymous_default", True):
        return DEFAULT_WORKSPACE_ID
    raise HTTPException(status_code=401, detail="Authentication required.")


def get_current_user(request: Request) -> dict[str, Any] | None:
    token = session_token(request)
    if not token:
        return None
    from .services.auth import resolve_session

    session = resolve_session(request.app.state.db, token)
    if not session:
        raise HTTPException(status_code=401, detail="Invalid or expired session.")
    return session["user"]


def get_auth_session(request: Request) -> dict[str, Any] | None:
    """Return the full session context, or ``None`` for anonymous requests."""
    token = session_token(request)
    if not token:
        return None
    from .services.auth import resolve_session

    session = resolve_session(request.app.state.db, token)
    if not session:
        raise HTTPException(status_code=401, detail="Invalid or expired session.")
    return session


def require_permission(request: Request, permission: str) -> str:
    """Return the workspace id after enforcing a role permission.

    Anonymous access is only honoured when ``AGENTICS_ALLOW_ANONYMOUS_DEFAULT``
    is enabled, and it is limited to the legacy ``default`` workspace. It never
    grants access to a customer workspace.
    """
    token = session_token(request)
    if not token:
        if getattr(request.app.state, "allow_anonymous_default", True):
            return DEFAULT_WORKSPACE_ID
        raise HTTPException(status_code=401, detail="Authentication required.")

    from .services.auth import resolve_session
    from .services.workspaces import has_permission

    session = resolve_session(request.app.state.db, token)
    if not session:
        raise HTTPException(status_code=401, detail="Invalid or expired session.")
    with request.app.state.db.session() as conn:
        allowed = has_permission(
            conn,
            session["workspace_id"],
            session["user"]["id"],
            permission,
        )
    if not allowed:
        raise HTTPException(
            status_code=403,
            detail=f"Your role does not allow '{permission}' in this workspace.",
        )
    return session["workspace_id"]


def require_authenticated_permission(request: Request, permission: str) -> dict[str, Any]:
    """Like :func:`require_permission` but never honours anonymous access.

    Security, privacy and audit endpoints must always be tied to a real session,
    even when the legacy anonymous default workspace is enabled in development.
    """

    token = session_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required.")
    from .services.auth import resolve_session
    from .services.workspaces import has_permission

    session = resolve_session(request.app.state.db, token)
    if not session:
        raise HTTPException(status_code=401, detail="Invalid or expired session.")
    with request.app.state.db.session() as conn:
        allowed = has_permission(
            conn,
            session["workspace_id"],
            session["user"]["id"],
            permission,
        )
    if not allowed:
        raise HTTPException(
            status_code=403,
            detail=f"Your role does not allow '{permission}' in this workspace.",
        )
    return session


def ws_clause(workspace_id: str, alias: str = "") -> tuple[str, tuple[str]]:
    """Return a SQL fragment and parameters for a workspace-scoped WHERE."""
    prefix = f"{alias}." if alias else ""
    return f"{prefix}workspace_id = ?", (workspace_id,)


def new_id() -> str:
    import uuid

    return uuid.uuid4().hex
