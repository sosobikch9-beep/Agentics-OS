-- Reverse of 017_v0.9_production_hardening.sql.
-- Safe to run twice. Dropping the rate-limit table intentionally discards only
-- transient counters; no business or tenant data is removed.

DROP INDEX IF EXISTS idx_backups_workspace;
DROP INDEX IF EXISTS idx_sessions_user;
DROP INDEX IF EXISTS idx_jobs_lease;
DROP INDEX IF EXISTS idx_rate_limits_window;
DROP TABLE IF EXISTS rate_limits;
