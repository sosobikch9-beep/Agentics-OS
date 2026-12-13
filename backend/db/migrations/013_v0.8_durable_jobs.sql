-- Platform transformation Phase D/E: durable job queue, workers, capacity policies.
-- Additive only.

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    queue TEXT NOT NULL DEFAULT 'default',
    job_type TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending', -- pending|claimed|running|succeeded|failed|dead|cancelled
    priority INTEGER NOT NULL DEFAULT 5, -- lower number is more urgent
    idempotency_key TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    backoff_seconds INTEGER NOT NULL DEFAULT 30,
    run_after TEXT,
    depends_on_json TEXT NOT NULL DEFAULT '[]',
    locked_by TEXT,
    locked_at TEXT,
    lease_expires_at TEXT,
    result_json TEXT,
    last_error TEXT,
    error_class TEXT,
    created_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_claim
    ON jobs(status, queue, priority, run_after, created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_workspace
    ON jobs(workspace_id, status, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_idempotency
    ON jobs(workspace_id, idempotency_key) WHERE idempotency_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS job_attempts (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    worker_id TEXT,
    attempt INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'running', -- running|succeeded|failed
    error_class TEXT,
    error TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    duration_ms INTEGER
);
CREATE INDEX IF NOT EXISTS idx_job_attempts_job
    ON job_attempts(workspace_id, job_id, attempt);

CREATE TABLE IF NOT EXISTS job_events (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_job_events_job
    ON job_events(workspace_id, job_id, created_at DESC);

CREATE TABLE IF NOT EXISTS workers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'worker', -- worker|ai|automation|scheduler|monitor
    status TEXT NOT NULL DEFAULT 'online', -- online|draining|offline
    concurrency_limit INTEGER NOT NULL DEFAULT 4,
    active_jobs INTEGER NOT NULL DEFAULT 0,
    hostname TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL DEFAULT '',
    last_heartbeat_at TEXT,
    registered_by_workspace_id TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_workers_status
    ON workers(status, last_heartbeat_at DESC);

CREATE TABLE IF NOT EXISTS capacity_policies (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    name TEXT NOT NULL,
    queue TEXT NOT NULL DEFAULT 'default',
    min_workers INTEGER NOT NULL DEFAULT 1,
    max_workers INTEGER NOT NULL DEFAULT 4,
    target_queue_depth INTEGER NOT NULL DEFAULT 10,
    scale_up_threshold REAL NOT NULL DEFAULT 0.8,
    scale_down_threshold REAL NOT NULL DEFAULT 0.2,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_capacity_policies_ws
    ON capacity_policies(workspace_id, enabled);

CREATE TABLE IF NOT EXISTS scaling_events (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    policy_id TEXT,
    action TEXT NOT NULL, -- scale_up|scale_down|hold
    reason TEXT NOT NULL DEFAULT '',
    observed_json TEXT NOT NULL DEFAULT '{}',
    adapter TEXT NOT NULL DEFAULT 'none',
    executed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_scaling_events_ws
    ON scaling_events(workspace_id, created_at DESC);
