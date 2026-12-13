"""Authentication: password hashing, users and bearer sessions.

Passwords use PBKDF2-HMAC-SHA256 with a per-user random salt. Session tokens are
random 256-bit values; only their SHA-256 digest is stored in SQLite. No plain
password or raw token is ever persisted.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from ..database import Database, fetch_all, fetch_one, utc_now
from .subscriptions import create_subscription

PBKDF2_ITERATIONS = 260_000
SESSION_DAYS = 30
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD_LENGTH = 8
DEFAULT_ROLE = "owner"


class AuthError(ValueError):
    pass


class EmailTaken(AuthError):
    pass


class InvalidCredentials(AuthError):
    pass


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_email(email: str) -> str:
    value = normalize_email(email)
    if not EMAIL_RE.match(value) or len(value) > 254:
        raise AuthError("Enter a valid email address.")
    return value


def validate_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AuthError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > 512:
        raise AuthError("Password is too long.")
    if password.lower() == password and not re.search(r"[0-9]", password):
        raise AuthError("Password must contain a number or an uppercase letter.")
    return password


def hash_password(password: str, *, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return "pbkdf2_sha256${}${}${}".format(
        iterations,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, raw_iterations, raw_salt, raw_digest = stored.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(raw_iterations)
        salt = base64.b64decode(raw_salt)
        expected = base64.b64decode(raw_digest)
    except (ValueError, TypeError):
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(candidate, expected)


def public_user(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "id": row["id"],
        "email": row["email"],
        "name": row.get("name", ""),
        "is_active": bool(row.get("is_active", 1)),
        "last_login_at": row.get("last_login_at"),
        "created_at": row.get("created_at"),
    }


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-") or "workspace"
    return f"{base[:48]}-{secrets.token_hex(3)}"


def _create_user(conn, email: str, password: str, name: str) -> dict[str, Any]:
    email = validate_email(email)
    validate_password(password)
    if fetch_one(conn, "SELECT id FROM users WHERE email = ?", (email,)):
        raise EmailTaken("An account with this email already exists.")
    user_id = uuid.uuid4().hex
    now = utc_now()
    conn.execute(
        """
        INSERT INTO users (id, email, name, password_hash, is_active, created_at, updated_at)
        VALUES (?, ?, ?, ?, 1, ?, ?)
        """,
        (user_id, email, name.strip()[:120] or email.split("@")[0], hash_password(password), now, now),
    )
    return fetch_one(conn, "SELECT * FROM users WHERE id = ?", (user_id,))  # type: ignore[return-value]


def _create_workspace(conn, user_id: str, name: str, plan_id: str = "free") -> dict[str, Any]:
    workspace_id = uuid.uuid4().hex
    workspace_name = name.strip()[:120] or "My workspace"
    now = utc_now()
    slug = _slug(workspace_name)
    while fetch_one(conn, "SELECT id FROM workspaces WHERE slug = ?", (slug,)):
        slug = _slug(workspace_name)
    conn.execute(
        """
        INSERT INTO workspaces
            (id, name, slug, owner_user_id, onboarding_completed, onboarding_json,
             created_at, updated_at)
        VALUES (?, ?, ?, ?, 0, '{}', ?, ?)
        """,
        (workspace_id, workspace_name, slug, user_id, now, now),
    )
    conn.execute(
        """
        INSERT INTO workspace_members
            (id, workspace_id, user_id, role, status, created_at, updated_at)
        VALUES (?, ?, ?, 'owner', 'active', ?, ?)
        """,
        (uuid.uuid4().hex, workspace_id, user_id, now, now),
    )
    conn.execute(
        """
        INSERT INTO workspace_settings (workspace_id, key, value, updated_at)
        VALUES (?, 'company_name', ?, ?)
        ON CONFLICT(workspace_id, key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (workspace_id, _json_string(workspace_name), now),
    )
    create_subscription(conn, workspace_id, plan_id)
    # Phase 10: seed privacy inventory, threat map and security settings for the
    # new workspace without touching any existing tenant rows.
    from .security import seed_workspace_security

    seed_workspace_security(conn, workspace_id)
    return fetch_one(conn, "SELECT * FROM workspaces WHERE id = ?", (workspace_id,))  # type: ignore[return-value]


