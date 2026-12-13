-- v0.6 Phase 6: AI customer response system (additive only).
-- Stores workspace-scoped inbound inquiries and local draft responses.
-- No external sending is performed by this schema.

CREATE TABLE IF NOT EXISTS customer_inquiries (
    id                  TEXT PRIMARY KEY,
    workspace_id        TEXT NOT NULL,
    lead_id             TEXT,
    customer_name       TEXT NOT NULL DEFAULT '',
    customer_email      TEXT NOT NULL DEFAULT '',
    customer_phone      TEXT NOT NULL DEFAULT '',
    channel             TEXT NOT NULL DEFAULT 'email',
    subject             TEXT NOT NULL DEFAULT '',
    message             TEXT NOT NULL,
    normalized_message  TEXT NOT NULL DEFAULT '',
    category            TEXT NOT NULL DEFAULT 'general',
    intent              TEXT NOT NULL DEFAULT 'unknown',
    urgency             TEXT NOT NULL DEFAULT 'normal',
    status              TEXT NOT NULL DEFAULT 'new', -- new|drafted|escalated|closed
    duplicate_of_id     TEXT,
    metadata_json       TEXT NOT NULL DEFAULT '{}',
    created_by          TEXT NOT NULL DEFAULT 'owner',
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_customer_inquiries_workspace
    ON customer_inquiries(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_customer_inquiries_status
    ON customer_inquiries(workspace_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_customer_inquiries_lead
    ON customer_inquiries(workspace_id, lead_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_customer_inquiries_duplicate
    ON customer_inquiries(workspace_id, duplicate_of_id);

CREATE TABLE IF NOT EXISTS inquiry_drafts (
    id                      TEXT PRIMARY KEY,
    workspace_id            TEXT NOT NULL,
    inquiry_id              TEXT NOT NULL,
    lead_id                 TEXT,
    suggested_response      TEXT NOT NULL DEFAULT '',
    detected_intent         TEXT NOT NULL DEFAULT 'unknown',
    confidence              REAL NOT NULL DEFAULT 0,
    confidence_label        TEXT NOT NULL DEFAULT 'low',
    supporting_knowledge_json TEXT NOT NULL DEFAULT '[]',
    missing_information_json TEXT NOT NULL DEFAULT '[]',
    escalation_reason       TEXT,
    status                  TEXT NOT NULL DEFAULT 'draft', -- draft|approved|rejected|escalated
    provider                TEXT NOT NULL DEFAULT 'mock',
    model                   TEXT NOT NULL DEFAULT '',
    simulated               INTEGER NOT NULL DEFAULT 1,
    auto_reply_enabled      INTEGER NOT NULL DEFAULT 0,
    external_send_allowed   INTEGER NOT NULL DEFAULT 0,
    sent                    INTEGER NOT NULL DEFAULT 0,
    approved_by             TEXT,
    approved_at             TEXT,
    rejected_reason         TEXT,
    metadata_json           TEXT NOT NULL DEFAULT '{}',
    created_at              TEXT NOT NULL,
    updated_at              TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_inquiry_drafts_workspace
    ON inquiry_drafts(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_inquiry_drafts_inquiry
    ON inquiry_drafts(workspace_id, inquiry_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_inquiry_drafts_status
    ON inquiry_drafts(workspace_id, status, created_at DESC);
