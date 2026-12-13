-- v0.5: unified autonomous execution layer foundation.
-- Additive only. Existing data and workflows remain valid.

CREATE TABLE IF NOT EXISTS autonomy_policies (
    workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    level TEXT NOT NULL DEFAULT 'draft_recommend',
    allow_read_tools INTEGER NOT NULL DEFAULT 1,
    allow_draft_tools INTEGER NOT NULL DEFAULT 1,
    allow_reversible_tools INTEGER NOT NULL DEFAULT 0,
    allow_external_tools INTEGER NOT NULL DEFAULT 0,
    require_approval_external_send INTEGER NOT NULL DEFAULT 1,
    require_approval_deploy INTEGER NOT NULL DEFAULT 1,
    require_approval_financial INTEGER NOT NULL DEFAULT 1,
    require_approval_contract INTEGER NOT NULL DEFAULT 1,
    require_approval_destructive INTEGER NOT NULL DEFAULT 1,
    require_approval_account_change INTEGER NOT NULL DEFAULT 1,
    max_auto_retries INTEGER NOT NULL DEFAULT 1,
    model_routing_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tool_integrations (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    tool_name TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'configured',
    config_json TEXT NOT NULL DEFAULT '{}',
    secret_ref TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(workspace_id, tool_name, provider)
);

CREATE TABLE IF NOT EXISTS tool_executions (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    tool_name TEXT NOT NULL,
    action TEXT NOT NULL,
    status TEXT NOT NULL,
    risk_level TEXT NOT NULL DEFAULT 'low',
    initiated_by TEXT NOT NULL DEFAULT 'system',
    actor_agent_id TEXT,
    workflow_run_id TEXT,
    workflow_step_id TEXT,
    input_json TEXT NOT NULL DEFAULT '{}',
    output_json TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    duration_ms INTEGER
);

CREATE TABLE IF NOT EXISTS workflow_runs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    workflow_type TEXT NOT NULL,
    name TEXT NOT NULL,
    objective_id TEXT REFERENCES objectives(id) ON DELETE SET NULL,
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    autonomy_level TEXT NOT NULL DEFAULT 'draft_recommend',
    initiated_by TEXT NOT NULL DEFAULT 'system',
    input_json TEXT NOT NULL DEFAULT '{}',
    output_json TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS workflow_steps (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    step_type TEXT NOT NULL,
    tool_name TEXT,
    agent_id TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    depends_on_json TEXT NOT NULL DEFAULT '[]',
    input_json TEXT NOT NULL DEFAULT '{}',
    output_json TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 1,
    requires_approval INTEGER NOT NULL DEFAULT 0,
    approval_id TEXT,
    started_at TEXT,
    completed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS execution_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    run_id TEXT REFERENCES workflow_runs(id) ON DELETE CASCADE,
    step_id TEXT REFERENCES workflow_steps(id) ON DELETE CASCADE,
    level TEXT NOT NULL DEFAULT 'info',
    event_type TEXT NOT NULL,
    message TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alerts (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    severity TEXT NOT NULL DEFAULT 'warning',
    status TEXT NOT NULL DEFAULT 'open',
    source_type TEXT NOT NULL,
    source_id TEXT,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS service_orders (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    customer_name TEXT NOT NULL,
    customer_contact TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    requirements TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'received',
    priority TEXT NOT NULL DEFAULT 'medium',
    assigned_project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    workflow_run_id TEXT REFERENCES workflow_runs(id) ON DELETE SET NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS support_tickets (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    subject TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    requester TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    priority TEXT NOT NULL DEFAULT 'medium',
    category TEXT NOT NULL DEFAULT 'general',
    assigned_agent_id TEXT,
    resolution TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_tool_exec_workspace ON tool_executions(workspace_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_tool_exec_run ON tool_executions(workspace_id, workflow_run_id);
CREATE INDEX IF NOT EXISTS idx_runs_workspace ON workflow_runs(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_status ON workflow_runs(workspace_id, status);
CREATE INDEX IF NOT EXISTS idx_steps_run ON workflow_steps(run_id, position);
CREATE INDEX IF NOT EXISTS idx_events_run ON execution_events(run_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_alerts_workspace ON alerts(workspace_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_service_orders_workspace ON service_orders(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_support_tickets_workspace ON support_tickets(workspace_id, status, created_at DESC);
