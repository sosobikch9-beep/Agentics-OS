"""Plans, usage metering and simulated billing.

Billing is intentionally simulated. No payment processor is contacted; every
billing event is labelled ``simulated`` and stored locally so the flow can be
tested safely. Limits use ``-1`` for unlimited.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from ..database import fetch_all, fetch_one, utc_now
from .billing import get_billing_provider

UNLIMITED = -1

PLAN_DEFINITIONS: list[dict[str, Any]] = [
    {
        "id": "free",
        "name": "Free",
        "description": "Evaluate Agentics OS with a small workspace.",
        "price_cents": 0,
        "max_members": 3,
        "max_leads": 100,
        "max_campaigns": 3,
        "max_projects": 10,
        "max_tasks_month": 500,
        "max_ai_runs_month": 200,
        "features": ["Lead CRM", "AI executive team", "Simulated billing"],
        "sort_order": 0,
    },
    {
        "id": "starter",
        "name": "Starter",
        "description": "For a small team running regular outreach.",
        "price_cents": 1900,
        "max_members": 5,
        "max_leads": 2500,
        "max_campaigns": 25,
        "max_projects": 100,
        "max_tasks_month": 5000,
        "max_ai_runs_month": 2000,
        "features": ["Everything in Free", "5 seats", "2,500 leads"],
        "sort_order": 1,
    },
    {
        "id": "growth",
        "name": "Growth",
        "description": "For scaling sales and marketing operations.",
        "price_cents": 9900,
        "max_members": 20,
        "max_leads": 25000,
        "max_campaigns": 100,
        "max_projects": 1000,
        "max_tasks_month": 50000,
        "max_ai_runs_month": 20000,
        "features": ["Everything in Starter", "20 seats", "25,000 leads"],
        "sort_order": 2,
    },
    {
        "id": "enterprise",
        "name": "Enterprise",
        "description": "Unlimited workspace for the local operator or legacy install.",
        "price_cents": 0,
        "max_members": UNLIMITED,
        "max_leads": UNLIMITED,
        "max_campaigns": UNLIMITED,
        "max_projects": UNLIMITED,
        "max_tasks_month": UNLIMITED,
        "max_ai_runs_month": UNLIMITED,
        "features": ["Unlimited usage", "Workspace isolation", "Legacy default workspace"],
        "sort_order": 3,
    },
]

PLAN_COLUMNS = {
    "members": "max_members",
    "leads": "max_leads",
    "campaigns": "max_campaigns",
    "projects": "max_projects",
    "tasks_month": "max_tasks_month",
    "ai_runs_month": "max_ai_runs_month",
}

COUNTER_TABLES = {
    "leads": "leads",
    "campaigns": "campaigns",
    "projects": "projects",
    "members": "workspace_members",
}


class PlanNotFound(LookupError):
    pass


class PlanLimitExceeded(PermissionError):
    def __init__(self, metric: str, used: int, limit: int, plan_name: str) -> None:
        self.metric = metric
        self.used = used
        self.limit = limit
        self.plan_name = plan_name
        super().__init__(
            f"The {plan_name} plan allows {limit} {metric.replace('_', ' ')}; "
            f"{used} are already in use. Upgrade the plan to continue."
        )


def current_period() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _period_end() -> str:
    now = datetime.now(timezone.utc)
    if now.month == 12:
        end = now.replace(year=now.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        end = now.replace(month=now.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)
    return end.isoformat(timespec="seconds")


def _plan_public(row: dict[str, Any]) -> dict[str, Any]:
    try:
        features = json.loads(row.get("features_json") or "[]")
    except (TypeError, json.JSONDecodeError):
        features = []
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row.get("description", ""),
        "price_cents": int(row.get("price_cents") or 0),
        "currency": row.get("currency", "USD"),
        "interval": row.get("interval", "month"),
        "limits": {
            "members": int(row.get("max_members", 0)),
            "leads": int(row.get("max_leads", 0)),
            "campaigns": int(row.get("max_campaigns", 0)),
            "projects": int(row.get("max_projects", 0)),
            "tasks_month": int(row.get("max_tasks_month", 0)),
            "ai_runs_month": int(row.get("max_ai_runs_month", 0)),
        },
        "features": features,
        "sort_order": int(row.get("sort_order") or 0),
    }


def seed_plans(conn) -> None:
    now = utc_now()
    for plan in PLAN_DEFINITIONS:
        conn.execute(
            """
            INSERT INTO plans
                (id, name, description, price_cents, currency, interval,
                 max_members, max_leads, max_campaigns, max_projects,
                 max_tasks_month, max_ai_runs_month, features_json, is_active,
                 sort_order, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'USD', 'month', ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                description = excluded.description,
                price_cents = excluded.price_cents,
                max_members = excluded.max_members,
                max_leads = excluded.max_leads,
                max_campaigns = excluded.max_campaigns,
                max_projects = excluded.max_projects,
                max_tasks_month = excluded.max_tasks_month,
                max_ai_runs_month = excluded.max_ai_runs_month,
                features_json = excluded.features_json,
                sort_order = excluded.sort_order,
                updated_at = excluded.updated_at
            """,
            (
                plan["id"],
                plan["name"],
                plan["description"],
                int(plan["price_cents"]),
                int(plan["max_members"]),
                int(plan["max_leads"]),
                int(plan["max_campaigns"]),
                int(plan["max_projects"]),
                int(plan["max_tasks_month"]),
                int(plan["max_ai_runs_month"]),
                json.dumps(plan["features"]),
                int(plan["sort_order"]),
                now,
                now,
            ),
        )


def list_plans(conn) -> list[dict[str, Any]]:
    rows = fetch_all(conn, "SELECT * FROM plans WHERE is_active = 1 ORDER BY sort_order, name")
    return [_plan_public(row) for row in rows]


def get_plan(conn, plan_id: str) -> dict[str, Any]:
    row = fetch_one(conn, "SELECT * FROM plans WHERE id = ? AND is_active = 1", (plan_id,))
    if not row:
        raise PlanNotFound("Unknown subscription plan.")
    return _plan_public(row)


def create_subscription(
    conn,
    workspace_id: str,
    plan_id: str = "free",
    *,
    billing_mode: str = "simulated",
) -> dict[str, Any]:
    plan = get_plan(conn, plan_id)
    now = utc_now()
    conn.execute(
        """
        INSERT INTO subscriptions
            (id, workspace_id, plan_id, status, billing_mode, started_at,
             current_period_start, current_period_end, created_at, updated_at)
        VALUES (?, ?, ?, 'active', ?, ?, ?, ?, ?, ?)
        ON CONFLICT(workspace_id) DO UPDATE SET
            plan_id = excluded.plan_id,
            status = 'active',
            billing_mode = excluded.billing_mode,
            current_period_start = excluded.current_period_start,
            current_period_end = excluded.current_period_end,
            cancelled_at = NULL,
            updated_at = excluded.updated_at
        """,
        (
            uuid.uuid4().hex,
            workspace_id,
            plan["id"],
            billing_mode,
            now,
            now,
            _period_end(),
            now,
            now,
        ),
    )
    return subscription_public(conn, workspace_id)


def get_subscription_row(conn, workspace_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT s.*, p.name AS plan_name, p.price_cents, p.currency AS plan_currency,
               p.interval, p.max_members, p.max_leads, p.max_campaigns, p.max_projects,
               p.max_tasks_month, p.max_ai_runs_month, p.features_json
        FROM subscriptions s JOIN plans p ON p.id = s.plan_id
        WHERE s.workspace_id = ?
        """,
        (workspace_id,),
    )
    if not row:
        raise PlanNotFound("This workspace has no subscription.")
    return row


