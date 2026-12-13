-- Platform transformation Phases F/H: Business Solution Engine, Outcome Assurance,
-- and Business Intelligence snapshots. Additive only.

CREATE TABLE IF NOT EXISTS business_assessments (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    company_name TEXT NOT NULL,
    industry TEXT NOT NULL DEFAULT '',
    company_size TEXT NOT NULL DEFAULT '',
    goals_json TEXT NOT NULL DEFAULT '[]',
    tools_json TEXT NOT NULL DEFAULT '[]',
    processes_json TEXT NOT NULL DEFAULT '[]',
    pain_points_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    completeness REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'draft', -- draft|diagnosed|architected
    created_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_business_assessments_ws
    ON business_assessments(workspace_id, created_at DESC);

CREATE TABLE IF NOT EXISTS business_problems (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    assessment_id TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    severity TEXT NOT NULL DEFAULT 'medium', -- low|medium|high|critical
    confidence REAL NOT NULL DEFAULT 0,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    diagnosed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_business_problems_assessment
    ON business_problems(workspace_id, assessment_id, category);

CREATE TABLE IF NOT EXISTS solution_recommendations (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    assessment_id TEXT NOT NULL,
    problem_id TEXT,
    solution_type TEXT NOT NULL,
    title TEXT NOT NULL,
    rationale TEXT NOT NULL DEFAULT '',
    template_id TEXT,
    integrations_json TEXT NOT NULL DEFAULT '[]',
    effort TEXT NOT NULL DEFAULT 'medium',
    impact TEXT NOT NULL DEFAULT 'medium',
    requires_approval INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'proposed', -- proposed|accepted|rejected
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_solution_recommendations_assessment
    ON solution_recommendations(workspace_id, assessment_id, created_at DESC);

CREATE TABLE IF NOT EXISTS outcomes (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    service_order_id TEXT,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft', -- draft|pending_checks|verified|failed|waived
    acceptance_criteria_json TEXT NOT NULL DEFAULT '[]',
    verified_by TEXT,
    verified_at TEXT,
    created_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_outcomes_ws
    ON outcomes(workspace_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS outcome_checks (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    outcome_id TEXT NOT NULL,
    criterion TEXT NOT NULL,
    required INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'pending', -- pending|pass|fail|waived
    evidence_ref TEXT NOT NULL DEFAULT '',
    checked_by TEXT,
    created_at TEXT NOT NULL,
    checked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_outcome_checks_outcome
    ON outcome_checks(workspace_id, outcome_id, created_at);

CREATE TABLE IF NOT EXISTS business_metric_snapshots (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    metric TEXT NOT NULL,
    value REAL,
    unit TEXT NOT NULL DEFAULT '',
    period_start TEXT,
    period_end TEXT,
    source TEXT NOT NULL DEFAULT 'derived',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_business_metrics_ws
    ON business_metric_snapshots(workspace_id, metric, created_at DESC);
