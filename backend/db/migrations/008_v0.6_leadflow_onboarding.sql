-- v0.6 LeadFlow customer onboarding (additive only).
-- Stores workspace-scoped customer/business configuration for the AI LeadFlow
-- service. No raw passwords or provider API credentials are stored here.

CREATE TABLE IF NOT EXISTS leadflow_customer_profiles (
    workspace_id            TEXT PRIMARY KEY,
    business_name           TEXT NOT NULL DEFAULT '',
    website                 TEXT NOT NULL DEFAULT '',
    industry                TEXT NOT NULL DEFAULT '',
    country                 TEXT NOT NULL DEFAULT '',
    service_regions_json    TEXT NOT NULL DEFAULT '[]',
    business_description    TEXT NOT NULL DEFAULT '',
    services_offered_json   TEXT NOT NULL DEFAULT '[]',
    operating_hours_json    TEXT NOT NULL DEFAULT '{}',
    public_contact_channels_json TEXT NOT NULL DEFAULT '[]',
    communication_json      TEXT NOT NULL DEFAULT '{}',
    qualification_json      TEXT NOT NULL DEFAULT '{}',
    follow_up_json          TEXT NOT NULL DEFAULT '{}',
    autonomy_json           TEXT NOT NULL DEFAULT '{}',
    onboarding_status       TEXT NOT NULL DEFAULT 'draft',
    completed_at            TEXT,
    created_at              TEXT NOT NULL,
    updated_at              TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS leadflow_knowledge_items (
    id              TEXT PRIMARY KEY,
    workspace_id    TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'faq',
    title           TEXT NOT NULL,
    content         TEXT NOT NULL DEFAULT '',
    metadata_json   TEXT NOT NULL DEFAULT '{}',
    approved        INTEGER NOT NULL DEFAULT 1,
    created_by      TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_leadflow_knowledge_workspace
    ON leadflow_knowledge_items(workspace_id, kind, updated_at DESC);
