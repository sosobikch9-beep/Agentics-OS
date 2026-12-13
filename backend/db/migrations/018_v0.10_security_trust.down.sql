-- Reverse Phase 10 (v0.10). Drops only tables created by migration 018.
-- Existing Phase 1-9 tables and data are never touched.

DROP TABLE IF EXISTS security_settings;
DROP TABLE IF EXISTS security_reports;
DROP TABLE IF EXISTS security_threats;
DROP TABLE IF EXISTS credential_access_events;
DROP TABLE IF EXISTS secret_registry;
DROP TABLE IF EXISTS security_events;
DROP TABLE IF EXISTS privacy_request_events;
DROP TABLE IF EXISTS privacy_requests;
DROP TABLE IF EXISTS retention_policies;
DROP TABLE IF EXISTS data_assets;
