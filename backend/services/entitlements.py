"""Customer entitlements (Phase I).

Entitlements are an additive snapshot of what a workspace's current plan allows.
They never replace plan limits (which are still enforced by
``services.subscriptions``); they give the UI and workers a single place to ask
"is this capability enabled for this workspace, and what is its limit?".

Resolution is deterministic from the stored subscription. There is no hidden
grant and no fabricated feature: a feature not listed for a plan is disabled.
"""

from __future__ import annotations

import uuid
from typing import Any

from ..database import fetch_all, fetch_one, utc_now
from .subscriptions import PlanNotFound, subscription_public

# A feature is enabled only for the plans listed here.
FEATURE_PLANS: dict[str, set[str]] = {
    "business.engine": {"free", "starter", "growth", "enterprise"},
    "integration.intelligence": {"free", "starter", "growth", "enterprise"},
    "outcome.assurance": {"starter", "growth", "enterprise"},
    "platform.distributed": {"growth", "enterprise"},
    "advanced.analytics": {"growth", "enterprise"},
    "custom.integrations": {"enterprise"},
    "priority.support": {"enterprise"},
    "api.access": {"starter", "growth", "enterprise"},
}

# Plan limit column -> entitlement feature key. ``-1`` means unlimited.
LIMIT_FEATURES: dict[str, str] = {
    "members": "limit.members",
    "leads": "limit.leads",
    "campaigns": "limit.campaigns",
    "projects": "limit.projects",
    "tasks_month": "limit.tasks_month",
    "ai_runs_month": "limit.ai_runs_month",
}


def _public(row: dict[str, Any]) -> dict[str, Any]:
    limit = int(row.get("limit_value", -1))
    return {
        "feature_key": row["feature_key"],
        "enabled": bool(row.get("enabled", 0)),
        "limit_value": limit,
        "unlimited": limit < 0,
        "source_plan": row.get("source_plan", ""),
        "updated_at": row.get("updated_at"),
    }


def _desired(plan_id: str, limits: dict[str, Any]) -> dict[str, tuple[bool, int]]:
    desired: dict[str, tuple[bool, int]] = {}
    for feature, plans in FEATURE_PLANS.items():
        desired[feature] = (plan_id in plans, -1)
    for limit_key, feature in LIMIT_FEATURES.items():
        desired[feature] = (True, int(limits.get(limit_key, -1)))
    return desired


def sync_entitlements(db, workspace_id: str) -> list[dict[str, Any]]:
    """Resolve and persist entitlements from the current subscription."""

    try:
        with db.session() as conn:
            subscription = subscription_public(conn, workspace_id)
    except PlanNotFound:
        return []
    plan_id = subscription["plan_id"]
    desired = _desired(plan_id, subscription.get("limits") or {})
    now = utc_now()
    with db.session() as conn:
        for feature, (enabled, limit) in desired.items():
            existing = fetch_one(
                conn,
                "SELECT id FROM entitlements WHERE workspace_id = ? AND feature_key = ?",
                (workspace_id, feature),
            )
            if existing:
                conn.execute(
                    """
                    UPDATE entitlements
                    SET enabled = ?, limit_value = ?, source_plan = ?, updated_at = ?
                    WHERE workspace_id = ? AND feature_key = ?
                    """,
                    (1 if enabled else 0, limit, plan_id, now, workspace_id, feature),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO entitlements
                        (id, workspace_id, feature_key, enabled, limit_value,
                         source_plan, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        uuid.uuid4().hex,
                        workspace_id,
                        feature,
                        1 if enabled else 0,
                        limit,
                        plan_id,
                        now,
                    ),
                )
        rows = fetch_all(
            conn,
            "SELECT * FROM entitlements WHERE workspace_id = ? ORDER BY feature_key",
            (workspace_id,),
        )
    return [_public(row) for row in rows]


def list_entitlements(db, workspace_id: str, *, refresh: bool = True) -> list[dict[str, Any]]:
    if refresh:
        return sync_entitlements(db, workspace_id)
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM entitlements WHERE workspace_id = ? ORDER BY feature_key",
            (workspace_id,),
        )
    return [_public(row) for row in rows]


def has_entitlement(db, workspace_id: str, feature_key: str) -> bool:
    for item in list_entitlements(db, workspace_id):
        if item["feature_key"] == feature_key:
            return item["enabled"]
    return False


def set_entitlement(
    db,
    workspace_id: str,
    *,
    feature_key: str,
    enabled: bool,
    limit_value: int = -1,
) -> dict[str, Any]:
    feature = feature_key.strip()
    if not feature:
        raise ValueError("feature_key is required.")
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM entitlements WHERE workspace_id = ? AND feature_key = ?",
            (workspace_id, feature),
        )
        if row:
            conn.execute(
                "UPDATE entitlements SET enabled = ?, limit_value = ?, updated_at = ? "
                "WHERE workspace_id = ? AND feature_key = ?",
                (1 if enabled else 0, int(limit_value), now, workspace_id, feature),
            )
        else:
            conn.execute(
                """
                INSERT INTO entitlements
                    (id, workspace_id, feature_key, enabled, limit_value,
                     source_plan, updated_at)
                VALUES (?, ?, ?, ?, ?, '', ?)
                """,
                (
                    uuid.uuid4().hex,
                    workspace_id,
                    feature,
                    1 if enabled else 0,
                    int(limit_value),
                    now,
                ),
            )
        updated = fetch_one(
            conn,
            "SELECT * FROM entitlements WHERE workspace_id = ? AND feature_key = ?",
            (workspace_id, feature),
        )
    assert updated is not None
    return _public(updated)


def summary(db, workspace_id: str) -> dict[str, Any]:
    items = list_entitlements(db, workspace_id)
    return {
        "entitlements": items,
        "enabled": [item["feature_key"] for item in items if item["enabled"]],
        "disabled": [item["feature_key"] for item in items if not item["enabled"]],
    }
