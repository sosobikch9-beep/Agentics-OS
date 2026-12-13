"""Database migration and startup-seeding tests.

These tests prove that a brand-new SQLite database receives every numbered
migration exactly once, that legacy tables gained workspace scoping, and that
startup seeds the plans, roles, agents, departments and default workspace the
SaaS layer relies on.
"""

from __future__ import annotations

from backend.database import Database, fetch_all, fetch_one
from backend.main import create_app

EXPECTED_MIGRATIONS = {
    "001_v0.2.sql",
    "002_v0.3.sql",
    "003_v0.2_cleanup.sql",
    "004_v0.4.sql",
    "005_v0.5_execution_layer.sql",
    "006_v0.5_monitoring.sql",
    "007_v0.6_leadflow_discovery.sql",
    "008_v0.6_leadflow_onboarding.sql",
    "009_v0.6_automation_templates.sql",
    "010_v0.6_customer_inquiries.sql",
    "011_v0.7_service_delivery.sql",
    "012_v0.8_adi_distributed_intelligence.sql",
    "013_v0.8_durable_jobs.sql",
    "014_v0.8_business_engine.sql",
    "015_v0.8_integration_trust.sql",
    "016_v0.8_saas_entitlements.sql",
    "017_v0.9_production_hardening.sql",
    "018_v0.10_security_trust.sql",
}

EXPECTED_TABLES = {
    # Legacy v0.1
    "agents",
    "agent_permissions",
    "objectives",
    "tasks",
    "approvals",
    "activities",
    "memories",
    "settings",
    "schema_migrations",
    # Lead generation and CRM
    "lead_sources",
    "leads",
    "lead_activities",
    "lead_duplicates",
    "enrichment_records",
    "qualifications",
    "leadflow_customer_profiles",
    "leadflow_knowledge_items",
    "leadflow_follow_up_records",
    "campaigns",
    "campaign_leads",
    "outreach_drafts",
    # Executive team
    "departments",
    "projects",
    "department_messages",
    "department_reports",
    # SaaS
    "users",
    "workspaces",
    "workspace_members",
    "sessions",
    "plans",
    "subscriptions",
    "usage_counters",
    "usage_events",
    "billing_events",
    "workspace_settings",
    "role_permissions",
    # Unified execution layer
    "autonomy_policies",
    "tool_integrations",
    "tool_executions",
    "workflow_runs",
    "workflow_steps",
    "execution_events",
    "alerts",
    "service_orders",
    "support_tickets",
    "health_checks",
    "backups",
    # AI customer response system (Phase 6)
    "customer_inquiries",
    "inquiry_drafts",
    # Service delivery / QA / monitoring (Phase 7)
    "service_order_history",
    "delivery_qa_checks",
    "delivery_evidence",
    "delivery_qa_results",
    "delivery_approvals",
    # Platform transformation (v0.8)
    "ai_providers",
    "ai_servers",
    "ai_server_checks",
    "ai_usage",
    "jobs",
    "job_attempts",
    "job_events",
    "workers",
    "capacity_policies",
    "scaling_events",
    "business_assessments",
    "business_problems",
    "solution_recommendations",
    "outcomes",
    "outcome_checks",
    "business_metric_snapshots",
    "business_integrations",
    "integration_health_events",
    "data_sources",
    "data_quality_events",
    "entitlements",
    "invoices",
    "rate_limits",
    # Security, privacy and trust center (v0.10)
    "data_assets",
    "retention_policies",
    "privacy_requests",
    "privacy_request_events",
    "security_events",
    "secret_registry",
    "credential_access_events",
    "security_threats",
    "security_reports",
    "security_settings",
}