def subscription_public(conn, workspace_id: str) -> dict[str, Any]:
    row = get_subscription_row(conn, workspace_id)
    try:
        features = json.loads(row.get("features_json") or "[]")
    except (TypeError, json.JSONDecodeError):
        features = []
    return {
        "workspace_id": workspace_id,
        "plan_id": row["plan_id"],
        "plan_name": row.get("plan_name"),
        "status": row.get("status", "active"),
        "billing_mode": row.get("billing_mode", "simulated"),
        "simulated": row.get("billing_mode", "simulated") == "simulated",
        "price_cents": int(row.get("price_cents") or 0),
        "currency": row.get("plan_currency", "USD"),
        "interval": row.get("interval", "month"),
        "started_at": row.get("started_at"),
        "current_period_start": row.get("current_period_start"),
        "current_period_end": row.get("current_period_end"),
        "cancelled_at": row.get("cancelled_at"),
        "limits": {
            "members": int(row.get("max_members", 0)),
            "leads": int(row.get("max_leads", 0)),
            "campaigns": int(row.get("max_campaigns", 0)),
            "projects": int(row.get("max_projects", 0)),
            "tasks_month": int(row.get("max_tasks_month", 0)),
            "ai_runs_month": int(row.get("max_ai_runs_month", 0)),
        },
        "features": features,
    }


