-- v0.5 continuation: delivery linkage and self-monitoring records.
-- Additive only.

ALTER TABLE service_orders ADD COLUMN objective_id TEXT;

CREATE TABLE IF NOT EXISTS health_checks (
    id           TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    check_type   TEXT NOT NULL,
    status       TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    checked_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS backups (
    id           TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    file_path    TEXT NOT NULL,
    size_bytes   INTEGER NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'completed',
    error        TEXT,
    created_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_health_workspace ON health_checks(workspace_id, checked_at DESC);
CREATE INDEX IF NOT EXISTS idx_backups_workspace ON backups(workspace_id, created_at DESC);
