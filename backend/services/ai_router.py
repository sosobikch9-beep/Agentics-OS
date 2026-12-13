"""Intelligent AI provider routing, load balancing and failover (Phase C/E).

Routing only considers servers that are actually online, have capacity, match
the requested capabilities/model and whose provider is enabled. A fallback is
only used when it satisfies the same requirements, so routing never silently
switches to an incompatible model.

No network call is made unless :func:`run_chat` is used. Tests and the Command
Center use :func:`decide`, which is deterministic and side-effect free apart
from an optional slot reservation.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import replace
from typing import Any

from ..database import fetch_all, fetch_one, utc_now
from .ai_servers import (
    capacity_snapshot,
    list_servers,
    record_health_result,
    release_server,
    reserve_server,
)
from .providers import (
    ProviderCallError,
    ProviderSpec,
    adapter_for,
    classify_exception,
    estimate_cost_cents,
    get_provider_spec,
)
from .subscriptions import PlanNotFound, record_usage, subscription_public

STRATEGIES = ("capacity_aware", "least_loaded", "round_robin", "health_aware", "priority")
RETRYABLE_ERRORS = {"timeout", "unavailable", "rate_limit", "server_error", "unknown"}
_rr_state: dict[str, int] = {}


class RouteUnavailable(RuntimeError):
    def __init__(self, message: str, *, reason: str = "no_capacity") -> None:
        super().__init__(message)
        self.reason = reason


def _usage_counts(db, workspace_id: str, server_id: str) -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        minute = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM ai_usage WHERE workspace_id = ? AND server_id = ? "
            "AND created_at >= datetime('now', '-60 seconds')",
            (workspace_id, server_id),
        )
        total = fetch_one(
            conn,
            "SELECT COUNT(*) AS c, COALESCE(SUM(cost_cents), 0) AS cost FROM ai_usage WHERE workspace_id = ?",
            (workspace_id,),
        )
    return {
        "last_minute": int((minute or {}).get("c") or 0),
        "total_runs": int((total or {}).get("c") or 0),
        "total_cost_cents": float((total or {}).get("cost") or 0),
    }


def _plan_ai_runs(db, workspace_id: str) -> dict[str, Any]:
    try:
        with db.session() as conn:
            summary = subscription_public(conn, workspace_id)
    except PlanNotFound:
        return {"limit": -1, "used": 0, "remaining": None, "unlimited": True}
    metrics = None
    try:
        with db.session() as conn:
            from .subscriptions import usage_values

            used = usage_values(conn, workspace_id).get("ai_runs_month", 0)
    except Exception:  # noqa: BLE001 - usage is optional for legacy workspaces
        used = 0
    limit = int(summary["limits"].get("ai_runs_month", -1))
    metrics = {
        "limit": limit,
        "used": used,
        "remaining": None if limit < 0 else max(0, limit - used),
        "unlimited": limit < 0,
    }
    return metrics


def _server_eligible(
    server: dict[str, Any],
    *,
    capabilities: list[str],
    model: str,
    usage: dict[str, Any],
    rate_limit_per_minute: int,
) -> tuple[bool, str]:
    if not server.get("available"):
        return False, "offline"
    if server.get("active_requests", 0) >= server.get("max_concurrency", 1):
        return False, "concurrency"
    if server.get("queue_depth", 0) >= server.get("max_queue_depth", 0):
        return False, "queue"
    if capabilities:
        available_caps = set(server.get("capabilities") or [])
        if not set(capabilities).issubset(available_caps):
            return False, "capability"
    if model and server.get("models") and model not in server["models"]:
        return False, "model"
    if rate_limit_per_minute > 0 and usage["last_minute"] >= rate_limit_per_minute:
        return False, "rate_limit"
    return True, "eligible"


def _score(server: dict[str, Any], strategy: str) -> float:
    load = server.get("active_requests", 0) / max(1, server.get("max_concurrency", 1))
    queue = server.get("queue_depth", 0) / max(1, server.get("max_queue_depth", 1))
    latency = (server.get("latency_ms") or 0) / 1000.0
    if strategy == "least_loaded":
        return load + queue
    if strategy == "health_aware":
        return (0 if server.get("status") == "online" else 1) + load + queue
    if strategy == "priority":
        return float(server.get("priority", 100)) + load
    if strategy == "round_robin":
        return 0.0
    # capacity_aware (default)
    return load * 0.6 + queue * 0.3 + latency * 0.1


def decide(
    db,
    workspace_id: str,
    *,
    task_type: str = "general",
    capabilities: list[str] | None = None,
    model: str = "",
    strategy: str = "capacity_aware",
    cost_limit_cents: float | None = None,
    reserve: bool = False,
) -> dict[str, Any]:
    if strategy not in STRATEGIES:
        strategy = "capacity_aware"
    caps = [cap for cap in (capabilities or []) if cap]
    plan = _plan_ai_runs(db, workspace_id)
    if not plan["unlimited"] and plan["used"] >= plan["limit"]:
        raise RouteUnavailable(
            f"The {plan['limit']} AI run monthly limit for this plan is exhausted.",
            reason="plan_limit",
        )

    servers = list_servers(db, workspace_id)
    if not servers:
        raise RouteUnavailable("No AI servers are registered for this workspace.", reason="no_servers")

    scored: list[tuple[float, dict[str, Any]]] = []
    reasons: dict[str, str] = {}
    for server in servers:
        spec = _provider_spec(db, workspace_id, server["provider_id"])
        usage = _usage_counts(db, workspace_id, server["id"])
        if cost_limit_cents is not None and usage["total_cost_cents"] >= float(cost_limit_cents):
            reasons[server["id"]] = "cost_limit"
            continue
        eligible, reason = _server_eligible(
            server,
            capabilities=caps,
            model=model,
            usage=usage,
            rate_limit_per_minute=spec.rate_limit_per_minute,
        )
        if not eligible:
            reasons[server["id"]] = reason
            continue
        scored.append((_score(server, strategy), server))

    if not scored:
        detail = ", ".join(f"{key}={value}" for key, value in reasons.items()) or "none"
        raise RouteUnavailable(
            f"No eligible AI server matches this request ({detail}).",
            reason="no_eligible_server",
        )

    if strategy == "round_robin":
        key = f"{workspace_id}:{task_type}"
        index = _rr_state.get(key, 0) % len(scored)
        _rr_state[key] = index + 1
        ordered = [scored[index][1]] + [server for _, server in scored if server is not scored[index][1]]
    else:
        ordered = [server for _, server in sorted(scored, key=lambda item: (item[0], item[1]["id"]))]

    primary = ordered[0]
    reserved = False
    if reserve:
        reserved = reserve_server(db, workspace_id, primary["id"])
        if not reserved:
            ordered = ordered[1:]
            if not ordered:
                raise RouteUnavailable("All matching AI servers are saturated.", reason="no_capacity")
            primary = ordered[0]
            reserved = reserve_server(db, workspace_id, primary["id"])
            if not reserved:
                raise RouteUnavailable("All matching AI servers are saturated.", reason="no_capacity")

    spec = _provider_spec(db, workspace_id, primary["provider_id"])
    return {
        "task_type": task_type,
        "strategy": strategy,
        "required_capabilities": caps,
        "model": model or (spec.models[0] if spec.models else ""),
        "server": primary,
        "provider": {
            "id": spec.id,
            "name": spec.name,
            "kind": spec.kind,
            "enabled": spec.enabled,
            "credential_configured": bool(spec.credential_env or spec.kind in ("ollama", "mock")),
            "cost_per_1k_input_cents": spec.cost_per_1k_input_cents,
            "cost_per_1k_output_cents": spec.cost_per_1k_output_cents,
        },
        "fallbacks": [
            {"server_id": server["id"], "name": server["name"], "priority": server["priority"]}
            for server in ordered[1:]
        ],
        "reserved": reserved,
        "reason": "selected",
        "plan": plan,
        "capacity": capacity_snapshot(db, workspace_id),
        "decided_at": utc_now(),
    }


def _provider_spec(db, workspace_id: str, provider_id: str) -> ProviderSpec:
    return get_provider_spec(db, workspace_id, provider_id)


def record_ai_usage(
    db,
    workspace_id: str,
    *,
    server_id: str | None,
    provider_id: str | None,
    provider_kind: str,
    model: str,
    task_type: str,
    success: bool,
    latency_ms: int | None,
    error_class: str | None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cost_cents: float = 0,
    idempotency_key: str | None = None,
) -> dict[str, Any] | None:
    now = utc_now()
    usage_id = uuid.uuid4().hex
    with db.session() as conn:
        try:
            conn.execute(
                """
                INSERT INTO ai_usage
                    (id, workspace_id, server_id, provider_id, provider_kind, model,
                     task_type, success, latency_ms, error_class, prompt_tokens,
                     completion_tokens, cost_cents, idempotency_key, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    usage_id,
                    workspace_id,
                    server_id,
                    provider_id,
                    provider_kind,
                    model,
                    task_type,
                    1 if success else 0,
                    latency_ms,
                    error_class,
                    max(0, int(prompt_tokens)),
                    max(0, int(completion_tokens)),
                    max(0.0, float(cost_cents)),
                    idempotency_key,
                    now,
                ),
            )
        except Exception:
            # Duplicate idempotency key: return the existing record instead of
            # double-counting usage.
            existing = fetch_one(
                conn,
                "SELECT * FROM ai_usage WHERE workspace_id = ? AND idempotency_key = ?",
                (workspace_id, idempotency_key),
            )
            return existing
        if success:
            record_usage(
                conn,
                workspace_id,
                "ai_runs_month",
                1,
                metadata={"source": "adi_router", "task_type": task_type},
            )
        row = fetch_one(conn, "SELECT * FROM ai_usage WHERE id = ?", (usage_id,))
    return row


