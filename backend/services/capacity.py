"""Capacity monitoring and autoscaling interfaces (Phase E).

This module never provisions infrastructure. It evaluates a policy against real
queue/worker observations and records a recommendation. Only a connected
infrastructure adapter may act on it; the default adapter is a no-op and reports
``executed: false`` so the Command Center never implies that autoscaling ran.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Protocol

from ..database import fetch_all, fetch_one, utc_now
from .jobs import stats as job_stats
from .workers import worker_summary


class InfrastructureAdapter(Protocol):
    name: str

    def scale(self, *, workspace_id: str, action: str, desired_workers: int, reason: str) -> dict[str, Any]: ...


class NoopInfrastructureAdapter:
    """Honest default: recommends but never claims to have provisioned anything."""

    name = "none"

    def scale(self, *, workspace_id: str, action: str, desired_workers: int, reason: str) -> dict[str, Any]:
        return {
            "executed": False,
            "adapter": self.name,
            "message": (
                "No infrastructure adapter is connected. The scaling recommendation was "
                "recorded but no workers were provisioned."
            ),
        }


_ADAPTERS: dict[str, InfrastructureAdapter] = {"none": NoopInfrastructureAdapter()}


def get_adapter(name: str | None = None) -> InfrastructureAdapter:
    configured = (name or "none").strip().lower()
    adapter = _ADAPTERS.get(configured)
    if adapter is None:
        raise ValueError(
            f"Infrastructure adapter '{configured}' is not implemented. Only 'none' is available."
        )
    return adapter


def _policy_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "queue": row["queue"],
        "min_workers": int(row.get("min_workers") or 1),
        "max_workers": int(row.get("max_workers") or 4),
        "target_queue_depth": int(row.get("target_queue_depth") or 10),
        "scale_up_threshold": float(row.get("scale_up_threshold") or 0.8),
        "scale_down_threshold": float(row.get("scale_down_threshold") or 0.2),
        "enabled": bool(row.get("enabled", 1)),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def list_policies(db, workspace_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM capacity_policies WHERE workspace_id = ? ORDER BY created_at",
            (workspace_id,),
        )
    return [_policy_public(row) for row in rows]


def ensure_default_policy(db, workspace_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM capacity_policies WHERE workspace_id = ? AND queue = 'default' LIMIT 1",
            (workspace_id,),
        )
        if row:
            return _policy_public(row)
        now = utc_now()
        policy_id = uuid.uuid4().hex
        conn.execute(
            """
            INSERT INTO capacity_policies
                (id, workspace_id, name, queue, min_workers, max_workers,
                 target_queue_depth, scale_up_threshold, scale_down_threshold,
                 enabled, created_at, updated_at)
            VALUES (?, ?, 'Default queue', 'default', 1, 4, 10, 0.8, 0.2, 1, ?, ?)
            """,
            (policy_id, workspace_id, now, now),
        )
        created = fetch_one(conn, "SELECT * FROM capacity_policies WHERE id = ?", (policy_id,))
    assert created is not None
    return _policy_public(created)


def upsert_policy(
    db,
    workspace_id: str,
    *,
    policy_id: str | None = None,
    name: str = "Default queue",
    queue: str = "default",
    min_workers: int = 1,
    max_workers: int = 4,
    target_queue_depth: int = 10,
    scale_up_threshold: float = 0.8,
    scale_down_threshold: float = 0.2,
    enabled: bool = True,
) -> dict[str, Any]:
    if min_workers < 0 or max_workers < min_workers:
        raise ValueError("Worker bounds are invalid.")
    now = utc_now()
    with db.session() as conn:
        if policy_id:
            row = fetch_one(
                conn,
                "SELECT * FROM capacity_policies WHERE id = ? AND workspace_id = ?",
                (policy_id, workspace_id),
            )
            if not row:
                raise ValueError("Capacity policy not found.")
            conn.execute(
                """
                UPDATE capacity_policies
                SET name = ?, queue = ?, min_workers = ?, max_workers = ?,
                    target_queue_depth = ?, scale_up_threshold = ?,
                    scale_down_threshold = ?, enabled = ?, updated_at = ?
                WHERE id = ? AND workspace_id = ?
                """,
                (
                    name.strip()[:120],
                    queue.strip()[:60],
                    int(min_workers),
                    int(max_workers),
                    max(1, int(target_queue_depth)),
                    float(scale_up_threshold),
                    float(scale_down_threshold),
                    1 if enabled else 0,
                    now,
                    policy_id,
                    workspace_id,
                ),
            )
            updated = fetch_one(conn, "SELECT * FROM capacity_policies WHERE id = ?", (policy_id,))
            assert updated is not None
            return _policy_public(updated)
        new_id = uuid.uuid4().hex
        conn.execute(
            """
            INSERT INTO capacity_policies
                (id, workspace_id, name, queue, min_workers, max_workers,
                 target_queue_depth, scale_up_threshold, scale_down_threshold,
                 enabled, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_id,
                workspace_id,
                name.strip()[:120],
                queue.strip()[:60],
                int(min_workers),
                int(max_workers),
                max(1, int(target_queue_depth)),
                float(scale_up_threshold),
                float(scale_down_threshold),
                1 if enabled else 0,
                now,
                now,
            ),
        )
        row = fetch_one(conn, "SELECT * FROM capacity_policies WHERE id = ?", (new_id,))
    assert row is not None
    return _policy_public(row)


