"""Business Intelligence (Phase H).

Every figure is derived from records that already exist in the workspace. When a
denominator is zero the rate is returned as ``None`` rather than a fabricated
percentage. Operational cost comes only from recorded AI usage; no revenue or
ROI number is invented.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from ..database import fetch_all, fetch_one, utc_now


def _count(conn, sql: str, params: tuple[Any, ...]) -> int:
    row = fetch_one(conn, sql, params)
    return int((row or {}).get("c") or 0)


def _rate(numerator: int, denominator: int) -> float | None:
    if not denominator:
        return None
    return round(numerator / denominator, 4)


def summary(db, workspace_id: str) -> dict[str, Any]:
    with db.session() as conn:
        job_rows = fetch_all(
            conn,
            "SELECT status, COUNT(*) AS c FROM jobs WHERE workspace_id = ? GROUP BY status",
            (workspace_id,),
        )
        job_duration = fetch_one(
            conn,
            "SELECT COALESCE(AVG(duration_ms), 0) AS avg_ms FROM job_attempts "
            "WHERE workspace_id = ? AND status = 'succeeded'",
            (workspace_id,),
        )
        ai = fetch_one(
            conn,
            """
            SELECT COUNT(*) AS runs,
                   COALESCE(SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END), 0) AS failures,
                   COALESCE(SUM(cost_cents), 0) AS cost,
                   COALESCE(AVG(latency_ms), 0) AS avg_latency
            FROM ai_usage WHERE workspace_id = ?
            """,
            (workspace_id,),
        )
        lead_rows = fetch_all(
            conn,
            "SELECT stage, COUNT(*) AS c FROM leads WHERE workspace_id = ? GROUP BY stage",
            (workspace_id,),
        )
        inquiry_rows = fetch_all(
            conn,
            "SELECT status, COUNT(*) AS c FROM customer_inquiries WHERE workspace_id = ? GROUP BY status",
            (workspace_id,),
        )
        order_rows = fetch_all(
            conn,
            "SELECT status, COUNT(*) AS c FROM service_orders WHERE workspace_id = ? GROUP BY status",
            (workspace_id,),
        )
        outcome_rows = fetch_all(
            conn,
            "SELECT status, COUNT(*) AS c FROM outcomes WHERE workspace_id = ? GROUP BY status",
            (workspace_id,),
        )

    jobs = {row["status"]: int(row["c"]) for row in job_rows}
    job_total = sum(jobs.values())
    job_succeeded = jobs.get("succeeded", 0)
    job_failed = jobs.get("failed", 0) + jobs.get("dead", 0)

    ai_row = ai or {}
    ai_runs = int(ai_row.get("runs") or 0)
    ai_failures = int(ai_row.get("failures") or 0)
    ai_cost = round(float(ai_row.get("cost") or 0), 6)

    leads = {row["stage"]: int(row["c"]) for row in lead_rows}
    lead_total = sum(leads.values())
    qualified = leads.get("qualified", 0)
    converted = leads.get("converted", 0)

    inquiries = {row["status"]: int(row["c"]) for row in inquiry_rows}
    inquiry_total = sum(inquiries.values())

    orders = {row["status"]: int(row["c"]) for row in order_rows}
    order_total = sum(orders.values())
    delivered = orders.get("delivered", 0)

    outcomes = {row["status"]: int(row["c"]) for row in outcome_rows}
    outcome_total = sum(outcomes.values())
    outcome_verified = outcomes.get("verified", 0)

    return {
        "generated_at": utc_now(),
        "jobs": {
            "total": job_total,
            "succeeded": job_succeeded,
            "failed": job_failed,
            "dead": jobs.get("dead", 0),
            "completion_rate": _rate(job_succeeded, job_total),
            "failure_rate": _rate(job_failed, job_total),
            "avg_duration_ms": round(float((job_duration or {}).get("avg_ms") or 0), 1)
            if job_succeeded
            else None,
        },
        "ai": {
            "runs": ai_runs,
            "failures": ai_failures,
            "failure_rate": _rate(ai_failures, ai_runs),
            "cost_cents": ai_cost,
            "avg_latency_ms": round(float(ai_row.get("avg_latency") or 0), 1) if ai_runs else None,
        },
        "leads": {
            "total": lead_total,
            "qualified": qualified,
            "converted": converted,
            "qualified_rate": _rate(qualified, lead_total),
            "conversion_rate": _rate(converted, lead_total),
            "by_stage": leads,
        },
        "inquiries": {
            "total": inquiry_total,
            "by_status": inquiries,
        },
        "service_orders": {
            "total": order_total,
            "delivered": delivered,
            "delivery_rate": _rate(delivered, order_total),
            "by_status": orders,
        },
        "outcomes": {
            "total": outcome_total,
            "verified": outcome_verified,
            "verification_rate": _rate(outcome_verified, outcome_total),
            "failed": outcomes.get("failed", 0),
            "by_status": outcomes,
        },
        "operational_cost_cents": ai_cost,
        "sources": {
            "jobs": "Recorded background jobs and attempts",
            "ai": "Recorded AI usage rows (cost is estimated from configured provider pricing)",
            "leads": "Lead records and their current stage",
            "inquiries": "Customer inquiry records",
            "service_orders": "Service order records and their lifecycle status",
            "outcomes": "Outcome assurance records",
        },
        "note": (
            "Rates are null when the denominator is zero. Cost reflects recorded AI usage only; "
            "no revenue, margin or ROI figure is guessed."
        ),
    }


def snapshot(
    db,
    workspace_id: str,
    *,
    metric: str,
    value: float | None,
    unit: str = "",
    period_start: str | None = None,
    period_end: str | None = None,
    source: str = "derived",
    note: str = "",
) -> dict[str, Any]:
    now = utc_now()
    snapshot_id = uuid.uuid4().hex
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO business_metric_snapshots
                (id, workspace_id, metric, value, unit, period_start, period_end,
                 source, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot_id,
                workspace_id,
                metric.strip()[:120],
                value,
                unit[:40],
                period_start,
                period_end,
                source[:60],
                note[:500],
                now,
            ),
        )
        row = fetch_one(conn, "SELECT * FROM business_metric_snapshots WHERE id = ?", (snapshot_id,))
    assert row is not None
    return {
        "id": row["id"],
        "metric": row["metric"],
        "value": row["value"],
        "unit": row.get("unit", ""),
        "period_start": row.get("period_start"),
        "period_end": row.get("period_end"),
        "source": row.get("source"),
        "note": row.get("note", ""),
        "created_at": row.get("created_at"),
    }


def snapshots(db, workspace_id: str, limit: int = 100) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM business_metric_snapshots WHERE workspace_id = ? "
            "ORDER BY created_at DESC LIMIT ?",
            (workspace_id, max(1, min(300, int(limit)))),
        )
    return [
        {
            "id": row["id"],
            "metric": row["metric"],
            "value": row["value"],
            "unit": row.get("unit", ""),
            "period_start": row.get("period_start"),
            "period_end": row.get("period_end"),
            "source": row.get("source"),
            "note": row.get("note", ""),
            "created_at": row.get("created_at"),
        }
        for row in rows
    ]