def run_chat(
    db,
    workspace_id: str,
    *,
    messages: list[dict[str, str]],
    task_type: str = "general",
    capabilities: list[str] | None = None,
    model: str = "",
    strategy: str = "capacity_aware",
    json_mode: bool = False,
    max_tokens: int = 1024,
    cost_limit_cents: float | None = None,
    idempotency_key: str | None = None,
    actor: str = "system",
) -> dict[str, Any]:
    """Route a chat request with failover, then record usage.

    Only retryable transport/provider errors trigger failover. Auth and
    invalid-request errors stop immediately so a compatible but broken
    configuration is visible instead of silently switching models.
    """

    decision = decide(
        db,
        workspace_id,
        task_type=task_type,
        capabilities=capabilities,
        model=model,
        strategy=strategy,
        cost_limit_cents=cost_limit_cents,
        reserve=True,
    )
    candidate_ids = [decision["server"]["id"]] + [
        fallback["server_id"] for fallback in decision["fallbacks"]
    ]
    attempts: list[dict[str, Any]] = []
    last_error: ProviderCallError | None = None
    for index, server_id in enumerate(candidate_ids):
        if index > 0:
            if not reserve_server(db, workspace_id, server_id):
                continue
        server = _server_by_id(db, workspace_id, server_id)
        if not server:
            release_server(db, workspace_id, server_id)
            continue
        spec = get_provider_spec(db, workspace_id, server["provider_id"])
        if server.get("endpoint"):
            spec = replace(spec, base_url=str(server["endpoint"]).rstrip("/"))
        if spec.credential_env:
            from .security import record_credential_access

            record_credential_access(
                db,
                workspace_id,
                reference=spec.credential_env,
                context="ai_router.chat",
                actor_user_id=actor,
                outcome="used" if os.getenv(spec.credential_env, "").strip() else "missing",
            )
        adapter = adapter_for(spec.kind)
        chosen_model = model or (server["models"][0] if server.get("models") else (spec.models[0] if spec.models else ""))
        started = time.monotonic()
        try:
            if adapter is None:
                raise ProviderCallError("invalid_request", f"Unsupported provider kind '{spec.kind}'.")
            result = adapter.chat(
                spec,
                chosen_model,
                messages,
                json_mode=json_mode,
                max_tokens=max_tokens,
            )
            latency_ms = int((time.monotonic() - started) * 1000)
            cost = estimate_cost_cents(spec, result.prompt_tokens, result.completion_tokens)
            record_ai_usage(
                db,
                workspace_id,
                server_id=server_id,
                provider_id=spec.id,
                provider_kind=spec.kind,
                model=chosen_model,
                task_type=task_type,
                success=True,
                latency_ms=latency_ms,
                error_class=None,
                prompt_tokens=result.prompt_tokens,
                completion_tokens=result.completion_tokens,
                cost_cents=cost,
                idempotency_key=idempotency_key,
            )
            record_health_result(
                db, workspace_id, server_id=server_id, success=True, latency_ms=latency_ms
            )
            release_server(db, workspace_id, server_id)
            attempts.append({"server_id": server_id, "status": "succeeded", "latency_ms": latency_ms})
            return {
                "ok": True,
                "content": result.content,
                "server_id": server_id,
                "provider_kind": spec.kind,
                "model": chosen_model,
                "latency_ms": latency_ms,
                "cost_cents": cost,
                "attempts": attempts,
                "simulated": spec.kind == "mock",
                "actor": actor,
            }
        except ProviderCallError as exc:
            latency_ms = int((time.monotonic() - started) * 1000)
            last_error = exc
            record_ai_usage(
                db,
                workspace_id,
                server_id=server_id,
                provider_id=spec.id,
                provider_kind=spec.kind,
                model=chosen_model,
                task_type=task_type,
                success=False,
                latency_ms=latency_ms,
                error_class=exc.error_class,
                idempotency_key=idempotency_key,
            )
            record_health_result(
                db,
                workspace_id,
                server_id=server_id,
                success=False,
                latency_ms=latency_ms,
                error_class=exc.error_class,
                message=str(exc),
            )
            release_server(db, workspace_id, server_id)
            attempts.append(
                {
                    "server_id": server_id,
                    "status": "failed",
                    "error_class": exc.error_class,
                    "message": str(exc)[:300],
                }
            )
            if exc.error_class not in RETRYABLE_ERRORS:
                break
        except Exception as exc:  # noqa: BLE001 - unexpected adapter failure
            latency_ms = int((time.monotonic() - started) * 1000)
            error_class = classify_exception(exc)
            last_error = ProviderCallError(error_class, str(exc))
            record_ai_usage(
                db,
                workspace_id,
                server_id=server_id,
                provider_id=spec.id,
                provider_kind=spec.kind,
                model=chosen_model,
                task_type=task_type,
                success=False,
                latency_ms=latency_ms,
                error_class=error_class,
                idempotency_key=idempotency_key,
            )
            record_health_result(
                db,
                workspace_id,
                server_id=server_id,
                success=False,
                latency_ms=latency_ms,
                error_class=error_class,
                message=str(exc),
            )
            release_server(db, workspace_id, server_id)
            attempts.append(
                {
                    "server_id": server_id,
                    "status": "failed",
                    "error_class": error_class,
                    "message": str(exc)[:300],
                }
            )
            if error_class not in RETRYABLE_ERRORS:
                break
    raise RouteUnavailable(
        str(last_error) if last_error else "All AI providers failed.",
        reason="all_providers_failed",
    ) from last_error


