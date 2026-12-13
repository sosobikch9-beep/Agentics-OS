-- v0.2 cleanup: remove tables created only by an abandoned development draft.
-- They were never part of the shipped v0.1 schema or the canonical v0.2
-- migration (001_v0.2.sql), and contain no user data in upgrades from v0.1.
-- Keeping the cleanup idempotent makes the upgrade safe to re-run.

DROP TABLE IF EXISTS lead_events;
DROP TABLE IF EXISTS lead_notes;
DROP TABLE IF EXISTS lead_tags;
DROP TABLE IF EXISTS lead_identities;
DROP TABLE IF EXISTS campaign_steps;
