"""SaaS startup seeding.

The legacy installation is represented as a single ``default`` workspace. It
receives an unlimited enterprise subscription so existing v0.1 automations keep
working, while newly registered customers start on the free plan.
"""

from __future__ import annotations

import json

from ..config import get_config
from ..database import Database, fetch_one, utc_now
from .subscriptions import create_subscription, seed_plans
from .workspaces import seed_role_permissions

DEFAULT_WORKSPACE_ID = "default"


def seed_saas(db: Database) -> None:
    config = get_config()
    now = utc_now()
    with db.session() as conn:
        seed_plans(conn)
        seed_role_permissions(conn)

        workspace = fetch_one(conn, "SELECT id FROM workspaces WHERE id = ?", (DEFAULT_WORKSPACE_ID,))
        if not workspace:
            conn.execute(
                """
                INSERT INTO workspaces
                    (id, name, slug, owner_user_id, onboarding_completed, onboarding_json,
                     created_at, updated_at)
                VALUES (?, 'Default workspace', 'default', NULL, 1, ?, ?, ?)
                """,
                (DEFAULT_WORKSPACE_ID, json.dumps({"profile": True, "workspace": True, "plan": True, "first_objective": True}), now, now),
            )
        conn.execute(
            """
            INSERT INTO workspace_settings (workspace_id, key, value, updated_at)
            VALUES (?, 'company_name', ?, ?)
            ON CONFLICT(workspace_id, key) DO NOTHING
            """,
            (DEFAULT_WORKSPACE_ID, json.dumps(config.company_name), now),
        )
        create_subscription(conn, DEFAULT_WORKSPACE_ID, "enterprise", billing_mode=config.billing_mode)