def evaluate(db, workspace_id: str) -> dict[str, Any]:
    policy = ensure_default_policy(db, workspace_id)
    jobs = job_stats(db, workspace_id)
    workers = worker_summary(db, workspace_id)
    queue_depth = next(
        (item["pending"] for item in jobs["by_queue"] if item["queue"] == policy["queue"]),
        0,
    )
    active_workers = sum(
        1 for worker in workers["workers"] if worker["online"] and worker["kind"] in ("worker", "ai", "automation")
    )
    desired = active_workers
    action = "hold"
    reason = "Queue depth is within policy bounds."
    if not policy["enabled"]:
        reason = "Policy is disabled."
    elif queue_depth > policy["target_queue_depth"] * policy["scale_up_threshold"] or (
        jobs["oldest_pending_at"]
        and queue_depth > 0
        and active_workers == 0
    ):
        if active_workers < policy["max_workers"]:
            action = "scale_up"
            desired = min(policy["max_workers"], max(policy["min_workers"], active_workers + 1))
            reason = f"Queue depth {queue_depth} exceeds the configured scale-up threshold."
        else:
            reason = "Queue is deep but the policy maximum is already reached."
    elif (
        queue_depth <= policy["target_queue_depth"] * policy["scale_down_threshold"]
        and active_workers > policy["min_workers"]
    ):
        action = "scale_down"
        desired = max(policy["min_workers"], active_workers - 1)
        reason = f"Queue depth {queue_depth} is below the configured scale-down threshold."

    adapter = get_adapter("none")
    execution = adapter.scale(
        workspace_id=workspace_id,
        action=action,
        desired_workers=desired,
        reason=reason,
    )
    observed = {
        "queue_depth": queue_depth,
        "active_workers": active_workers,
        "desired_workers": desired,
        "oldest_pending_at": jobs["oldest_pending_at"],
        "workers_total": workers["workers_total"],
    }
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO scaling_events
                (id, workspace_id, policy_id, action, reason, observed_json,
                 adapter, executed, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                uuid.uuid4().hex,
                workspace_id,
                policy["id"],
                action,
                reason,
                json.dumps(observed),
                execution["adapter"],
                1 if execution.get("executed") else 0,
                utc_now(),
            ),
        )
    return {
        "policy": policy,
        "observed": observed,
        "recommendation": {
            "action": action,
            "desired_workers": desired,
            "reason": reason,
            "executed": bool(execution.get("executed")),
            "adapter": execution["adapter"],
            "message": execution["message"],
        },
    }


def scaling_events(db, workspace_id: str, limit: int = 50) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM scaling_events WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
            (workspace_id, limit),
        )
    result = []
    for row in rows:
        try:
            observed = json.loads(row.get("observed_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            observed = {}
        result.append(
            {
                "id": row["id"],
                "action": row["action"],
                "reason": row["reason"],
                "observed": observed,
                "adapter": row["adapter"],
                "executed": bool(row.get("executed")),
                "created_at": row["created_at"],
            }
        )
    return result
