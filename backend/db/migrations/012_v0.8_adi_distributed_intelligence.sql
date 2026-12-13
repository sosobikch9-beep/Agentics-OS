-- Platform transformation Phase B: ADI provider abstraction and multi-server registry.
-- Additive only. No existing table is modified or removed.

CREATE TABLE IF NOT EXISTS ai_providers (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL, -- ollama|openai_compatible|mock
    base_url TEXT NOT NULL DEFAULT '',
    credential_env TEXT NOT NULL DEFAULT '', -- env var NAME only; never the secret value
    models_json TEXT NOT NULL DEFAULT '[]',
    timeout_seconds INTEGER NOT NULL DEFAULT 60,
    concurrency_limit INTEGER NOT NULL DEFAULT 4,
    rate_limit_per_minute INTEGER NOT NULL DEFAULT 60,
    cost_per_1k_input_cents REAL NOT NULL DEFAULT 0,
    cost_per_1k_output_cents REAL NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ai_providers_ws_name
    ON ai_providers(workspace_id, name);

CREATE TABLE IF NOT EXISTS ai_servers (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    name TEXT NOT NULL,
    endpoint TEXT NOT NULL DEFAULT '',
    models_json TEXT NOT NULL DEFAULT '[]',
    capabilities_json TEXT NOT NULL DEFAULT '[]',
    priority INTEGER NOT NULL DEFAULT 100,
    weight INTEGER NOT NULL DEFAULT 1,
    max_concurrency INTEGER NOT NULL DEFAULT 4,
    max_queue_depth INTEGER NOT NULL DEFAULT 100,
    status TEXT NOT NULL DEFAULT 'unknown', -- unknown|online|degraded|offline
    active_requests INTEGER NOT NULL DEFAULT 0,
    queue_depth INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_health_check TEXT,
    last_error TEXT,
    last_error_class TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_servers_ws_status
    ON ai_servers(workspace_id, status, priority);

CREATE TABLE IF NOT EXISTS ai_server_checks (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    server_id TEXT NOT NULL,
    status TEXT NOT NULL, -- online|degraded|offline|unknown
    latency_ms INTEGER,
    error_class TEXT,
    message TEXT NOT NULL DEFAULT '',
    models_json TEXT NOT NULL DEFAULT '[]',
    checked_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_server_checks_server
    ON ai_server_checks(workspace_id, server_id, checked_at DESC);

CREATE TABLE IF NOT EXISTS ai_usage (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    server_id TEXT,
    provider_id TEXT,
    provider_kind TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    task_type TEXT NOT NULL DEFAULT 'general',
    success INTEGER NOT NULL DEFAULT 1,
    latency_ms INTEGER,
    error_class TEXT,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cost_cents REAL NOT NULL DEFAULT 0,
    idempotency_key TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_usage_ws_created
    ON ai_usage(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ai_usage_ws_server
    ON ai_usage(workspace_id, server_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ai_usage_idempotency
    ON ai_usage(workspace_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
