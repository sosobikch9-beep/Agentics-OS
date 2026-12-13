"""Workspace-scoped Command Center aggregation (Phase 8).

Every value returned here is derived from records that already exist in the
workspace. Missing records produce zero or an empty list; trend series are
zero-filled only to represent days on which no matching record exists. Nothing
in this module invents a client, a metric, an activity entry or a delivery
state.

The existing Phase 7 delivery rules remain authoritative: this module only
reads delivery state, never marks anything delivered, and never bypasses QA or
customer approval.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ..database import fetch_all, fetch_one, utc_now
from .clients import list_clients
from .delivery_support import delivery_monitoring_summary

WINDOW_CHOICES = (7, 30, 90)
DEFAULT_WINDOW = 30

ACTIVE_PROJECT_STATUSES = ("delegated", "active", "awaiting_approval", "review")
PENDING_INQUIRY_STATUSES = ("new", "drafted", "escalated")
TERMINAL_ORDER_STATUSES = ("delivered", "cancelled")

METRIC_SOURCES = {
    "total_clients": "Derived from converted leads, service orders and customer inquiries",
    "active_projects": "projects with status delegated, active, awaiting_approval or review",
    "new_leads": "leads created inside the selected window",
    "qualified_leads": "leads whose current stage is qualified",
    "pending_inquiries": "inquiries with status new, drafted or escalated",
    "pending_approvals": "approvals waiting for a human decision",
    "active_workflows": "workflow runs with status pending or running",
    "failed_tasks": "tasks with status failed",
    "overdue_projects": "service orders past their deadline and not delivered or cancelled",
    "open_alerts": "alerts with status open",
}


def _json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return default


def _count(conn, sql: str, params: tuple[Any, ...]) -> int:
    row = fetch_one(conn, sql, params)
    return int((row or {}).get("c") or 0)


def _window(days: int) -> tuple[date, date]:
    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=max(1, int(days)) - 1)
    return start, end


def _zero_fill(rows: list[dict[str, Any]], start: date, end: date) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for row in rows:
        day = str(row.get("day") or "")[:10]
        if day:
            counts[day] = counts.get(day, 0) + int(row.get("c") or 0)
    series: list[dict[str, Any]] = []
    cursor = start
    while cursor <= end:
        key = cursor.isoformat()
        series.append({"date": key, "value": counts.get(key, 0)})
        cursor += timedelta(days=1)
    return series


def _by_day(conn, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    return fetch_all(conn, sql, params)


def build_metrics(db, workspace_id: str, window_days: int = DEFAULT_WINDOW) -> dict[str, Any]:
    start, _end = _window(window_days)
    since = start.isoformat() + "T00:00:00"

    # Derived client identities live in their own aggregation; call it before
    # opening this session so the two reads stay independent.
    client_total = list_clients(db, workspace_id, limit=1)["total"]

    with db.session() as conn:
        active_projects = _count(
            conn,
            "SELECT COUNT(*) AS c FROM projects WHERE workspace_id = ? AND status IN (%s)"
            % ",".join("?" for _ in ACTIVE_PROJECT_STATUSES),
            (workspace_id, *ACTIVE_PROJECT_STATUSES),
        )
        new_leads = _count(
            conn,
            "SELECT COUNT(*) AS c FROM leads WHERE workspace_id = ? AND created_at >= ?",
            (workspace_id, since),
        )
        qualified_leads = _count(
            conn,
            "SELECT COUNT(*) AS c FROM leads WHERE workspace_id = ? AND stage = 'qualified'",
            (workspace_id,),
        )
        pending_inquiries = _count(
            conn,
            "SELECT COUNT(*) AS c FROM customer_inquiries WHERE workspace_id = ? AND status IN (%s)"
            % ",".join("?" for _ in PENDING_INQUIRY_STATUSES),
            (workspace_id, *PENDING_INQUIRY_STATUSES),
        )
        pending_approvals = _count(
            conn,
            "SELECT COUNT(*) AS c FROM approvals WHERE workspace_id = ? AND status = 'pending'",
            (workspace_id,),
        )
        active_workflows = _count(
            conn,
            "SELECT COUNT(*) AS c FROM workflow_runs WHERE workspace_id = ? AND status IN ('pending','running')",
            (workspace_id,),
        )
        failed_tasks = _count(
            conn,
            "SELECT COUNT(*) AS c FROM tasks WHERE workspace_id = ? AND status = 'failed'",
            (workspace_id,),
        )
        open_alerts = _count(
            conn,
            "SELECT COUNT(*) AS c FROM alerts WHERE workspace_id = ? AND status = 'open'",
            (workspace_id,),
        )
        onboarding_profiles = _count(
            conn,
            "SELECT COUNT(*) AS c FROM leadflow_customer_profiles WHERE workspace_id = ?",
            (workspace_id,),
        )
        approved_knowledge = _count(
            conn,
            "SELECT COUNT(*) AS c FROM leadflow_knowledge_items WHERE workspace_id = ? AND approved = 1",
            (workspace_id,),
        )

    delivery = delivery_monitoring_summary(db, workspace_id)
    overdue_projects = len(delivery.get("overdue_orders") or [])

    return {
        "window_days": window_days,
        "since": since,
        "values": {
            "total_clients": client_total,
            "active_projects": active_projects,
            "new_leads": new_leads,
            "qualified_leads": qualified_leads,
            "pending_inquiries": pending_inquiries,
            "pending_approvals": pending_approvals,
            "active_workflows": active_workflows,
            "failed_tasks": failed_tasks,
            "overdue_projects": overdue_projects,
            "open_alerts": open_alerts,
        },
        "sources": dict(METRIC_SOURCES),
        "context": {
            "onboarding_profiles": onboarding_profiles,
            "approved_knowledge": approved_knowledge,
        },
    }


def build_trends(db, workspace_id: str, window_days: int = DEFAULT_WINDOW) -> dict[str, Any]:
    start, end = _window(window_days)
    since = start.isoformat() + "T00:00:00"

    with db.session() as conn:
        lead_rows = _by_day(
            conn,
            "SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS c FROM leads "
            "WHERE workspace_id = ? AND created_at >= ? GROUP BY day",
            (workspace_id, since),
        )
        qualified_rows = _by_day(
            conn,
            "SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS c FROM qualifications "
            "WHERE workspace_id = ? AND created_at >= ? GROUP BY day",
            (workspace_id, since),
        )
        project_rows = _by_day(
            conn,
            "SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS c FROM projects "
            "WHERE workspace_id = ? AND created_at >= ? GROUP BY day",
            (workspace_id, since),
        )
        workflow_rows = _by_day(
            conn,
            "SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS c FROM workflow_runs "
            "WHERE workspace_id = ? AND created_at >= ? GROUP BY day",
            (workspace_id, since),
        )
        delivery_rows = _by_day(
            conn,
            "SELECT substr(delivered_at, 1, 10) AS day, COUNT(*) AS c FROM service_orders "
            "WHERE workspace_id = ? AND delivered_at IS NOT NULL AND delivered_at >= ? GROUP BY day",
            (workspace_id, since),
        )
        completion_rows = _by_day(
            conn,
            "SELECT substr(completed_at, 1, 10) AS day, COUNT(*) AS c FROM tasks "
            "WHERE workspace_id = ? AND status = 'completed' AND completed_at IS NOT NULL AND completed_at >= ? GROUP BY day",
            (workspace_id, since),
        )
        inquiry_rows = _by_day(
            conn,
            "SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS c FROM customer_inquiries "
            "WHERE workspace_id = ? AND created_at >= ? GROUP BY day",
            (workspace_id, since),
        )

    series = {
        "leads_created": _zero_fill(lead_rows, start, end),
        "qualified_reviews": _zero_fill(qualified_rows, start, end),
        "projects_created": _zero_fill(project_rows, start, end),
        "workflow_runs": _zero_fill(workflow_rows, start, end),
        "deliveries": _zero_fill(delivery_rows, start, end),
        "tasks_completed": _zero_fill(completion_rows, start, end),
        "inquiries_created": _zero_fill(inquiry_rows, start, end),
    }
    totals = {
        name: sum(point["value"] for point in points) for name, points in series.items()
    }
    return {
        "window_days": window_days,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "series": series,
        "totals": totals,
    }


def build_delivery_overview(db, workspace_id: str) -> dict[str, Any]:
    summary = delivery_monitoring_summary(db, workspace_id)
    by_status = dict(summary.get("orders_by_status") or {})
    with db.session() as conn:
        qa_rows = fetch_all(
            conn,
            "SELECT status, COUNT(*) AS c FROM delivery_qa_results WHERE workspace_id = ? GROUP BY status",
            (workspace_id,),
        )
    qa = {row["status"]: int(row["c"]) for row in qa_rows}
    return {
        "total_orders": summary.get("total_orders", 0),
        "orders_by_status": by_status,
        "delivered": by_status.get("delivered", 0),
        "in_progress": by_status.get("in_progress", 0),
        "awaiting_approval": by_status.get("awaiting_approval", 0),
        "blocked": by_status.get("blocked", 0),
        "in_qa": by_status.get("qa", 0),
        "revision_required": by_status.get("revision_required", 0),
        "requested": by_status.get("requested", 0),
        "planned": by_status.get("planned", 0),
        "overdue_count": len(summary.get("overdue_orders") or []),
        "blocked_orders": summary.get("blocked_orders") or [],
        "overdue_orders": summary.get("overdue_orders") or [],
        "failed_tasks": len(summary.get("failed_tasks") or []),
        "open_alerts": summary.get("open_alert_count", 0),
        "qa_results": {
            "pass": qa.get("pass", 0),
            "fail": qa.get("fail", 0),
            "waived": qa.get("waived", 0),
        },
        "generated_at": summary.get("generated_at"),
    }


def build_notifications(db, workspace_id: str, limit: int = 24) -> dict[str, Any]:
    """Derive notifications from records that need attention.

    Only short, human-safe summaries are included. Provider credentials,
    request payloads and raw metadata never leave the backend.
    """

    with db.session() as conn:
        approvals = fetch_all(
            conn,
            "SELECT id, summary, created_at FROM approvals "
            "WHERE workspace_id = ? AND status = 'pending' ORDER BY created_at DESC LIMIT 10",
            (workspace_id,),
        )
        alerts = fetch_all(
            conn,
            "SELECT id, title, message, severity, created_at FROM alerts "
            "WHERE workspace_id = ? AND status = 'open' ORDER BY created_at DESC LIMIT 10",
            (workspace_id,),
        )
        inquiries = fetch_all(
            conn,
            "SELECT id, subject, customer_name, status, created_at FROM customer_inquiries "
            "WHERE workspace_id = ? AND status IN ('new','escalated') ORDER BY created_at DESC LIMIT 10",
            (workspace_id,),
        )
        failed = fetch_all(
            conn,
            "SELECT id, title, created_at FROM tasks "
            "WHERE workspace_id = ? AND status = 'failed' ORDER BY updated_at DESC LIMIT 10",
            (workspace_id,),
        )
        blocked = fetch_all(
            conn,
            "SELECT id, title, blocked_reason, updated_at FROM service_orders "
            "WHERE workspace_id = ? AND status = 'blocked' ORDER BY updated_at DESC LIMIT 10",
            (workspace_id,),
        )
        overdue = fetch_all(
            conn,
            "SELECT id, title, deadline_at FROM service_orders "
            "WHERE workspace_id = ? AND deadline_at IS NOT NULL AND status NOT IN ('delivered','cancelled') "
            "ORDER BY deadline_at ASC LIMIT 10",
            (workspace_id,),
        )

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    items: list[dict[str, Any]] = []

    for row in approvals:
        items.append(
            {
                "id": f"approval:{row['id']}",
                "kind": "approval",
                "severity": "warning",
                "title": "Approval required",
                "message": row.get("summary") or "An action is waiting for review.",
                "href": "#/approvals",
                "created_at": row.get("created_at") or now,
            }
        )
    for row in alerts:
        items.append(
            {
                "id": f"alert:{row['id']}",
                "kind": "alert",
                "severity": str(row.get("severity") or "warning"),
                "title": row.get("title") or "Open alert",
                "message": row.get("message") or "",
                "href": "#/monitoring",
                "created_at": row.get("created_at") or now,
            }
        )
    for row in inquiries:
        name = row.get("customer_name") or "Customer"
        items.append(
            {
                "id": f"inquiry:{row['id']}",
                "kind": "inquiry",
                "severity": "info",
                "title": "Customer inquiry",
                "message": f"{name}: {row.get('subject') or 'New message'}",
                "href": "#/inquiries",
                "created_at": row.get("created_at") or now,
            }
        )
    for row in failed:
        items.append(
            {
                "id": f"task:{row['id']}",
                "kind": "task",
                "severity": "critical",
                "title": "Task failed",
                "message": row.get("title") or "A task failed.",
                "href": "#/tasks",
                "created_at": row.get("created_at") or now,
            }
        )
    for row in blocked:
        items.append(
            {
                "id": f"order:{row['id']}",
                "kind": "delivery",
                "severity": "critical",
                "title": "Service order blocked",
                "message": row.get("blocked_reason") or row.get("title") or "A service order is blocked.",
                "href": "#/delivery",
                "created_at": row.get("updated_at") or now,
            }
        )
    for row in overdue:
        items.append(
            {
                "id": f"overdue:{row['id']}",
                "kind": "delivery",
                "severity": "warning",
                "title": "Overdue service order",
                "message": f"{row.get('title') or 'Service order'} passed its deadline.",
                "href": "#/delivery",
                "created_at": row.get("deadline_at") or now,
            }
        )

    items.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    return {"notifications": items[:limit], "total": len(items)}


def _related(row: dict[str, Any]) -> dict[str, Any] | None:
    metadata = _json(row.get("metadata"), {})
    if not isinstance(metadata, dict):
        metadata = {}
    if row.get("task_id"):
        return {"type": "task", "id": row["task_id"], "href": "#/tasks"}
    if row.get("objective_id"):
        return {"type": "objective", "id": row["objective_id"], "href": "#/executive"}
    if metadata.get("project_id"):
        return {"type": "project", "id": metadata["project_id"], "href": "#/executive"}
    if metadata.get("service_order_id"):
        return {"type": "service_order", "id": metadata["service_order_id"], "href": "#/delivery"}
    if metadata.get("lead_id"):
        return {"type": "lead", "id": metadata["lead_id"], "href": "#/leads"}
    if metadata.get("inquiry_id") or metadata.get("customer_inquiry_id"):
        return {
            "type": "inquiry",
            "id": metadata.get("inquiry_id") or metadata.get("customer_inquiry_id"),
            "href": "#/inquiries",
        }
    if metadata.get("workflow_run_id"):
        return {"type": "workflow", "id": metadata["workflow_run_id"], "href": "#/execution"}
    return None


def build_recent_activity(db, workspace_id: str, limit: int = 12) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            """
            SELECT ac.id, ac.type, ac.message, ac.created_at, ac.task_id, ac.objective_id,
                   ac.metadata, a.name AS agent_name, a.color AS agent_color
            FROM activities ac LEFT JOIN agents a ON a.id = ac.agent_id
            WHERE ac.workspace_id = ?
            ORDER BY ac.id DESC LIMIT ?
            """,
            (workspace_id, limit),
        )
    items: list[dict[str, Any]] = []
    for row in rows:
        items.append(
            {
                "id": row["id"],
                "type": row["type"],
                "message": row["message"],
                "created_at": row["created_at"],
                "agent_name": row.get("agent_name"),
                "agent_color": row.get("agent_color"),
                "related": _related(row),
            }
        )
    return items


def build_command_center(db, workspace_id: str, window_days: int = DEFAULT_WINDOW) -> dict[str, Any]:
    return {
        "window_days": window_days,
        "metrics": build_metrics(db, workspace_id, window_days),
        "trends": build_trends(db, workspace_id, window_days),
        "delivery": build_delivery_overview(db, workspace_id),
        "notifications": build_notifications(db, workspace_id),
        "activity": build_recent_activity(db, workspace_id),
    }


def build_platform_overview(db, workspace_id: str) -> dict[str, Any]:
    """Aggregate the platform-era subsystems into one honest snapshot.

    Every value comes from a persisted record. When nothing is configured the
    section reports zeros/empty lists rather than a fabricated healthy status.
    """

    from . import business_engine, business_intelligence, capacity, data_trust, integrations, jobs, outcomes, reliability, workers

    job_stats = jobs.stats(db, workspace_id)
    worker_info = workers.worker_summary(db, workspace_id)
    reliability_info = reliability.reliability_summary(db, workspace_id)
    integration_info = integrations.summary(db, workspace_id)
    data_info = data_trust.summary(db, workspace_id)
    outcome_info = outcomes.summary(db, workspace_id)
    business_info = business_engine.summary(db, workspace_id)
    intelligence_info = business_intelligence.summary(db, workspace_id)
    policies = capacity.list_policies(db, workspace_id)

    with db.session() as conn:
        provider_row = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM ai_providers WHERE workspace_id = ? AND enabled = 1",
            (workspace_id,),
        )
        server_row = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM ai_servers WHERE workspace_id = ?",
            (workspace_id,),
        )
        ai_row = fetch_one(
            conn,
            "SELECT COUNT(*) AS runs, COALESCE(SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END), 0) AS failures "
            "FROM ai_usage WHERE workspace_id = ?",
            (workspace_id,),
        )

    return {
        "generated_at": utc_now(),
        "jobs": {
            "pending": job_stats["pending"],
            "active": job_stats["active"],
            "dead": job_stats["dead"],
            "succeeded": job_stats["succeeded"],
            "failed": job_stats["failed"],
            "queue_depth": job_stats["queue_depth"],
            "avg_duration_ms": job_stats["avg_duration_ms"],
        },
        "workers": {
            "total": worker_info.get("workers_total", 0),
            "online": worker_info.get("workers_online", 0),
            "offline": max(
                0,
                int(worker_info.get("workers_total", 0)) - int(worker_info.get("workers_online", 0)),
            ),
            "draining": worker_info.get("workers_draining", 0),
            "capacity_slots": worker_info.get("capacity_slots", 0),
            "active_jobs": worker_info.get("active_jobs", 0),
        },
        "ai": {
            "providers_enabled": int((provider_row or {}).get("c") or 0),
            "servers_registered": int((server_row or {}).get("c") or 0),
            "runs": int((ai_row or {}).get("runs") or 0),
            "failures": int((ai_row or {}).get("failures") or 0),
        },
        "capacity": {
            "policies": len(policies),
            "adapter": capacity.get_adapter().name,
        },
        "reliability": {
            "dead_jobs": reliability_info["dead_jobs"],
            "open_alerts": reliability_info["open_alerts"],
            "critical_alerts": reliability_info["critical_alerts"],
            "ai_failure_rate": reliability_info["ai_failure_rate"],
            "unhealthy_integrations": reliability_info["unhealthy_integrations"],
        },
        "integrations": {
            "total": integration_info["total"],
            "connected": integration_info["connected"],
            "degraded": integration_info["degraded"],
            "unknown_health": integration_info["unknown_health"],
            "open_data_quality_issues": data_info["open_issues"],
        },
        "business": {
            "assessments": business_info["assessments"],
            "problems": business_info["problems"],
            "recommendations": business_info["recommendations"],
        },
        "outcomes": {
            "total": outcome_info["total"],
            "verified": outcome_info["verified"],
            "verification_rate": outcome_info["verification_rate"],
            "pending_checks": outcome_info["pending_checks"],
        },
        "intelligence": intelligence_info,
    }