def _json_string(value: Any) -> str:
    import json

    return json.dumps(value)


def create_session(
    db: Database,
    user_id: str,
    workspace_id: str,
    *,
    days: int = SESSION_DAYS,
) -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=days)
    with db.session() as conn:
        membership = fetch_one(
            conn,
            "SELECT id FROM workspace_members WHERE workspace_id = ? AND user_id = ? AND status = 'active'",
            (workspace_id, user_id),
        )
        if not membership:
            raise AuthError("You are not a member of this workspace.")
        conn.execute(
            """
            INSERT INTO sessions
                (id, token_hash, user_id, workspace_id, created_at, expires_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                uuid.uuid4().hex,
                _token_hash(token),
                user_id,
                workspace_id,
                now.isoformat(timespec="seconds"),
                expires.isoformat(timespec="seconds"),
                now.isoformat(timespec="seconds"),
            ),
        )
    return token


def resolve_session(db: Database, token: str) -> dict[str, Any] | None:
    if not token:
        return None
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db.session() as conn:
        row = fetch_one(
            conn,
            """
            SELECT s.id AS session_id, s.workspace_id, s.expires_at, s.revoked_at,
                   u.*, m.role, m.status AS membership_status, w.name AS workspace_name
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            JOIN workspace_members m
              ON m.user_id = s.user_id AND m.workspace_id = s.workspace_id
            JOIN workspaces w ON w.id = s.workspace_id
            WHERE s.token_hash = ?
            """,
            (_token_hash(token),),
        )
        if not row:
            return None
        if row.get("revoked_at") or row.get("expires_at", "") <= now:
            return None
        if not row.get("is_active", 1) or row.get("membership_status") != "active":
            return None
        conn.execute(
            "UPDATE sessions SET last_seen_at = ? WHERE id = ?",
            (now, row["session_id"]),
        )
    user = public_user(row)
    return {
        "user": user,
        "workspace_id": row["workspace_id"],
        "workspace_name": row.get("workspace_name"),
        "role": row.get("role", "member"),
        "session_id": row["session_id"],
        "expires_at": row.get("expires_at"),
    }


def revoke_session(db: Database, token: str) -> bool:
    if not token:
        return False
    with db.session() as conn:
        changed = conn.execute(
            "UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
            (utc_now(), _token_hash(token)),
        ).rowcount
    return bool(changed)


def list_user_sessions(
    db: Database,
    user_id: str,
    *,
    current_session_id: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """List a user's sessions without ever returning a token or token hash."""

    now = utc_now()
    with db.session() as conn:
        rows = fetch_all(
            conn,
            """
            SELECT s.id, s.workspace_id, s.created_at, s.expires_at,
                   s.last_seen_at, s.revoked_at, w.name AS workspace_name
            FROM sessions s JOIN workspaces w ON w.id = s.workspace_id
            WHERE s.user_id = ?
            ORDER BY s.created_at DESC
            LIMIT ?
            """,
            (user_id, max(1, min(500, int(limit)))),
        )
    result = []
    for row in rows:
        if row.get("revoked_at"):
            status = "revoked"
        elif row.get("expires_at", "") <= now:
            status = "expired"
        else:
            status = "active"
        result.append(
            {
                "id": row["id"],
                "workspace_id": row["workspace_id"],
                "workspace_name": row.get("workspace_name"),
                "created_at": row.get("created_at"),
                "expires_at": row.get("expires_at"),
                "last_seen_at": row.get("last_seen_at"),
                "revoked_at": row.get("revoked_at"),
                "status": status,
                "current": bool(current_session_id and row["id"] == current_session_id),
            }
        )
    return result


def revoke_other_sessions(
    db: Database,
    user_id: str,
    *,
    keep_session_id: str | None = None,
) -> int:
    """Revoke every active session except the caller's current session."""

    now = utc_now()
    with db.session() as conn:
        sql = "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL AND expires_at > ?"
        params: list[Any] = [now, user_id, now]
        if keep_session_id:
            sql += " AND id != ?"
            params.append(keep_session_id)
        changed = conn.execute(sql, tuple(params)).rowcount
    return int(changed or 0)


def revoke_session_by_id(db: Database, user_id: str, session_id: str) -> bool:
    with db.session() as conn:
        changed = conn.execute(
            "UPDATE sessions SET revoked_at = ? WHERE id = ? AND user_id = ? AND revoked_at IS NULL",
            (utc_now(), session_id, user_id),
        ).rowcount
    return bool(changed)


def memberships_for_user(db: Database, user_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            """
            SELECT w.id, w.name, w.slug, w.onboarding_completed, m.role,
                   (SELECT COUNT(*) FROM workspace_members wm
                    WHERE wm.workspace_id = w.id AND wm.status = 'active') AS member_count
            FROM workspaces w JOIN workspace_members m ON m.workspace_id = w.id
            WHERE m.user_id = ? AND m.status = 'active'
            ORDER BY w.created_at ASC
            """,
            (user_id,),
        )
    return rows


def register(
    db: Database,
    *,
    email: str,
    password: str,
    name: str,
    workspace_name: str,
    ip_address: str | None = None,
) -> dict[str, Any]:
    with db.session() as conn:
        user = _create_user(conn, email, password, name)
        workspace = _create_workspace(conn, user["id"], workspace_name)
    token = create_session(db, user["id"], workspace["id"])
    with db.session() as conn:
        conn.execute(
            "UPDATE users SET last_login_at = ?, updated_at = ? WHERE id = ?",
            (utc_now(), utc_now(), user["id"]),
        )
        user = fetch_one(conn, "SELECT * FROM users WHERE id = ?", (user["id"],))
    from .security import record_event

    record_event(
        db,
        workspace["id"],
        "auth.registration",
        "A new account and workspace were registered.",
        severity="notice",
        actor_user_id=user["id"],
        ip_address=ip_address,
    )
    return {
        "token": token,
        "user": public_user(user),
        "workspace_id": workspace["id"],
        "workspace": {
            "id": workspace["id"],
            "name": workspace["name"],
            "slug": workspace["slug"],
            "role": DEFAULT_ROLE,
            "onboarding_completed": False,
        },
        "workspaces": memberships_for_user(db, user["id"]),
    }


def login(
    db: Database,
    *,
    email: str,
    password: str,
    workspace_id: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    failed_workspace: str | None = None
    with db.session() as conn:
        user = fetch_one(
            conn,
            "SELECT * FROM users WHERE email = ?",
            (normalize_email(email),),
        )
        valid = bool(
            user
            and user.get("is_active", 1)
            and verify_password(password, user["password_hash"])
        )
        if not valid:
            if user:
                membership = fetch_one(
                    conn,
                    "SELECT workspace_id FROM workspace_members "
                    "WHERE user_id = ? AND status = 'active' ORDER BY created_at ASC LIMIT 1",
                    (user["id"],),
                )
                failed_workspace = (membership or {}).get("workspace_id")
            memberships = []
        else:
            memberships = fetch_all(
                conn,
                """
                SELECT w.id, w.name, w.slug, w.onboarding_completed, m.role
                FROM workspaces w JOIN workspace_members m ON m.workspace_id = w.id
                WHERE m.user_id = ? AND m.status = 'active'
                ORDER BY w.created_at ASC
                """,
                (user["id"],),
            )
    if not valid or not user:
        if failed_workspace:
            from .security import record_event

            record_event(
                db,
                failed_workspace,
                "auth.login_failed",
                "A login attempt failed.",
                severity="warning",
                actor_user_id=user["id"] if user else None,
                ip_address=ip_address,
                metadata={"user_agent": (user_agent or "")[:200]},
            )
        raise InvalidCredentials("Invalid email or password.")
    if not memberships:
        raise AuthError("This account has no active workspace.")
    selected = None
    if workspace_id:
        selected = next((item for item in memberships if item["id"] == workspace_id), None)
        if not selected:
            raise AuthError("You are not a member of that workspace.")
    selected = selected or memberships[0]
    token = create_session(db, user["id"], selected["id"])
    session_id = None
    with db.session() as conn:
        conn.execute(
            "UPDATE users SET last_login_at = ?, updated_at = ? WHERE id = ?",
            (utc_now(), utc_now(), user["id"]),
        )
        session_row = fetch_one(
            conn, "SELECT id FROM sessions WHERE token_hash = ?", (_token_hash(token),)
        )
        session_id = (session_row or {}).get("id")
        user = fetch_one(conn, "SELECT * FROM users WHERE id = ?", (user["id"],))
    from .security import record_event

    record_event(
        db,
        selected["id"],
        "auth.login",
        "A user signed in.",
        severity="info",
        actor_user_id=user["id"],
        session_id=session_id,
        ip_address=ip_address,
        metadata={"user_agent": (user_agent or "")[:200]},
    )
    return {
        "token": token,
        "user": public_user(user),
        "workspace_id": selected["id"],
        "workspace": selected,
        "workspaces": memberships,
    }


def update_profile(
    db: Database,
    user_id: str,
    *,
    name: str | None = None,
    email: str | None = None,
) -> dict[str, Any]:
    fields: list[str] = []
    values: list[Any] = []
    if name is not None:
        cleaned = name.strip()
        if len(cleaned) < 1:
            raise AuthError("Name cannot be empty.")
        fields.append("name = ?")
        values.append(cleaned[:120])
    if email is not None:
        cleaned = validate_email(email)
        with db.session() as conn:
            existing = fetch_one(
                conn, "SELECT id FROM users WHERE email = ? AND id != ?", (cleaned, user_id)
            )
        if existing:
            raise EmailTaken("An account with this email already exists.")
        fields.append("email = ?")
        values.append(cleaned)
    if not fields:
        raise AuthError("No account fields to update.")
    fields.append("updated_at = ?")
    values.append(utc_now())
    values.append(user_id)
    with db.session() as conn:
        changed = conn.execute(
            f"UPDATE users SET {', '.join(fields)} WHERE id = ?", tuple(values)
        ).rowcount
        if not changed:
            raise AuthError("Account not found.")
        row = fetch_one(conn, "SELECT * FROM users WHERE id = ?", (user_id,))
    return public_user(row)  # type: ignore[return-value]


def change_password(
    db: Database,
    user_id: str,
    current_password: str,
    new_password: str,
    *,
    workspace_id: str | None = None,
    keep_session_id: str | None = None,
    ip_address: str | None = None,
) -> dict[str, Any]:
    """Change a password, revoke other sessions and record the event.

    The caller's current session is kept alive so the browser does not have to
    sign in again; every other session for the user is revoked.
    """

    validate_password(new_password)
    with db.session() as conn:
        user = fetch_one(conn, "SELECT * FROM users WHERE id = ?", (user_id,))
        if not user or not verify_password(current_password, user["password_hash"]):
            raise InvalidCredentials("Current password is incorrect.")
        conn.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
            (hash_password(new_password), utc_now(), user_id),
        )
    revoked = revoke_other_sessions(db, user_id, keep_session_id=keep_session_id)
    if not workspace_id:
        with db.session() as conn:
            membership = fetch_one(
                conn,
                "SELECT workspace_id FROM workspace_members "
                "WHERE user_id = ? AND status = 'active' ORDER BY created_at ASC LIMIT 1",
                (user_id,),
            )
        workspace_id = (membership or {}).get("workspace_id")
    if workspace_id:
        from .security import record_event

        record_event(
            db,
            workspace_id,
            "auth.password_changed",
            "A user changed their password and other sessions were revoked.",
            severity="warning",
            actor_user_id=user_id,
            session_id=keep_session_id,
            ip_address=ip_address,
            metadata={"revoked_sessions": revoked},
        )
    return {"revoked_sessions": revoked}
