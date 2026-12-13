"""Autonomous reliability reporting (Phase E).

Aggregates genuine failure signals from jobs, AI usage, alerts, integrations and
outcomes. It never simulates recovery: an item is only counted as recovered when
its persisted status says so.
"""

from __future__ import annotations

from typing import Any

from ..database import fetch_all, fetch_one, utc_now


def _count(conn, sql: str, params: tuple[Any, ...]) -> int:
    row = fetch_one(conn, sql, params)
    return int((row or {}).get("c") or 0)


def raise_dead_job_alert(db, workspace_id: str, job: dict[str, Any]) -> None:
    from .execution_engine import create_alert

    with db.session() as conn:
        existing = fetch_one(
            conn,
            "SELECT id FROM alerts WHERE workspace_id = ? AND source_type = 'job' "
            "AND source_id = ? AND status = 'open'",
            (workspace_id, job["id"]),
        )
        if existing:
            return
        create_alert(
            conn,
            workspace_id,
            title=f"Job moved to dead-letter: {job.get('job_type', 'job')}",
            message=(job.get("last_error") or "A background job exhausted its retries.")[:500],
            severity="critical",
            source_type="job",
            source_id=job["id"],
        )


def reliability_summary(db, workspace_id: str) -> dict[str, Any]:
    with db.session() as conn:
        dead_jobs = _count(conn, "SELECT COUNT(*) AS c FROM jobs WHERE workspace_id = ? AND status = 'dead'", (workspace_id,))
        failed_jobs = _count(conn, "SELECT COUNT(*) AS c FROM jobs WHERE workspace_id = ? AND status = 'failed'", (workspace_id,))
        open_alerts = _count(conn, "SELECT COUNT(*) AS c FROM alerts WHERE workspace_id = ? AND status = 'open'", (workspace_id,))
        critical_alerts = _count(
            conn,
            "SELECT COUNT(*) AS c FROM alerts WHERE workspace_id = ? AND status = 'open' AND severity = 'critical'",
            (workspace_id,),
        )
        ai_failures = _count(
            conn,
            "SELECT COUNT(*) AS c FROM ai_usage WHERE workspace_id = ? AND success = 0",
            (workspace_id,),
        )
        ai_runs = _count(conn, "SELECT COUNT(*) AS c FROM ai_usage WHERE workspace_id = ?", (workspace_id,))
        unhealthy_integrations = _count(
            conn,
            "SELECT COUNT(*) AS c FROM business_integrations WHERE workspace_id = ? "
            "AND health_status = 'unhealthy' AND status != 'disabled'",
            (workspace_id,),
        )
        failed_outcomes = _count(
            conn,
            "SELECT COUNT(*) AS c FROM outcomes WHERE workspace_id = ? AND status = 'failed'",
            (workspace_id,),
        )
        recent_failures = fetch_all(
            conn,
            """
            SELECT 'job' AS source, id, job_type AS label, last_error AS message, error_class, updated_at
            FROM jobs WHERE workspace_id = ? AND status IN ('dead','failed')
            ORDER BY updated_at DESC LIMIT 10
            """,
            (workspace_id,),
        )
        recent_alerts = fetch_all(
            conn,
            "SELECT id, title AS label, message, severity AS error_class, created_at AS updated_at "
            "FROM alerts WHERE workspace_id = ? AND status = 'open' ORDER BY created_at DESC LIMIT 10",
            (workspace_id,),
        )
    failures = [
        {
            "source": row["source"],
            "id": row["id"],
            "label": row["label"],
            "message": (row.get("message") or "")[:300],
            "error_class": row.get("error_class"),
            "at": row.get("updated_at"),
        }
        for row in recent_failures
    ] + [
        {
            "source": "alert",
            "id": row["id"],
            "label": row["label"],
            "message": (row.get("message") or "")[:300],
            "error_class": row.get("error_class"),
            "at": row.get("updated_at"),
        }
        for row in recent_alerts
    ]
    failures.sort(key=lambda item: item.get("at") or "", reverse=True)
    return {
        "dead_jobs": dead_jobs,
        "failed_jobs": failed_jobs,
        "open_alerts": open_alerts,
        "critical_alerts": critical_alerts,
        "ai_runs": ai_runs,
        "ai_failures": ai_failures,
        "ai_failure_rate": round(ai_failures / ai_runs, 4) if ai_runs else 0.0,
        "unhealthy_integrations": unhealthy_integrations,
        "failed_outcomes": failed_outcomes,
        "recent_failures": failures[:10],
        "generated_at": utc_now(),
    }
