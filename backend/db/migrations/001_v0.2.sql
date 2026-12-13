-- v0.2: workspace-ready legacy tables and lead generation / CRM.
-- Existing rows keep their data and are assigned to the "default" workspace.

ALTER TABLE objectives  ADD COLUMN workspace_id TEXT NOT NULL DEFAULT 'default';
ALTER TABLE tasks       ADD COLUMN workspace_id TEXT NOT NULL DEFAULT 'default';
ALTER TABLE approvals   ADD COLUMN workspace_id TEXT NOT NULL DEFAULT 'default';
ALTER TABLE activities  ADD COLUMN workspace_id TEXT NOT NULL DEFAULT 'default';
ALTER TABLE memories    ADD COLUMN workspace_id TEXT NOT NULL DEFAULT 'default';

CREATE INDEX IF NOT EXISTS idx_objectives_workspace ON objectives(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_workspace ON tasks(workspace_id, status);
CREATE INDEX IF NOT EXISTS idx_approvals_workspace ON approvals(workspace_id, status);
CREATE INDEX IF NOT EXISTS idx_activities_workspace ON activities(workspace_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_memories_workspace ON memories(workspace_id, created_at DESC);

CREATE TABLE IF NOT EXISTS lead_sources (
    id            TEXT PRIMARY KEY,
    workspace_id  TEXT NOT NULL DEFAULT 'default',
    name          TEXT NOT NULL,
    provider      TEXT NOT NULL,
    query          TEXT NOT NULL DEFAULT '',
    external_id    TEXT,
    url           TEXT,
    retrieved_at  TEXT,
    raw_reference TEXT,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS leads (
    id                 TEXT PRIMARY KEY,
    workspace_id       TEXT NOT NULL DEFAULT 'default',
    name               TEXT NOT NULL,
    legal_name         TEXT,
    domain             TEXT,
    website            TEXT,
    industry           TEXT,
    country            TEXT,
    region             TEXT,
    city               TEXT,
    description        TEXT NOT NULL DEFAULT '',
    source_id          TEXT REFERENCES lead_sources(id) ON DELETE SET NULL,
    source_type        TEXT NOT NULL DEFAULT 'manual',
    source_url         TEXT,
    verification_status TEXT NOT NULL DEFAULT 'unverified',
    verified_at        TEXT,
    contact_email      TEXT,
    contact_phone      TEXT,
    contact_name       TEXT,
    contact_role       TEXT,
    contact_source     TEXT,
    contact_verified   INTEGER NOT NULL DEFAULT 0,
    status             TEXT NOT NULL DEFAULT 'new',
    stage              TEXT NOT NULL DEFAULT 'discovered',
    owner_agent_id     TEXT,
    score              INTEGER,
    score_mode         TEXT,
    notes              TEXT NOT NULL DEFAULT '',
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lead_duplicates (
    id          TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    lead_id     TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    duplicate_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    score       INTEGER NOT NULL,
    reason      TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS enrichment_records (
    id          TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    lead_id     TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    provider    TEXT NOT NULL,
    status      TEXT NOT NULL,
    fields_json TEXT NOT NULL DEFAULT '{}',
    evidence_json TEXT NOT NULL DEFAULT '[]',
    error       TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS qualifications (
    id           TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    lead_id      TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    score        INTEGER NOT NULL,
    mode         TEXT NOT NULL,
    criteria_json TEXT NOT NULL DEFAULT '{}',
    rationale    TEXT NOT NULL DEFAULT '',
    evidence_json TEXT NOT NULL DEFAULT '[]',
    created_by   TEXT NOT NULL DEFAULT 'ceo',
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS campaigns (
    id           TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    name         TEXT NOT NULL,
    goal         TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'draft',
    icp_json     TEXT NOT NULL DEFAULT '{}',
    budget_json  TEXT NOT NULL DEFAULT '{}',
    start_date   TEXT,
    end_date     TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS campaign_leads (
    id           TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    campaign_id  TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    lead_id      TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    stage        TEXT NOT NULL DEFAULT 'targeted',
    created_at   TEXT NOT NULL,
    UNIQUE(campaign_id, lead_id)
);

CREATE TABLE IF NOT EXISTS outreach_drafts (
    id           TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    campaign_id  TEXT REFERENCES campaigns(id) ON DELETE CASCADE,
    lead_id      TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    subject      TEXT NOT NULL DEFAULT '',
    body         TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'draft',
    created_by   TEXT NOT NULL DEFAULT 'copywriter',
    approved_by  TEXT,
    approved_at  TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lead_activities (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    lead_id     TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    type        TEXT NOT NULL,
    message     TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    agent_id    TEXT,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_leads_workspace ON leads(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_leads_domain ON leads(workspace_id, domain);
CREATE INDEX IF NOT EXISTS idx_leads_stage ON leads(workspace_id, stage);
CREATE INDEX IF NOT EXISTS idx_sources_workspace ON lead_sources(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_campaigns_workspace ON campaigns(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_campaign_leads_campaign ON campaign_leads(campaign_id);
CREATE INDEX IF NOT EXISTS idx_drafts_workspace ON outreach_drafts(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_lead_activity_lead ON lead_activities(lead_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_qualifications_lead ON qualifications(lead_id, created_at DESC);
