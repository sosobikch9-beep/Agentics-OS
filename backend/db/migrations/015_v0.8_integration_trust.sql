-- Platform transformation Phase G: Integration Intelligence and Data Trust.
-- Additive only. Credentials are stored as environment variable references.

CREATE TABLE IF NOT EXISTS business_integrations (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'manual', -- manual|webhook|openai_compatible|email|storage|crm
    provider TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'configured', -- configured|connected|degraded|error|disabled
    config_json TEXT NOT NULL DEFAULT '{}',
    credential_env TEXT NOT NULL DEFAULT '', -- env var NAME only
    health_status TEXT NOT NULL DEFAULT 'unknown', -- unknown|healthy|unhealthy
    last_checked_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_business_integrations_ws
    ON business_integrations(workspace_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS integration_health_events (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    integration_id TEXT NOT NULL,
    status TEXT NOT NULL,
    error_class TEXT,
    message TEXT NOT NULL DEFAULT '',
    latency_ms INTEGER,
    checked_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_integration_health_integration
    ON integration_health_events(workspace_id, integration_id, checked_at DESC);

CREATE TABLE IF NOT EXISTS data_sources (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'manual', -- manual|import|crm|integration|webhook
    owner TEXT NOT NULL DEFAULT '',
    freshness_seconds INTEGER,
    last_synced_at TEXT,
    verified INTEGER NOT NULL DEFAULT 0,
    confidence REAL NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_data_sources_ws
    ON data_sources(workspace_id, created_at DESC);

CREATE TABLE IF NOT EXISTS data_quality_events (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    source_id TEXT,
    issue_type TEXT NOT NULL, -- stale|duplicate|missing|conflict|unverified|corrected
    severity TEXT NOT NULL DEFAULT 'warning',
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open', -- open|resolved
    resolved_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_data_quality_events_ws
    ON data_quality_events(workspace_id, status, created_at DESC);
