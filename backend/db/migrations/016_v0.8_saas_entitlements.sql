-- Platform transformation Phase I: entitlements and invoice records.
-- Additive only. Billing remains simulated; no card data or real transfers.

ALTER TABLE subscriptions ADD COLUMN trial_ends_at TEXT;
ALTER TABLE subscriptions ADD COLUMN cancel_at_period_end INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS entitlements (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    feature_key TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    limit_value INTEGER NOT NULL DEFAULT -1,
    source_plan TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_entitlements_ws_feature
    ON entitlements(workspace_id, feature_key);

CREATE TABLE IF NOT EXISTS invoices (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    number TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open', -- open|paid|void|simulated
    amount_cents INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'USD',
    period_start TEXT,
    period_end TEXT,
    issued_at TEXT NOT NULL,
    due_at TEXT,
    paid_at TEXT,
    provider TEXT NOT NULL DEFAULT 'simulated',
    provider_ref TEXT,
    simulated INTEGER NOT NULL DEFAULT 1,
    description TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_invoices_ws
    ON invoices(workspace_id, created_at DESC);
