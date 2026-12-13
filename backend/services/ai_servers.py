"""ADI multi-server registry and health monitoring (Phase B/E).

Servers are workspace-scoped. Health checks update a persisted status and write
a history row; they never mark a server available unless the adapter's health
probe genuinely succeeds. Repeated failures raise a real alert, and a successful
probe resolves it.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from typing import Any

from ..database import fetch_all, fetch_one, utc_now
from .providers import (
    adapter_for,
    credential_configured,
    get_provider_spec,
)

SERVER_STATUSES = ("unknown", "online", "degraded", "offline")
FAILURE_ALERT_THRESHOLD = 3


class ServerNotFound(LookupError):
    pass


class ServerConflict(RuntimeError):
    pass


def _json_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item).strip()]
    try:
        data = json.loads(value or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    return [str(item) for item in data if str(item).strip()] if isinstance(data, list) else []


def _server_public(row: dict[str, Any]) -> dict[str, Any]:
    max_concurrency = max(1, int(row.get("max_concurrency") or 1))
    active = max(0, int(row.get("active_requests") or 0))
    return {
        "id": row["id"],
        "name": row["name"],
        "provider_id": row["provider_id"],
        "provider_name": row.get("provider_name"),
        "provider_kind": row.get("provider_kind"),
        "provider_enabled": bool(row.get("provider_enabled", 1)),
        "endpoint": row.get("endpoint", ""),
        "models": _json_list(row.get("models_json")),
        "capabilities": _json_list(row.get("capabilities_json")),
        "priority": int(row.get("priority") or 100),
        "weight": int(row.get("weight") or 1),
        "max_concurrency": max_concurrency,
        "max_queue_depth": int(row.get("max_queue_depth") or 100),
        "status": row.get("status", "unknown"),
        "available": row.get("status") == "online" and bool(row.get("provider_enabled", 1)),
        "active_requests": active,
        "queue_depth": int(row.get("queue_depth") or 0),
        "load": round(active / max_concurrency, 4),
        "latency_ms": row.get("latency_ms"),
        "consecutive_failures": int(row.get("consecutive_failures") or 0),
        "last_health_check": row.get("last_health_check"),
        "last_error": row.get("last_error"),
        "last_error_class": row.get("last_error_class"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


_SERVER_SELECT = """
    SELECT s.*, p.name AS provider_name, p.kind AS provider_kind, p.enabled AS provider_enabled
    FROM ai_servers s LEFT JOIN ai_providers p ON p.id = s.provider_id
