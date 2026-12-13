-- v0.3: departments, permissions, projects and inter-department communication.

ALTER TABLE tasks ADD COLUMN department_id TEXT;

CREATE TABLE IF NOT EXISTS departments (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    description   TEXT NOT NULL DEFAULT '',
    instructions  TEXT NOT NULL DEFAULT '',
    head_agent_id TEXT,
    agents        TEXT NOT NULL DEFAULT '[]',
    powers        TEXT NOT NULL DEFAULT '[]',
    color         TEXT NOT NULL DEFAULT '#6C8CFF',
    sort_order    INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_permissions (
    agent_id    TEXT NOT NULL,
    action      TEXT NOT NULL,
    allowed     INTEGER NOT NULL DEFAULT 0,
    description TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (agent_id, action)
);

CREATE TABLE IF NOT EXISTS projects (
    id           TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    objective_id TEXT REFERENCES objectives(id) ON DELETE SET NULL,
    title        TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'new',
    owner_agent_id TEXT NOT NULL DEFAULT 'ceo',
    plan_mode    TEXT,
    final_report TEXT,
    report_mode  TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS department_messages (
    id              TEXT PRIMARY KEY,
    workspace_id    TEXT NOT NULL DEFAULT 'default',
    project_id      TEXT REFERENCES projects(id) ON DELETE CASCADE,
    from_agent_id   TEXT NOT NULL DEFAULT 'ceo',
    to_department_id TEXT,
    to_agent_id     TEXT,
    subject         TEXT NOT NULL,
    body            TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    read_at         TEXT
);

CREATE TABLE IF NOT EXISTS department_reports (
    id           TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    project_id   TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    department_id TEXT NOT NULL,
    report       TEXT NOT NULL,
    report_mode  TEXT NOT NULL DEFAULT 'local',
    metrics_json TEXT NOT NULL DEFAULT '{}',
    created_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_department ON tasks(department_id);
CREATE INDEX IF NOT EXISTS idx_projects_workspace ON projects(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_workspace ON department_messages(workspace_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_messages_project ON department_messages(project_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_department_reports_project ON department_reports(project_id, department_id);
