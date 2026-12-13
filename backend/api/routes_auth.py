"""Authentication, session and account endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response

from ..saas_models import LoginRequest, PasswordChange, ProfileUpdate, RegisterRequest
from ..services import auth
from ..tenancy import DEFAULT_WORKSPACE_ID, get_auth_session, session_token
from .deps import get_db

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_session_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=getattr(request.app.state, "cookie_name", "agentics_session"),
        value=token,
        max_age=auth.SESSION_DAYS * 24 * 60 * 60,
        httponly=True,
        secure=bool(getattr(request.app.state, "cookie_secure", False)),
        samesite=getattr(request.app.state, "cookie_samesite", "lax"),
        path="/",
    )


def _clear_session_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=getattr(request.app.state, "cookie_name", "agentics_session"),
        path="/",
    )



def _auth_error(exc: Exception) -> HTTPException:
    if isinstance(exc, auth.InvalidCredentials):
        return HTTPException(status_code=401, detail=str(exc))
    if isinstance(exc, auth.EmailTaken):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


def _client_ip(request: Request) -> str | None:
    """Best-effort client identity, honouring proxy headers only when trusted."""

    if getattr(request.app.state, "trust_proxy_headers", False):
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip() or None
        real_ip = request.headers.get("x-real-ip", "").strip()
        if real_ip:
            return real_ip
    return getattr(request.client, "host", None)


def _session_or_401(request: Request) -> dict:
    session = get_auth_session(request)
    if not session:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return session


@router.post("/register", status_code=201)
def register(payload: RegisterRequest, request: Request, response: Response):
    try:
        result = auth.register(
            get_db(request),
            email=payload.email,
            password=payload.password,
            name=payload.name,
            workspace_name=payload.workspace_name,
            ip_address=_client_ip(request),
        )
    except auth.AuthError as exc:
        raise _auth_error(exc) from exc
    result["billing_mode"] = getattr(request.app.state, "billing_mode", "simulated")
    _set_session_cookie(response, request, result["token"])
    return result


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response):
    try:
        result = auth.login(
            get_db(request),
            email=payload.email,
            password=payload.password,
            workspace_id=payload.workspace_id,
            ip_address=_client_ip(request),
            user_agent=request.headers.get("user-agent", ""),
        )
    except auth.AuthError as exc:
        raise _auth_error(exc) from exc
    result["billing_mode"] = getattr(request.app.state, "billing_mode", "simulated")
    _set_session_cookie(response, request, result["token"])
    return result


@router.post("/logout")
def logout(request: Request, response: Response):
    token = session_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="No session token was provided.")
    session = get_auth_session(request)
    revoked = auth.revoke_session(get_db(request), token)
    if session:
        from ..services.security import record_event

        record_event(
            request.app.state.db,
            session["workspace_id"],
            "auth.logout",
            "A user signed out.",
            severity="info",
            actor_user_id=session["user"]["id"],
            session_id=session.get("session_id"),
            ip_address=_client_ip(request),
        )
    _clear_session_cookie(response, request)
    return {"logged_out": revoked}


@router.get("/sessions")
def sessions(request: Request):
    """List the caller's own sessions. Tokens and token hashes are never returned."""

    session = _session_or_401(request)
    return {
        "sessions": auth.list_user_sessions(
            get_db(request),
            session["user"]["id"],
            current_session_id=session.get("session_id"),
        )
    }


@router.post("/sessions/revoke-others")
def revoke_other_sessions(request: Request):
    session = _session_or_401(request)
    revoked = auth.revoke_other_sessions(
        get_db(request),
        session["user"]["id"],
        keep_session_id=session.get("session_id"),
    )
    from ..services.security import record_event

    record_event(
        request.app.state.db,
        session["workspace_id"],
        "auth.sessions_revoked",
        f"{revoked} other session(s) were revoked.",
        severity="notice",
        actor_user_id=session["user"]["id"],
        session_id=session.get("session_id"),
        ip_address=_client_ip(request),
        metadata={"revoked": revoked},
    )
    return {"revoked": revoked}


@router.post("/sessions/{session_id}/revoke")
def revoke_session_by_id(session_id: str, request: Request):
    session = _session_or_401(request)
    revoked = auth.revoke_session_by_id(
        get_db(request), session["user"]["id"], session_id
    )
    if not revoked:
        raise HTTPException(status_code=404, detail="Session not found or already revoked.")
    from ..services.security import record_event

    record_event(
        request.app.state.db,
        session["workspace_id"],
        "auth.session_revoked",
        "A session was revoked.",
        severity="notice",
        actor_user_id=session["user"]["id"],
        session_id=session.get("session_id"),
        ip_address=_client_ip(request),
        metadata={"revoked_session_id": session_id},
    )
    return {"revoked": True, "id": session_id}


@router.get("/me")
def me(request: Request):
    try:
        session = get_auth_session(request)
    except HTTPException:
        raise
    if not session:
        allow_anonymous = getattr(request.app.state, "allow_anonymous_default", True)
        return {
            "authenticated": False,
            "anonymous": allow_anonymous,
            "workspace_id": DEFAULT_WORKSPACE_ID if allow_anonymous else None,
            "workspace_name": "Default workspace" if allow_anonymous else None,
            "role": "legacy" if allow_anonymous else None,
            "permissions": [],
            "billing_mode": getattr(request.app.state, "billing_mode", "simulated"),
        }
    user = session["user"]
    return {
        "authenticated": True,
        "anonymous": False,
        "user": user,
        "workspace_id": session["workspace_id"],
        "workspace_name": session.get("workspace_name"),
        "role": session.get("role"),
        "expires_at": session.get("expires_at"),
        "workspaces": auth.memberships_for_user(get_db(request), user["id"]),
        "billing_mode": getattr(request.app.state, "billing_mode", "simulated"),
    }


@router.patch("/me")
def update_me(payload: ProfileUpdate, request: Request):
    session = get_auth_session(request)
    if not session:
        raise HTTPException(status_code=401, detail="Authentication required.")
    try:
        user = auth.update_profile(
            get_db(request),
            session["user"]["id"],
            name=payload.name,
            email=payload.email,
        )
    except auth.AuthError as exc:
        raise _auth_error(exc) from exc
    return {"user": user}


@router.post("/password")
def update_password(payload: PasswordChange, request: Request):
    session = _session_or_401(request)
    try:
        result = auth.change_password(
            get_db(request),
            session["user"]["id"],
            payload.current_password,
            payload.new_password,
            workspace_id=session["workspace_id"],
            keep_session_id=session.get("session_id"),
            ip_address=_client_ip(request),
        )
    except auth.AuthError as exc:
        raise _auth_error(exc) from exc
    return {
        "changed": True,
        "revoked_sessions": result.get("revoked_sessions", 0),
        "message": "Password updated. Other sessions were revoked.",
    }