def _server_by_id(db, workspace_id: str, server_id: str) -> dict[str, Any] | None:
    for server in list_servers(db, workspace_id):
        if server["id"] == server_id:
            return server
    return None


def usage_summary(db, workspace_id: str) -> dict[str, Any]:
    with db.session() as conn:
        totals = fetch_one(
            conn,
            """
            SELECT COUNT(*) AS runs,
                   COALESCE(SUM(CASE WHEN success = 1 THEN 1 ELSE 0 END), 0) AS successes,
                   COALESCE(SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END), 0) AS failures,
                   COALESCE(AVG(latency_ms), 0) AS avg_latency,
                   COALESCE(SUM(cost_cents), 0) AS cost,
                   COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                   COALESCE(SUM(completion_tokens), 0) AS completion_tokens
            FROM ai_usage WHERE workspace_id = ?
            """,
            (workspace_id,),
        )
        by_server = fetch_all(
            conn,
            """
            SELECT server_id, provider_kind, COUNT(*) AS runs,
                   COALESCE(AVG(latency_ms), 0) AS avg_latency,
                   COALESCE(SUM(cost_cents), 0) AS cost,
                   COALESCE(SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END), 0) AS failures
            FROM ai_usage WHERE workspace_id = ? GROUP BY server_id, provider_kind
            """,
            (workspace_id,),
        )
        by_task = fetch_all(
            conn,
            """
            SELECT task_type, COUNT(*) AS runs, COALESCE(SUM(cost_cents), 0) AS cost
            FROM ai_usage WHERE workspace_id = ? GROUP BY task_type ORDER BY runs DESC
            """,
            (workspace_id,),
        )
    total = totals or {}
    runs = int(total.get("runs") or 0)
    failures = int(total.get("failures") or 0)
    return {
        "runs": runs,
        "successes": int(total.get("successes") or 0),
        "failures": failures,
        "failure_rate": round(failures / runs, 4) if runs else 0.0,
        "avg_latency_ms": round(float(total.get("avg_latency") or 0), 1) if runs else None,
        "cost_cents": round(float(total.get("cost") or 0), 6),
        "prompt_tokens": int(total.get("prompt_tokens") or 0),
        "completion_tokens": int(total.get("completion_tokens") or 0),
        "by_server": [
            {
                "server_id": row["server_id"],
                "provider_kind": row["provider_kind"],
                "runs": int(row["runs"]),
                "avg_latency_ms": round(float(row["avg_latency"] or 0), 1),
                "cost_cents": round(float(row["cost"] or 0), 6),
                "failures": int(row["failures"]),
            }
            for row in by_server
        ],
        "by_task": [
            {
                "task_type": row["task_type"],
                "runs": int(row["runs"]),
                "cost_cents": round(float(row["cost"] or 0), 6),
            }
            for row in by_task
        ],
    }


def routing_recommendations(db, workspace_id: str) -> dict[str, Any]:
    """Describe which servers would serve common task kinds, without calling them."""

    tasks = ("classification", "drafting", "planning", "general")
    result: dict[str, Any] = {"tasks": {}, "strategy": "capacity_aware"}
    for task in tasks:
        try:
            decision = decide(db, workspace_id, task_type=task, capabilities=["chat"])
            result["tasks"][task] = {
                "server_id": decision["server"]["id"],
                "server_name": decision["server"]["name"],
                "fallbacks": len(decision["fallbacks"]),
            }
        except RouteUnavailable as exc:
            result["tasks"][task] = {"error": str(exc), "reason": exc.reason}
    return result
