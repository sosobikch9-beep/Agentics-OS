-- Phase 9: production hardening (v0.9)
-- Shared rate-limit counters (used when AGENTICS_RATE_LIMIT_BACKEND=database)
-- and indexes for queue lease recovery. Additive and safe on SQLite and
-- PostgreSQL.

CREATE TABLE IF NOT EXISTS rate_limits (
    bucket_key   TEXT    NOT NULL,
    window_start INTEGER NOT NULL,
    count        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (bucket_key, window_start)
);

CREATE INDEX IF NOT EXISTS idx_rate_limits_window
    ON rate_limits(window_start);

CREATE INDEX IF NOT EXISTS idx_jobs_lease
    ON jobs(status, lease_expires_at);

CREATE INDEX IF NOT EXISTS idx_sessions_user
    ON sessions(user_id, expires_at);

CREATE INDEX IF NOT EXISTS idx_backups_workspace
    ON backups(workspace_id, created_at DESC);
