-- v0.7 Phase 7: service delivery, QA, evidence, approval, monitoring (additive only).

ALTER TABLE service_orders ADD COLUMN service_type TEXT NOT NULL DEFAULT 'general';
ALTER TABLE service_orders ADD COLUMN deadline_at TEXT;
ALTER TABLE service_orders ADD COLUMN requested_by TEXT NOT NULL DEFAULT '';
ALTER TABLE service_orders ADD COLUMN accepted_at TEXT;
ALTER TABLE service_orders ADD COLUMN delivered_at TEXT;
ALTER TABLE service_orders ADD COLUMN blocked_reason TEXT;
ALTER TABLE service_orders ADD COLUMN revision_note TEXT;
ALTER TABLE service_orders ADD COLUMN approval_status TEXT NOT NULL DEFAULT 'not_requested'; -- not_requested|pending|approved|rejected|revision_requested
ALTER TABLE service_orders ADD COLUMN last_transition_at TEXT;

-- Normalize legacy statuses to Phase 7 lifecycle names where possible.
UPDATE service_orders SET status = 'requested' WHERE status = 'received';
UPDATE service_orders SET status = 'planned' WHERE status = 'planning';
-- in_progress/qa/delivered/blocked/cancelled already valid.

CREATE TABLE IF NOT EXISTS service_order_history (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    service_order_id TEXT NOT NULL,
    from_status TEXT,
    to_status TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT 'system',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_service_order_history_order
    ON service_order_history(workspace_id, service_order_id, created_at DESC);

ALTER TABLE tasks ADD COLUMN service_order_id TEXT;
ALTER TABLE tasks ADD COLUMN depends_on_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE tasks ADD COLUMN assigned_type TEXT NOT NULL DEFAULT 'agent'; -- agent|workflow|manual
ALTER TABLE tasks ADD COLUMN assigned_ref TEXT;
ALTER TABLE tasks ADD COLUMN execution_evidence_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE tasks ADD COLUMN duplicate_key TEXT;
ALTER TABLE tasks ADD COLUMN blocked_reason TEXT;

CREATE INDEX IF NOT EXISTS idx_tasks_service_order ON tasks(workspace_id, service_order_id);
CREATE INDEX IF NOT EXISTS idx_tasks_duplicate_key ON tasks(workspace_id, duplicate_key);

CREATE TABLE IF NOT EXISTS delivery_qa_checks (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    check_type TEXT NOT NULL DEFAULT 'manual', -- manual|artifact_exists|workflow_completed|no_critical_errors|approval_present|evidence_present
    required INTEGER NOT NULL DEFAULT 1,
    config_json TEXT NOT NULL DEFAULT '{}',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_delivery_qa_checks_workspace
    ON delivery_qa_checks(workspace_id, active, created_at DESC);

CREATE TABLE IF NOT EXISTS delivery_evidence (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    service_order_id TEXT NOT NULL,
    task_id TEXT,
    evidence_type TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    reference TEXT NOT NULL DEFAULT '',
    artifact_path TEXT,
    verification_status TEXT NOT NULL DEFAULT 'recorded', -- recorded|verified|rejected
    qa_result TEXT NOT NULL DEFAULT 'not_checked', -- not_checked|pass|fail
    source TEXT NOT NULL DEFAULT 'manual',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_by TEXT NOT NULL DEFAULT 'owner',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_delivery_evidence_order
    ON delivery_evidence(workspace_id, service_order_id, created_at DESC);

CREATE TABLE IF NOT EXISTS delivery_qa_results (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    service_order_id TEXT NOT NULL,
    check_id TEXT,
    check_name TEXT NOT NULL,
    status TEXT NOT NULL, -- pass|fail|waived
    notes TEXT NOT NULL DEFAULT '',
    evidence_ids_json TEXT NOT NULL DEFAULT '[]',
    checked_by TEXT NOT NULL DEFAULT 'owner',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_delivery_qa_results_order
    ON delivery_qa_results(workspace_id, service_order_id, created_at DESC);

CREATE TABLE IF NOT EXISTS delivery_approvals (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    service_order_id TEXT NOT NULL,
    decision TEXT NOT NULL, -- approved|rejected|revision_requested
    note TEXT NOT NULL DEFAULT '',
    decided_by TEXT NOT NULL DEFAULT 'customer',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_delivery_approvals_order
    ON delivery_approvals(workspace_id, service_order_id, created_at DESC);