def _counter(conn, workspace_id: str, metric: str, period: str | None = None) -> int:
    row = fetch_one(
        conn,
        "SELECT value FROM usage_counters WHERE workspace_id = ? AND metric = ? AND period = ?",
        (workspace_id, metric, period or current_period()),
    )
    return int(row["value"]) if row else 0


def _table_count(conn, workspace_id: str, metric: str) -> int:
    table = COUNTER_TABLES[metric]
    if metric == "members":
        row = fetch_one(
            conn,
            f"SELECT COUNT(*) AS c FROM {table} WHERE workspace_id = ? AND status = 'active'",
            (workspace_id,),
        )
    else:
        row = fetch_one(
            conn,
            f"SELECT COUNT(*) AS c FROM {table} WHERE workspace_id = ?",
            (workspace_id,),
        )
    return int((row or {}).get("c") or 0)


def usage_values(conn, workspace_id: str) -> dict[str, int]:
    period = current_period()
    return {
        "members": _table_count(conn, workspace_id, "members"),
        "leads": _table_count(conn, workspace_id, "leads"),
        "campaigns": _table_count(conn, workspace_id, "campaigns"),
        "projects": _table_count(conn, workspace_id, "projects"),
        "tasks_month": _counter(conn, workspace_id, "tasks_month", period),
        "ai_runs_month": _counter(conn, workspace_id, "ai_runs_month", period),
    }


def usage_summary(conn, workspace_id: str) -> dict[str, Any]:
    subscription = subscription_public(conn, workspace_id)
    used = usage_values(conn, workspace_id)
    limits = subscription["limits"]
    metrics = {}
    for key, value in used.items():
        limit = int(limits.get(key, 0))
        metrics[key] = {
            "used": value,
            "limit": limit,
            "remaining": None if limit < 0 else max(0, limit - value),
            "unlimited": limit < 0,
            "percent": None if limit < 0 else (round((value / limit) * 100, 1) if limit else 100.0),
        }
    return {
        "workspace_id": workspace_id,
        "period": current_period(),
        "plan_id": subscription["plan_id"],
        "plan_name": subscription["plan_name"],
        "billing_mode": subscription["billing_mode"],
        "simulated": subscription["simulated"],
        "metrics": metrics,
    }