"""


def list_servers(db, workspace_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            f"{_SERVER_SELECT} WHERE s.workspace_id = ? ORDER BY s.priority, s.created_at",
            (workspace_id,),
        )
    return [_server_public(row) for row in rows]


def get_server(db, workspace_id: str, server_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            f"{_SERVER_SELECT} WHERE s.id = ? AND s.workspace_id = ?",
            (server_id, workspace_id),
        )
    if not row:
        raise ServerNotFound("AI server not found.")
    return _server_public(row)


def register_server(
    db,
    workspace_id: str,
    *,
    provider_id: str,
    name: str,
    endpoint: str = "",
    models: list[str] | None = None,
    capabilities: list[str] | None = None,
    priority: int = 100,
    weight: int = 1,
    max_concurrency: int = 4,
    max_queue_depth: int = 100,
) -> dict[str, Any]:
    cleaned = name.strip()
    if not cleaned:
        raise ServerConflict("Server name is required.")
    spec = get_provider_spec(db, workspace_id, provider_id)
    selected_models = [model for model in (models or list(spec.models)) if str(model).strip()]
    caps = [cap for cap in (capabilities or ["chat"]) if str(cap).strip()]
    now = utc_now()
    server_id = uuid.uuid4().hex
    with db.session() as conn:
        existing = fetch_one(
            conn,
            "SELECT id FROM ai_servers WHERE workspace_id = ? AND name = ?",
            (workspace_id, cleaned),
        )
        if existing:
            raise ServerConflict("A server with that name already exists in this workspace.")
        conn.execute(
            """
            INSERT INTO ai_servers
                (id, workspace_id, provider_id, name, endpoint, models_json,
                 capabilities_json, priority, weight, max_concurrency,
                 max_queue_depth, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unknown', ?, ?)
            """,
            (
                server_id,
                workspace_id,
                provider_id,
                cleaned[:120],
                endpoint.strip().rstrip("/"),
                json.dumps(selected_models),
                json.dumps(caps),
                int(priority),
                max(1, int(weight)),
                max(1, int(max_concurrency)),
                max(0, int(max_queue_depth)),
                now,
                now,
            ),
        )
        row = fetch_one(
            conn,
            f"{_SERVER_SELECT} WHERE s.id = ? AND s.workspace_id = ?",
            (server_id, workspace_id),
        )
    assert row is not None
    return _server_public(row)


def update_server(db, workspace_id: str, server_id: str, **fields: Any) -> dict[str, Any]:
    allowed = {
        "name",
        "endpoint",
        "models",
        "capabilities",
        "priority",
        "weight",
        "max_concurrency",
        "max_queue_depth",
        "provider_id",
        "status",
    }
    updates = {key: value for key, value in fields.items() if key in allowed and value is not None}
    if not updates:
        raise ServerConflict("No server fields to update.")
    if "provider_id" in updates:
        get_provider_spec(db, workspace_id, str(updates["provider_id"]))
    if "status" in updates and updates["status"] not in SERVER_STATUSES:
        raise ServerConflict("Unknown server status.")
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT id FROM ai_servers WHERE id = ? AND workspace_id = ?",
            (server_id, workspace_id),
        )
        if not row:
            raise ServerNotFound("AI server not found.")
        assignments: list[str] = []
        params: list[Any] = []
        if "name" in updates:
            cleaned = str(updates["name"]).strip()
            if not cleaned:
                raise ServerConflict("Server name is required.")
            assignments.append("name = ?")
            params.append(cleaned[:120])
        if "endpoint" in updates:
            assignments.append("endpoint = ?")
            params.append(str(updates["endpoint"]).strip())
        if "provider_id" in updates:
            assignments.append("provider_id = ?")
            params.append(str(updates["provider_id"]))
        if "status" in updates:
            assignments.append("status = ?")
            params.append(str(updates["status"]))
        if "models" in updates:
            assignments.append("models_json = ?")
            params.append(json.dumps(list(updates["models"] or [])))
        if "capabilities" in updates:
            assignments.append("capabilities_json = ?")
            params.append(json.dumps(list(updates["capabilities"] or [])))
        for key in ("priority", "weight", "max_concurrency", "max_queue_depth"):
            if key in updates:
                assignments.append(f"{key} = ?")
                params.append(int(updates[key]))
        assignments.append("updated_at = ?")
        params.append(now)
        params.extend([server_id, workspace_id])
        conn.execute(
            f"UPDATE ai_servers SET {', '.join(assignments)} WHERE id = ? AND workspace_id = ?",
            tuple(params),
        )
        updated = fetch_one(
            conn,
            f"{_SERVER_SELECT} WHERE s.id = ? AND s.workspace_id = ?",
            (server_id, workspace_id),
        )
    assert updated is not None
    return _server_public(updated)


def remove_server(db, workspace_id: str, server_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT id, active_requests FROM ai_servers WHERE id = ? AND workspace_id = ?",
            (server_id, workspace_id),
        )
        if not row:
            raise ServerNotFound("AI server not found.")
        if int(row.get("active_requests") or 0) > 0:
            raise ServerConflict("Server has active requests; drain it before removal.")
        conn.execute(
            "DELETE FROM ai_servers WHERE id = ? AND workspace_id = ?",
            (server_id, workspace_id),
        )
    return {"deleted": True, "id": server_id}


def _resolve_alert_on_recovery(conn, workspace_id: str, server_id: str) -> None:
    conn.execute(
        """
        UPDATE alerts SET status = 'resolved', resolved_at = ?, updated_at = ?
        WHERE workspace_id = ? AND source_type = 'ai_server' AND source_id = ? AND status = 'open'
        """,
        (utc_now(), utc_now(), workspace_id, server_id),
    )


def _raise_alert(conn, workspace_id: str, server_id: str, name: str, message: str) -> None:
    existing = fetch_one(
        conn,
        "SELECT id FROM alerts WHERE workspace_id = ? AND source_type = 'ai_server' "
        "AND source_id = ? AND status = 'open'",
        (workspace_id, server_id),
    )
    if existing:
        conn.execute(
            "UPDATE alerts SET message = ?, updated_at = ? WHERE id = ?",
            (message[:500], utc_now(), existing["id"]),
        )
        return
    from .execution_engine import create_alert

    create_alert(
        conn,
        workspace_id,
        title=f"AI server unavailable: {name}",
        message=message,
        severity="critical",
        source_type="ai_server",
        source_id=server_id,
    )


def check_server_health(db, workspace_id: str, server_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            f"{_SERVER_SELECT} WHERE s.id = ? AND s.workspace_id = ?",
            (server_id, workspace_id),
        )
    if not row:
        raise ServerNotFound("AI server not found.")
    spec = get_provider_spec(db, workspace_id, row["provider_id"])
    if row.get("endpoint"):
        spec = replace(spec, base_url=str(row["endpoint"]).rstrip("/"))
    adapter = adapter_for(spec.kind)
    if adapter is None:
        result_available = False
        error_class = "invalid_request"
        message = f"Unsupported provider kind '{spec.kind}'."
        models: list[str] = []
        status = "offline"
    else:
        health = adapter.health(spec)
        result_available = health.available
        error_class = health.error_class
        message = health.message
        models = health.models
        status = health.status if health.available else "offline"
        if not credential_configured(spec) and spec.kind == "openai_compatible":
            result_available = False
            status = "offline"
            error_class = "auth"

    now = utc_now()
    with db.session() as conn:
        current = fetch_one(
            conn,
            "SELECT * FROM ai_servers WHERE id = ? AND workspace_id = ?",
            (server_id, workspace_id),
        )
        if not current:
            raise ServerNotFound("AI server not found.")
        failures = 0 if result_available else int(current.get("consecutive_failures") or 0) + 1
        conn.execute(
            """
            UPDATE ai_servers
            SET status = ?, latency_ms = NULL, consecutive_failures = ?,
                last_health_check = ?, last_error = ?, last_error_class = ?,
                models_json = CASE WHEN ? THEN models_json ELSE models_json END,
                updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (
                status,
                failures,
                now,
                None if result_available else message[:500],
                None if result_available else error_class,
                0,
                now,
                server_id,
                workspace_id,
            ),
        )
        conn.execute(
            """
            INSERT INTO ai_server_checks
                (id, workspace_id, server_id, status, latency_ms, error_class, message, models_json, checked_at)
            VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?)
            """,
            (
                uuid.uuid4().hex,
                workspace_id,
                server_id,
                status,
                error_class,
                message[:500],
                json.dumps(models),
                now,
            ),
        )
        if result_available:
            _resolve_alert_on_recovery(conn, workspace_id, server_id)
        elif failures >= FAILURE_ALERT_THRESHOLD:
            _raise_alert(conn, workspace_id, server_id, row["name"], message or "Health check failed.")
        updated = fetch_one(
            conn,
            f"{_SERVER_SELECT} WHERE s.id = ? AND s.workspace_id = ?",
            (server_id, workspace_id),
        )
    assert updated is not None
    return _server_public(updated)


