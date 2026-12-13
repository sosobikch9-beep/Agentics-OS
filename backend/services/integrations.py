"""Integration Intelligence (Phase G).

Integration records describe *authorised* connections the workspace has been
given. This module never invents a connection or a successful health result:

* Credentials are stored as environment-variable **names** (``credential_env``),
  never values, and are never returned to a client.
* A health probe only runs for an integration kind with a real adapter and an
  explicit probe target. Kinds without an adapter are reported as ``unknown``
  rather than being marked healthy.
* Every probe result is persisted as a health event so history is auditable.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any

import httpx

from ..database import fetch_all, fetch_one, utc_now

INTEGRATION_KINDS = (
    "manual",
    "webhook",
    "openai_compatible",
    "ollama",
    "email",
    "storage",
    "crm",
)
INTEGRATION_STATUSES = ("configured", "connected", "degraded", "error", "disabled")


class IntegrationNotFound(LookupError):
    pass


class IntegrationConflict(RuntimeError):
    pass


def _json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _public(row: dict[str, Any]) -> dict[str, Any]:
    config = _json(row.get("config_json"), {})
    if not isinstance(config, dict):
        config = {}
    credential_env = str(row.get("credential_env") or "")
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "provider": row.get("provider", ""),
        "status": row.get("status", "configured"),
        "config": config,
        "credential_env": credential_env,
        # Only whether a referenced secret is present, never its value.
        "credential_configured": bool(credential_env and os.getenv(credential_env, "").strip()),
        "health_status": row.get("health_status", "unknown"),
        "last_checked_at": row.get("last_checked_at"),
        "last_error": row.get("last_error"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def list_integrations(db, workspace_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM business_integrations WHERE workspace_id = ? ORDER BY created_at DESC",
            (workspace_id,),
        )
    return [_public(row) for row in rows]


def get_integration(db, workspace_id: str, integration_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM business_integrations WHERE id = ? AND workspace_id = ?",
            (integration_id, workspace_id),
        )
    if not row:
        raise IntegrationNotFound("Integration not found.")
    return _public(row)


def create_integration(
    db,
    workspace_id: str,
    *,
    name: str,
    kind: str = "manual",
    provider: str = "",
    config: dict[str, Any] | None = None,
    credential_env: str = "",
) -> dict[str, Any]:
    cleaned = name.strip()
    if len(cleaned) < 2:
        raise IntegrationConflict("Integration name must be at least 2 characters.")
    if kind not in INTEGRATION_KINDS:
        raise IntegrationConflict(f"Unknown integration kind '{kind}'.")
    if credential_env and not credential_env.isidentifier():
        raise IntegrationConflict("credential_env must be an environment variable name (letters, digits, underscore).")
    now = utc_now()
    integration_id = uuid.uuid4().hex
    with db.session() as conn:
        existing = fetch_one(
            conn,
            "SELECT id FROM business_integrations WHERE workspace_id = ? AND name = ?",
            (workspace_id, cleaned),
        )
        if existing:
            raise IntegrationConflict("An integration with that name already exists in this workspace.")
        conn.execute(
            """
            INSERT INTO business_integrations
                (id, workspace_id, name, kind, provider, status, config_json,
                 credential_env, health_status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'configured', ?, ?, 'unknown', ?, ?)
            """,
            (
                integration_id,
                workspace_id,
                cleaned[:120],
                kind,
                provider.strip()[:120],
                json.dumps(config or {}),
                credential_env.strip(),
                now,
                now,
            ),
        )
        row = fetch_one(conn, "SELECT * FROM business_integrations WHERE id = ?", (integration_id,))
    assert row is not None
    return _public(row)


def update_integration(db, workspace_id: str, integration_id: str, **fields: Any) -> dict[str, Any]:
    allowed = {"name", "provider", "status", "config", "credential_env"}
    updates = {key: value for key, value in fields.items() if key in allowed and value is not None}
    if not updates:
        raise IntegrationConflict("No integration fields to update.")
    if "status" in updates and updates["status"] not in INTEGRATION_STATUSES:
        raise IntegrationConflict("Unknown integration status.")
    if "credential_env" in updates:
        value = str(updates["credential_env"]).strip()
        if value and not value.isidentifier():
            raise IntegrationConflict("credential_env must be an environment variable name.")
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM business_integrations WHERE id = ? AND workspace_id = ?",
            (integration_id, workspace_id),
        )
        if not row:
            raise IntegrationNotFound("Integration not found.")
        assignments: list[str] = []
        params: list[Any] = []
        if "name" in updates:
            cleaned = str(updates["name"]).strip()
            if len(cleaned) < 2:
                raise IntegrationConflict("Integration name must be at least 2 characters.")
            assignments.append("name = ?")
            params.append(cleaned[:120])
        if "provider" in updates:
            assignments.append("provider = ?")
            params.append(str(updates["provider"]).strip()[:120])
        if "status" in updates:
            assignments.append("status = ?")
            params.append(str(updates["status"]))
        if "config" in updates:
            assignments.append("config_json = ?")
            params.append(json.dumps(updates["config"] or {}))
        if "credential_env" in updates:
            assignments.append("credential_env = ?")
            params.append(str(updates["credential_env"]).strip())
        assignments.append("updated_at = ?")
        params.append(now)
        params.extend([integration_id, workspace_id])
        conn.execute(
            f"UPDATE business_integrations SET {', '.join(assignments)} WHERE id = ? AND workspace_id = ?",
            tuple(params),
        )
        updated = fetch_one(conn, "SELECT * FROM business_integrations WHERE id = ?", (integration_id,))
    assert updated is not None
    return _public(updated)


def delete_integration(db, workspace_id: str, integration_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT id FROM business_integrations WHERE id = ? AND workspace_id = ?",
            (integration_id, workspace_id),
        )
        if not row:
            raise IntegrationNotFound("Integration not found.")
        conn.execute(
            "DELETE FROM business_integrations WHERE id = ? AND workspace_id = ?",
            (integration_id, workspace_id),
        )
    return {"deleted": True, "id": integration_id}


def _probe_target(row: dict[str, Any]) -> tuple[str | None, str]:
    """Return (url, mode) for kinds that genuinely support a probe."""

    config = _json(row.get("config_json"), {})
    if not isinstance(config, dict):
        config = {}
    kind = row.get("kind")
    if kind in ("ollama", "openai_compatible"):
        base = str(config.get("base_url") or "").rstrip("/")
        if not base:
            return None, "missing_url"
        if kind == "ollama":
            return f"{base}/api/tags", "ollama"
        return f"{base}/models", "openai"
    if kind == "webhook":
        health_url = str(config.get("health_url") or config.get("url") or "").strip()
        if not health_url:
            return None, "missing_url"
        return health_url, "webhook"
    return None, "no_adapter"


def check_integration(
    db, workspace_id: str, integration_id: str, *, actor_user_id: str | None = None
) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM business_integrations WHERE id = ? AND workspace_id = ?",
            (integration_id, workspace_id),
        )
    if not row:
        raise IntegrationNotFound("Integration not found.")

    url, mode = _probe_target(row)
    now = utc_now()
    latency_ms: int | None = None
    status = "unknown"
    error_class: str | None = None
    message = ""

    if mode in ("missing_url", "no_adapter"):
        message = (
            "No probe target is configured for this integration."
            if mode == "missing_url"
            else "This integration kind has no health probe adapter; status stays unknown."
        )
    else:
        headers: dict[str, str] = {}
        credential_env = str(row.get("credential_env") or "")
        if credential_env:
            secret = os.getenv(credential_env, "").strip()
            from .security import record_credential_access

            record_credential_access(
                db,
                workspace_id,
                reference=credential_env,
                context="integration.health_probe",
                actor_user_id=actor_user_id,
                outcome="used" if secret else "missing",
            )
            if secret:
                headers["Authorization"] = f"Bearer {secret}"
        started = time.monotonic()
        try:
            with httpx.Client(timeout=8.0) as client:
                response = client.get(str(url), headers=headers)
                response.raise_for_status()
            latency_ms = int((time.monotonic() - started) * 1000)
            status = "healthy"
            message = f"Probe succeeded against {mode} endpoint."
        except httpx.TimeoutException:
            error_class = "timeout"
            message = "Probe timed out."
        except httpx.ConnectError:
            error_class = "unavailable"
            message = "Probe could not connect to the configured endpoint."
        except httpx.HTTPStatusError as exc:
            error_class = "auth" if exc.response.status_code in (401, 403) else "server_error"
            message = f"Probe returned HTTP {exc.response.status_code}."
        except httpx.HTTPError as exc:
            error_class = "unavailable"
            message = f"Probe failed: {type(exc).__name__}."
        if status != "healthy":
            status = "unhealthy"

    with db.session() as conn:
        next_status = row.get("status")
        if status == "healthy":
            next_status = "connected"
        elif status == "unhealthy" and row.get("status") != "disabled":
            next_status = "degraded"
        conn.execute(
            """
            UPDATE business_integrations
            SET health_status = ?, last_checked_at = ?, last_error = ?,
                status = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (
                status,
                now,
                None if status == "healthy" else message[:500],
                next_status,
                now,
                integration_id,
                workspace_id,
            ),
        )
        conn.execute(
            """
            INSERT INTO integration_health_events
                (id, workspace_id, integration_id, status, error_class, message,
                 latency_ms, checked_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                uuid.uuid4().hex,
                workspace_id,
                integration_id,
                status,
                error_class,
                message[:500],
                latency_ms,
                now,
            ),
        )
        updated = fetch_one(conn, "SELECT * FROM business_integrations WHERE id = ?", (integration_id,))
    assert updated is not None
    return _public(updated)


def health_events(db, workspace_id: str, integration_id: str, limit: int = 50) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM integration_health_events WHERE workspace_id = ? AND integration_id = ? "
            "ORDER BY checked_at DESC LIMIT ?",
            (workspace_id, integration_id, max(1, min(200, int(limit)))),
        )
    return [
        {
            "id": row["id"],
            "status": row["status"],
            "error_class": row.get("error_class"),
            "message": row.get("message", ""),
            "latency_ms": row.get("latency_ms"),
            "checked_at": row.get("checked_at"),
        }
        for row in rows
    ]


def summary(db, workspace_id: str) -> dict[str, Any]:
    integrations = list_integrations(db, workspace_id)
    by_kind: dict[str, int] = {}
    for item in integrations:
        by_kind[item["kind"]] = by_kind.get(item["kind"], 0) + 1
    with db.session() as conn:
        open_issues = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM data_quality_events WHERE workspace_id = ? AND status = 'open'",
            (workspace_id,),
        )
    return {
        "total": len(integrations),
        "connected": sum(1 for item in integrations if item["status"] == "connected"),
        "degraded": sum(1 for item in integrations if item["status"] == "degraded"),
        "error": sum(1 for item in integrations if item["status"] == "error"),
        "disabled": sum(1 for item in integrations if item["status"] == "disabled"),
        "unknown_health": sum(1 for item in integrations if item["health_status"] == "unknown"),
        "by_kind": by_kind,
        "open_data_quality_issues": int((open_issues or {}).get("c") or 0),
        "integrations": integrations,
    }
