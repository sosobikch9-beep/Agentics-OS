-- v0.6 Phase 5: automation workflow templates / builder metadata (additive only).
-- Extends the existing workflow execution layer; does not create a second engine.

ALTER TABLE workflow_runs ADD COLUMN template_id TEXT;
ALTER TABLE workflow_runs ADD COLUMN template_version TEXT;
ALTER TABLE workflow_runs ADD COLUMN idempotency_key TEXT;
ALTER TABLE workflow_runs ADD COLUMN config_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE workflow_runs ADD COLUMN paused_at TEXT;
ALTER TABLE workflow_runs ADD COLUMN cancel_requested_at TEXT;

-- Prevent duplicate template executions for the same workspace/template/key.
CREATE UNIQUE INDEX IF NOT EXISTS idx_workflow_runs_template_idempotency
    ON workflow_runs(workspace_id, template_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL AND template_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_workflow_runs_template
    ON workflow_runs(workspace_id, template_id, created_at DESC);

-- Scheduled/due follow-up preparation records. No external sending occurs.
CREATE TABLE IF NOT EXISTS leadflow_follow_up_records (
    id                  TEXT PRIMARY KEY,
    workspace_id        TEXT NOT NULL,
    lead_id             TEXT,
    workflow_run_id     TEXT,
    channel             TEXT NOT NULL DEFAULT 'email',
    status              TEXT NOT NULL DEFAULT 'due', -- due|cancelled|suppressed|completed
    scheduled_for       TEXT,
    reason              TEXT NOT NULL DEFAULT '',
    consent_confirmed   INTEGER NOT NULL DEFAULT 0,
    policy_snapshot_json TEXT NOT NULL DEFAULT '{}',
    message_draft       TEXT NOT NULL DEFAULT '',
    metadata_json       TEXT NOT NULL DEFAULT '{}',
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_leadflow_followups_workspace
    ON leadflow_follow_up_records(workspace_id, status, scheduled_for);
CREATE INDEX IF NOT EXISTS idx_leadflow_followups_lead
    ON leadflow_follow_up_records(workspace_id, lead_id, created_at DESC);