def reserve_server(db, workspace_id: str, server_id: str) -> bool:
    """Atomically reserve a concurrency slot. Returns False when saturated."""

    with db.session() as conn:
        cur = conn.execute(
            """
            UPDATE ai_servers SET active_requests = active_requests + 1, updated_at = ?
            WHERE id = ? AND workspace_id = ? AND active_requests < max_concurrency
            """,
            (utc_now(), server_id, workspace_id),
        )
        return cur.rowcount > 0


def release_server(db, workspace_id: str, server_id: str) -> None:
    with db.session() as conn:
        conn.execute(
            """
            UPDATE ai_servers SET active_requests = MAX(0, active_requests - 1), updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (utc_now(), server_id, workspace_id),
        )


def record_health_result(
    db,
    workspace_id: str,
    *,
    server_id: str,
    success: bool,
    latency_ms: int | None = None,
    error_class: str | None = None,
    message: str = "",
) -> None:
    now = utc_now()
    with db.session() as conn:
        current = fetch_one(
            conn,
            "SELECT * FROM ai_servers WHERE id = ? AND workspace_id = ?",
            (server_id, workspace_id),
        )
        if not current:
            return
        if success:
            conn.execute(
                """
                UPDATE ai_servers SET status = 'online', consecutive_failures = 0,
                    latency_ms = ?, last_error = NULL, last_error_class = NULL,
                    last_health_check = ?, updated_at = ?
                WHERE id = ? AND workspace_id = ?
                """,
                (latency_ms, now, now, server_id, workspace_id),
            )
            _resolve_alert_on_recovery(conn, workspace_id, server_id)
        else:
            failures = int(current.get("consecutive_failures") or 0) + 1
            status = "offline" if failures >= FAILURE_ALERT_THRESHOLD else "degraded"
            conn.execute(
                """
                UPDATE ai_servers SET status = ?, consecutive_failures = ?,
                    latency_ms = COALESCE(?, latency_ms), last_error = ?,
                    last_error_class = ?, last_health_check = ?, updated_at = ?
                WHERE id = ? AND workspace_id = ?
                """,
                (
                    status,
                    failures,
                    latency_ms,
                    message[:500],
                    error_class,
                    now,
                    now,
                    server_id,
                    workspace_id,
                ),
            )
            if failures >= FAILURE_ALERT_THRESHOLD:
                _raise_alert(
                    conn,
                    workspace_id,
                    server_id,
                    current["name"],
                    message or "AI request failed repeatedly.",
                )


def capacity_snapshot(db, workspace_id: str) -> dict[str, Any]:
    servers = list_servers(db, workspace_id)
    online = [server for server in servers if server["available"]]
    total_slots = sum(server["max_concurrency"] for server in online)
    active = sum(server["active_requests"] for server in online)
    queued = sum(server["queue_depth"] for server in online)
    latencies = [server["latency_ms"] for server in online if server["latency_ms"] is not None]
    return {
        "servers_total": len(servers),
        "servers_online": len(online),
        "servers_degraded": sum(1 for server in servers if server["status"] == "degraded"),
        "servers_offline": sum(1 for server in servers if server["status"] == "offline"),
        "total_slots": total_slots,
        "active_slots": active,
        "queued_requests": queued,
        "utilisation": round(active / total_slots, 4) if total_slots else 0.0,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else None,
        "servers": servers,
    }