def record_usage(
    conn,
    workspace_id: str,
    metric: str,
    quantity: int = 1,
    *,
    user_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    if quantity <= 0 or metric not in PLAN_COLUMNS:
        return
    period = current_period()
    now = utc_now()
    conn.execute(
        """
        INSERT INTO usage_counters (workspace_id, metric, period, value, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(workspace_id, metric, period) DO UPDATE SET
            value = value + excluded.value,
            updated_at = excluded.updated_at
        """,
        (workspace_id, metric, period, int(quantity), now),
    )
    conn.execute(
        """
        INSERT INTO usage_events
            (id, workspace_id, user_id, metric, quantity, period, metadata_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            uuid.uuid4().hex,
            workspace_id,
            user_id,
            metric,
            int(quantity),
            period,
            json.dumps(metadata or {}),
            now,
        ),
    )


def check_limit(conn, workspace_id: str, metric: str, quantity: int = 1) -> None:
    if metric not in PLAN_COLUMNS or quantity <= 0:
        return
    subscription = subscription_public(conn, workspace_id)
    limit = int(subscription["limits"].get(metric, 0))
    if limit < 0:
        return
    used = usage_values(conn, workspace_id).get(metric, 0)
    if used + quantity > limit:
        raise PlanLimitExceeded(metric, used, limit, subscription["plan_name"])


def change_plan(
    conn,
    workspace_id: str,
    plan_id: str,
    *,
    billing_mode: str = "simulated",
) -> dict[str, Any]:
    plan = get_plan(conn, plan_id)
    current = get_subscription_row(conn, workspace_id)
    now = utc_now()
    if current["plan_id"] == plan_id and current["status"] == "active":
        return subscription_public(conn, workspace_id)
    provider = get_billing_provider(billing_mode)
    result = provider.charge(
        workspace_id=workspace_id,
        amount_cents=int(plan["price_cents"]),
        currency=plan["currency"],
        description=f"Simulated subscription change to {plan['name']}.",
    )
    conn.execute(
        """
        UPDATE subscriptions
        SET plan_id = ?, status = 'active', billing_mode = ?, current_period_start = ?,
            current_period_end = ?, cancelled_at = NULL, updated_at = ?
        WHERE workspace_id = ?
        """,
        (plan["id"], result.provider, now, _period_end(), now, workspace_id),
    )
    conn.execute(
        """
        INSERT INTO billing_events
            (id, workspace_id, event_type, description, amount_cents, currency,
             status, provider, provider_ref, metadata_json, created_at)
        VALUES (?, ?, 'subscription.changed', ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            uuid.uuid4().hex,
            workspace_id,
            f"Simulated subscription change to {plan['name']}.",
            int(plan["price_cents"]),
            plan["currency"],
            result.status,
            result.provider,
            result.reference,
            json.dumps(
                {
                    "plan_id": plan["id"],
                    "from": current["plan_id"],
                    "billing_mode": billing_mode,
                    "simulated": result.simulated,
                }
            ),
            now,
        ),
    )
    return subscription_public(conn, workspace_id)


def billing_events(conn, workspace_id: str, limit: int = 100) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        "SELECT * FROM billing_events WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
        (workspace_id, limit),
    )
    result = []
    for row in rows:
        try:
            metadata = json.loads(row.get("metadata_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            metadata = {}
        result.append(
            {
                "id": row["id"],
                "event_type": row["event_type"],
                "description": row.get("description", ""),
                "amount_cents": int(row.get("amount_cents") or 0),
                "currency": row.get("currency", "USD"),
                "status": row.get("status", "simulated"),
                "provider": row.get("provider", "simulated"),
                "metadata": metadata,
                "simulated": True,
                "created_at": row.get("created_at"),
            }
        )
    return result


def usage_events(conn, workspace_id: str, limit: int = 100) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        "SELECT * FROM usage_events WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
        (workspace_id, limit),
    )
    result = []
    for row in rows:
        try:
            metadata = json.loads(row.get("metadata_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            metadata = {}
        result.append(
            {
                "id": row["id"],
                "metric": row["metric"],
                "quantity": int(row.get("quantity") or 0),
                "period": row.get("period"),
                "metadata": metadata,
                "created_at": row.get("created_at"),
            }
        )
    return result