WORKSPACE_SCOPED_TABLES = [
    "objectives",
    "tasks",
    "approvals",
    "activities",
    "memories",
    "lead_sources",
    "leads",
    "lead_activities",
    "lead_duplicates",
    "enrichment_records",
    "qualifications",
    "leadflow_customer_profiles",
    "leadflow_knowledge_items",
    "leadflow_follow_up_records",
    "campaigns",
    "campaign_leads",
    "outreach_drafts",
    "projects",
    "department_messages",
    "department_reports",
    "tool_integrations",
    "tool_executions",
    "workflow_runs",
    "workflow_steps",
    "execution_events",
    "alerts",
    "service_orders",
    "support_tickets",
    "health_checks",
    "backups",
    # Platform transformation (v0.8). ``workers`` is intentionally global.
    "ai_providers",
    "ai_servers",
    "ai_server_checks",
    "ai_usage",
    "jobs",
    "job_attempts",
    "job_events",
    "capacity_policies",
    "scaling_events",
    "business_assessments",
    "business_problems",
    "solution_recommendations",
    "outcomes",
    "outcome_checks",
    "business_metric_snapshots",
    "business_integrations",
    "integration_health_events",
    "data_sources",
    "data_quality_events",
    "entitlements",
    "invoices",
]


def _tables(conn) -> set[str]:
    return {
        row["name"]
        for row in fetch_all(
            conn, "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }


def test_fresh_database_applies_every_migration_once(tmp_path):
    db = Database(tmp_path / "fresh.db")
    db.init()
    # Running init again must not re-apply or duplicate anything.
    db.init()

    with db.session() as conn:
        applied = [
            row["name"] for row in fetch_all(conn, "SELECT name FROM schema_migrations")
        ]
        tables = _tables(conn)

    assert set(applied) == EXPECTED_MIGRATIONS
    assert len(applied) == len(EXPECTED_MIGRATIONS)
    assert EXPECTED_TABLES <= tables


def test_workspace_scoped_tables_have_workspace_id(tmp_path):
    db = Database(tmp_path / "scoped.db")
    db.init()

    with db.session() as conn:
        for table in WORKSPACE_SCOPED_TABLES:
            columns = {
                row["name"] for row in fetch_all(conn, f"PRAGMA table_info({table})")
            }
            assert "workspace_id" in columns, f"{table} is missing workspace_id"

        lead_columns = {
            row["name"] for row in fetch_all(conn, "PRAGMA table_info(leads)")
        }
        # Canonical lead fields plus workspace scoping.
        assert {
            "workspace_id",
            "name",
            "domain",
            "score",
            "stage",
            "status",
            "source_type",
            "created_at",
        } <= lead_columns


def test_startup_seeds_plans_workspace_roles_agents_and_departments(tmp_path):
    app = create_app(db_path=tmp_path / "seeded.db")

    with app.state.db.session() as conn:
        plans = [row["id"] for row in fetch_all(conn, "SELECT id FROM plans ORDER BY sort_order")]
        assert plans == ["free", "starter", "growth", "enterprise"]

        workspace = fetch_one(conn, "SELECT * FROM workspaces WHERE id = 'default'")
        assert workspace is not None
        assert workspace["onboarding_completed"] == 1

        subscription = fetch_one(
            conn,
            """
            SELECT s.plan_id, p.max_leads, p.max_campaigns
            FROM subscriptions s JOIN plans p ON p.id = s.plan_id
            WHERE s.workspace_id = 'default'
            """,
        )
        assert subscription["plan_id"] == "enterprise"
        assert subscription["max_leads"] == -1
        assert subscription["max_campaigns"] == -1

        roles = {
            row["role"]
            for row in fetch_all(conn, "SELECT DISTINCT role FROM role_permissions")
        }
        assert {"owner", "admin", "member", "viewer", "client"} <= roles

        agent_ids = {row["id"] for row in fetch_all(conn, "SELECT id FROM agents")}
        assert {
            "ceo",
            "cto",
            "coo",
            "cfo",
            "cmo",
            "cro",
            "researcher",
        } <= agent_ids

        departments = fetch_one(conn, "SELECT COUNT(*) AS c FROM departments")
        assert departments["c"] == 6


def test_startup_is_idempotent(tmp_path):
    path = tmp_path / "twice.db"
    create_app(db_path=path)
    create_app(db_path=path)

    db = Database(path)
    with db.session() as conn:
        default_workspaces = fetch_one(
            conn, "SELECT COUNT(*) AS c FROM workspaces WHERE id = 'default'"
        )
        plan_count = fetch_one(conn, "SELECT COUNT(*) AS c FROM plans")
        applied = fetch_all(conn, "SELECT name FROM schema_migrations")

    assert default_workspaces["c"] == 1
    assert plan_count["c"] == 4
    assert len(applied) == len(EXPECTED_MIGRATIONS)


def test_new_migration_preserves_existing_tenant_rows(tmp_path, monkeypatch):
    from backend import database as dbmod

    forward = dbmod.migration_files()
    original = dbmod.migration_files
    monkeypatch.setattr(
        dbmod,
        "migration_files",
        lambda: [path for path in forward if not path.name.startswith("017_")],
    )
    db = dbmod.Database(tmp_path / "preserve.db")
    db.init()

    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO workspaces (id, name, slug, onboarding_completed, onboarding_json, created_at, updated_at)
            VALUES (?, ?, ?, 0, '{}', ?, ?)
            """,
            ("tenant-a", "Tenant A", "tenant-a", "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
        )
        conn.execute(
            """
            INSERT INTO leads (id, workspace_id, name, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("lead-1", "tenant-a", "Preserved Lead", "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
        )

    monkeypatch.setattr(dbmod, "migration_files", original)
    db.init()

    with db.session() as conn:
        lead = fetch_one(conn, "SELECT * FROM leads WHERE id = 'lead-1'")
        workspace = fetch_one(conn, "SELECT * FROM workspaces WHERE id = 'tenant-a'")
        applied = {row["name"] for row in fetch_all(conn, "SELECT name FROM schema_migrations")}
        rate_table = fetch_one(
            conn,
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'rate_limits'",
        )

    assert lead is not None and lead["workspace_id"] == "tenant-a"
    assert workspace is not None and workspace["slug"] == "tenant-a"
    assert "017_v0.9_production_hardening.sql" in applied
    assert rate_table is not None


def test_down_migration_is_reversible_and_reapplies(tmp_path):
    from backend import database as dbmod
    from backend.migrate import main as migrate_main

    db = dbmod.Database(tmp_path / "down.db")
    db.init()

    exit_code = migrate_main(["--db", str(db.path), "--down", "017_v0.9_production_hardening.sql", "--json"])
    assert exit_code == 0

    with db.session() as conn:
        tables = {row["name"] for row in fetch_all(conn, "SELECT name FROM sqlite_master WHERE type='table'")}
        applied = {row["name"] for row in fetch_all(conn, "SELECT name FROM schema_migrations")}
    assert "rate_limits" not in tables
    assert "017_v0.9_production_hardening.sql" not in applied

    # Re-running the forward migration restores the table without touching data.
    db.init()
    with db.session() as conn:
        restored = fetch_one(
            conn,
            "SELECT name FROM sqlite_master WHERE type='table' AND name='rate_limits'",
        )
    assert restored is not None


def test_migrate_check_reports_none_on_current_database(tmp_path):
    from backend import database as dbmod
    from backend.migrate import main as migrate_main

    db = dbmod.Database(tmp_path / "check.db")
    db.init()
    assert migrate_main(["--db", str(db.path), "--check", "--json"]) == 0


def test_migrate_check_does_not_create_a_missing_database(tmp_path):
    from backend.migrate import main as migrate_main

    path = tmp_path / "missing.db"
    assert migrate_main(["--db", str(path), "--check", "--json"]) == 0
    # A check is read-only: it must not create the SQLite file or its schema.
    assert not path.exists()
