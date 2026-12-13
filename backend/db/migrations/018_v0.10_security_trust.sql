-- Phase 10: Security, Privacy & Trust Center (v0.10)
-- Additive only. No existing table or row is altered or removed. All tables are
-- workspace-scoped so the existing tenancy model continues to isolate tenants.
-- PostgreSQL compatibility: this file uses only portable DDL; the adapter
-- translates INTEGER PRIMARY KEY AUTOINCREMENT into an identity column.

-- ---------------------------------------------------------------------------
-- Data inventory and classification
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS data_assets (
    id                     TEXT PRIMARY KEY,
    workspace_id           TEXT NOT NULL,
    name                   TEXT NOT NULL,
    category               TEXT NOT NULL DEFAULT 'operational',
    classification         TEXT NOT NULL DEFAULT 'internal',
    source_table           TEXT NOT NULL DEFAULT '',
    contains_personal_data INTEGER NOT NULL DEFAULT 0,
    lawful_basis           TEXT NOT NULL DEFAULT '',
    retention_policy_id    TEXT,
    notes                  TEXT NOT NULL DEFAULT '',
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_data_assets_workspace
    ON data_assets(workspace_id, classification);

CREATE UNIQUE INDEX IF NOT EXISTS idx_data_assets_workspace_name
    ON data_assets(workspace_id, name);

-- ---------------------------------------------------------------------------
-- Configurable retention policies
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS retention_policies (
    id             TEXT PRIMARY KEY,
    workspace_id   TEXT NOT NULL,
    name           TEXT NOT NULL,
    data_category  TEXT NOT NULL,
    target_table   TEXT NOT NULL,
    retention_days INTEGER NOT NULL DEFAULT 365,
    action         TEXT NOT NULL DEFAULT 'delete', -- delete|anonymize
    legal_basis    TEXT NOT NULL DEFAULT '',
    enabled        INTEGER NOT NULL DEFAULT 1,
    last_run_at    TEXT,
    next_run_at    TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_retention_workspace
    ON retention_policies(workspace_id, enabled);

CREATE UNIQUE INDEX IF NOT EXISTS idx_retention_workspace_name
    ON retention_policies(workspace_id, name);

-- ---------------------------------------------------------------------------
-- Privacy requests, export snapshots and immutable request history
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS privacy_requests (
    id             TEXT PRIMARY KEY,
    workspace_id   TEXT NOT NULL,
    kind           TEXT NOT NULL, -- export|deletion|rectification
    subject_email  TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'pending', -- pending|approved|completed|rejected|blocked
    requested_by   TEXT,
    legal_hold     INTEGER NOT NULL DEFAULT 0,
    notes          TEXT NOT NULL DEFAULT '',
    export_json    TEXT,
    requested_at   TEXT NOT NULL,
    due_at         TEXT,
    completed_at   TEXT,
    updated_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_privacy_requests_workspace
    ON privacy_requests(workspace_id, status, requested_at DESC);

CREATE TABLE IF NOT EXISTS privacy_request_events (
    id            TEXT PRIMARY KEY,
    workspace_id  TEXT NOT NULL,
    request_id    TEXT NOT NULL,
    event_type    TEXT NOT NULL,
    message       TEXT NOT NULL DEFAULT '',
    actor_user_id TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_privacy_request_events_request
    ON privacy_request_events(workspace_id, request_id, created_at DESC);

-- ---------------------------------------------------------------------------
-- Tamper-evident security event log
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS security_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id  TEXT NOT NULL,
    event_type    TEXT NOT NULL,
    severity      TEXT NOT NULL DEFAULT 'info', -- info|notice|warning|critical
    actor_user_id TEXT,
    session_id    TEXT,
    ip_address    TEXT,
    message       TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    prev_hash     TEXT NOT NULL DEFAULT 'GENESIS',
    entry_hash    TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_security_events_workspace
    ON security_events(workspace_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_security_events_type
    ON security_events(workspace_id, event_type, created_at DESC);

-- ---------------------------------------------------------------------------
-- Secret references (never values) and credential access auditing
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS secret_registry (
    id                 TEXT PRIMARY KEY,
    workspace_id       TEXT NOT NULL,
    name               TEXT NOT NULL,
    kind               TEXT NOT NULL DEFAULT 'env', -- env|provider|integration
    reference          TEXT NOT NULL,
    provider_id        TEXT,
    integration_id     TEXT,
    status             TEXT NOT NULL DEFAULT 'active', -- active|rotating|retired|missing
    last_rotated_at    TEXT,
    rotation_due_days  INTEGER NOT NULL DEFAULT 90,
    last_checked_at    TEXT,
    exposure_status    TEXT NOT NULL DEFAULT 'not_checked', -- clear|detected|not_checked
    exposure_checked_at TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_secret_registry_workspace
    ON secret_registry(workspace_id, status);

CREATE UNIQUE INDEX IF NOT EXISTS idx_secret_registry_workspace_ref
    ON secret_registry(workspace_id, reference);

CREATE TABLE IF NOT EXISTS credential_access_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id  TEXT NOT NULL,
    secret_id     TEXT,
    reference     TEXT NOT NULL DEFAULT '',
    actor_user_id TEXT,
    context       TEXT NOT NULL DEFAULT '',
    outcome       TEXT NOT NULL DEFAULT 'used', -- used|missing|denied
    created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_credential_access_workspace
    ON credential_access_events(workspace_id, created_at DESC);

-- ---------------------------------------------------------------------------
-- Threat map, reports and workspace security settings
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS security_threats (
    id                  TEXT PRIMARY KEY,
    workspace_id        TEXT NOT NULL,
    component           TEXT NOT NULL,
    risk_rating         TEXT NOT NULL DEFAULT 'medium', -- low|medium|high|critical
    existing_protection TEXT NOT NULL DEFAULT '',
    missing_protection  TEXT NOT NULL DEFAULT '',
    test_status         TEXT NOT NULL DEFAULT 'not_tested', -- not_tested|partial|tested
    last_assessed_at    TEXT,
    remediation_status  TEXT NOT NULL DEFAULT 'open', -- open|in_progress|mitigated|accepted
    remediation_notes   TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_security_threats_workspace_component
    ON security_threats(workspace_id, component);

CREATE TABLE IF NOT EXISTS security_reports (
    id            TEXT PRIMARY KEY,
    workspace_id  TEXT NOT NULL,
    report_type   TEXT NOT NULL DEFAULT 'posture',
    summary_json  TEXT NOT NULL DEFAULT '{}',
    generated_by  TEXT,
    created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_security_reports_workspace
    ON security_reports(workspace_id, created_at DESC);

CREATE TABLE IF NOT EXISTS security_settings (
    workspace_id             TEXT PRIMARY KEY,
    privacy_frameworks_json  TEXT NOT NULL DEFAULT '[]',
    session_timeout_days     INTEGER NOT NULL DEFAULT 30,
    retention_dry_run        INTEGER NOT NULL DEFAULT 1,
    data_export_enabled      INTEGER NOT NULL DEFAULT 1,
    deletion_enabled         INTEGER NOT NULL DEFAULT 1,
    updated_at               TEXT NOT NULL
);
