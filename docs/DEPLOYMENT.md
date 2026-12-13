# Deployment

This document describes what the repository genuinely supports today and what
still depends on external infrastructure. It is deliberately conservative: the
project does not claim cloud autoscaling, high availability, a payment provider,
or a PostgreSQL integration that was verified against a live server.

For the $0 managed-cloud staging path (private GitHub repository, Render free
web service, Supabase free PostgreSQL), see
[STAGING_DEPLOYMENT.md](STAGING_DEPLOYMENT.md). That plan is explicitly limited
and **not** a 24/7 hosting promise.

## What runs here

- **Web process** — FastAPI (`backend.main:app`) serves the JSON API and the
  static frontend from `frontend/`.
- **Worker processes** — `python -m backend.worker` claim durable jobs from the
  queue in separate processes. They use SQLite by default and PostgreSQL when
  `AGENTICS_DATABASE_URL` or `--url` is set. They are **not** started
  automatically by the web app. Multiple workers are real only when multiple
  processes run.
- **Database** — SQLite in WAL mode by default. PostgreSQL is selected with
  `AGENTICS_DATABASE_URL` and an installed `requirements-postgres.txt`. SQLite
  remains the local/test backend.
- **Queue** — a durable jobs table in the database (`jobs`, `job_attempts`,
  `job_events`). There is no separate message broker to operate.
- **Billing** — simulated invoices and plan changes only. No payment processor
  is contacted and no card data is stored.
- **Autoscaling** — capacity policies are evaluated and recommendations are
  recorded. The default `none` adapter reports `executed: false`; nothing is
  provisioned automatically.

## Verified versus external

Verified in the repository/test environment:

- 193 pre-existing backend tests plus the Phase 9 suites (database adapter,
  migrations/data preservation, workers/leases/crash recovery, AI failover and
  quotas, auth/cookies/rate limiting/security headers).
- SQLite schema creation, all forward migrations, migration `--check`, down and
  re-apply, and tenant data preservation.
- SQL translation and DDL translation for the PostgreSQL adapter against a fake
  DB-API driver.
- Live local uvicorn smoke checks on SQLite.

**Not verified here** because the environment has no Docker daemon, PostgreSQL
server, reverse proxy or TLS certificates:

- `docker build`, `docker compose up`, and container health checks.
- End-to-end queries against a real PostgreSQL server.
- HTTPS termination, certificate renewal and public DNS.
- Real Ollama or OpenAI-compatible network calls with credentials.

Do not treat these as tested until you run them in your own environment.

## Topology

Single host, production-leaning:

```
            TLS / reverse proxy (Caddy or nginx)
                         |
                      web:8000  (1..N instances)
                         |
                 PostgreSQL  (shared)
                    /          \
             worker-1        worker-2 ...   (separate processes)
```

SQLite is appropriate for one host and a small number of processes. For more
than one web instance, use PostgreSQL so queue claiming, sessions and shared
rate-limit counters are consistent.

## Quick start (local, SQLite)

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # optional; edit for your machine
uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`. The database and migrations are created on first
start. Run a worker in a second terminal:

```bash
.venv/bin/python -m backend.worker --name worker-1 --queues default --poll-seconds 2
```

## Production with PostgreSQL and Docker Compose

Prerequisites: Docker Engine with Compose v2, a host with persistent disk, a DNS
name, and a strong database password supplied through the environment.

1. Copy `.env.example` to `.env` and set at least:
   - `POSTGRES_PASSWORD` (strong, random; not committed)
   - `AGENTICS_CORS_ORIGINS` if a separate frontend origin is used
   - `AGENTICS_DOMAIN` when using the Caddy profile
2. Build and start the stack:

   ```bash
   docker compose up -d --build
   ```

   This starts PostgreSQL, runs the one-shot `migrate` service, then starts the
   web process and two workers. `web` binds to `127.0.0.1:8000` only.
3. For public HTTPS, point DNS at the host and enable the proxy profile:

   ```bash
   AGENTICS_DOMAIN=app.example.com docker compose --profile proxy up -d
   ```

   Caddy obtains and renews certificates. See `deploy/Caddyfile`. An nginx
   example is in `deploy/nginx.conf`.
4. Verify:

   ```bash
   curl -fsS http://127.0.0.1:8000/api/health
   curl -fsS http://127.0.0.1:8000/api/ready | python3 -m json.tool
   ```

   `/api/health` is liveness. `/api/ready` is readiness: it queries the
   database, counts migrations, queue depth and registered workers, and reports
   the rate-limit backend.

### Non-Docker PostgreSQL deployment

```bash
pip install -r requirements-postgres.txt
export AGENTICS_DATABASE_URL='postgresql://agentics:REDACTED@db-host:5432/agentics'
export AGENTICS_ENV=production
export AGENTICS_ALLOW_ANONYMOUS_DEFAULT=false
export AGENTICS_COOKIE_SECURE=true
export AGENTICS_RATE_LIMIT_BACKEND=database
export AGENTICS_LOG_FORMAT=json

# Apply migrations explicitly (back up first; see Backup).
python -m backend.migrate
uvicorn backend.main:app --host 0.0.0.0 --port 8000
python -m backend.worker --name worker-1 --queues default
python -m backend.worker --name worker-2 --queues default
```

Run web and workers under a process supervisor (systemd, Docker, Kubernetes) so
they restart after crashes. Do not start multiple web instances against SQLite.

## Environment reference

| Variable | Default | Purpose |
| --- | --- | --- |
| `AGENTICS_ENV` | `development` | `production`/`prod` enables fail-closed defaults. |
| `AGENTICS_DATABASE_URL` | empty | `postgresql://`/`postgres://` selects PostgreSQL; empty means SQLite. |
| `AGENTICS_DB_PATH` | `./data/agentics.db` | SQLite file (ignored when a PostgreSQL URL is set). |
| `AGENTICS_DATA_DIR` | `./data` | Writable data, backups and worker metadata. |
| `AGENTICS_ALLOW_ANONYMOUS_DEFAULT` | `true` in dev | Forced `false` in production. |
| `AGENTICS_SESSION_COOKIE` | `agentics_session` | HttpOnly session cookie name. |
| `AGENTICS_COOKIE_SECURE` | `true` in production | Send cookies over HTTPS only. |
| `AGENTICS_COOKIE_SAMESITE` | `lax` | `lax`, `strict` or `none` (use `none` only with Secure). |
| `AGENTICS_CORS_ORIGINS` | empty | Comma-separated browser origins; empty = same-origin only. |
| `AGENTICS_TRUST_PROXY_HEADERS` | `true` in production | Trust `X-Forwarded-For`/`X-Real-IP` for client identity. |
| `AGENTICS_HSTS_SECONDS` | `31536000` in production | HSTS max-age; `0` disables. |
| `AGENTICS_LOG_FORMAT` | `text` / `json` in production | Text or one JSON object per line. |
| `AGENTICS_RATE_LIMIT_BACKEND` | `auto` | `memory`, `database` or `auto` (PG→database). |
| `AGENTICS_BACKUP_BEFORE_MIGRATION` | `true` in production | Online SQLite snapshot before pending migrations. |

Provider credentials are never stored in the database. A provider row stores the
*name* of an environment variable (`credential_env`), and the value is read at
call time from the process environment or secret manager.

## Migrations

Migrations live in `backend/db/migrations/` and are applied on application
startup. Forward files are `NNN_*.sql`; reversible files are `NNN_*.down.sql`.
Migration `017_v0.9_production_hardening.sql` adds shared rate-limit counters and
queue/session/backup indexes. Migration `018_v0.10_security_trust.sql` adds the
ten Security, Privacy & Trust Center tables (data assets, retention policies,
privacy requests and history, hash-chained security events, secret registry,
credential access audit, threat map, reports, settings). Both are additive and
do not alter existing rows.

```bash
# Report pending migrations without changing the database.
python -m backend.migrate --check
python -m backend.migrate --check --json

# Apply pending migrations (SQLite: snapshot first when configured).
python -m backend.migrate

# Roll back a single migration (Python 9: 017 is safe and reversible).
python -m backend.migrate --down 017_v0.9_production_hardening.sql

# Phase 10 rollback. Read the .down.sql first: it drops the ten security tables
# (security records, privacy requests, secret references, threat map). Business,
# tenant and user records are preserved.
python -m backend.migrate --down 018_v0.10_security_trust.sql

# Skip the automatic SQLite snapshot (not recommended in production).
python -m backend.migrate --no-backup
```

Always back up before a schema change, especially on PostgreSQL. The CLI does
not run `pg_dump` automatically; run `python -m backend.backup` first.

## Backup and restore

### SQLite

```bash
# Consistent online snapshot via SQLite's backup API.
python -m backend.backup --label scheduled
python -m backend.backup --output-dir /secure/backups --json
```

Restore:

1. Stop the web and worker processes.
2. Copy the chosen `agentics-*.db` snapshot over `AGENTICS_DB_PATH`.
3. Remove stale `agentics.db-wal` and `agentics.db-shm` files next to it.
4. Start the web process first, then workers.

### PostgreSQL

```bash
# Plain SQL dump (pg_dump must be installed; Docker image includes the
# PostgreSQL 15 client, which matches the compose postgres image).
python -m backend.backup --label scheduled
# or directly:
pg_dump --no-owner --no-privileges --file agentics.sql "$AGENTICS_DATABASE_URL"
```

`pg_dump` must be the same major version or newer than the server for reliable
dumps. If you use managed PostgreSQL 16+, install the matching client in the
image or run the dump from a host with that client. The compose password is used
inside a URL; choose a URL-safe password or supply a fully encoded
`AGENTICS_DATABASE_URL`.

Restore into a fresh, empty database:

```bash
createdb -h db-host -U agentics agentics_restore
psql -h db-host -U agentics -d agentics_restore -f agentics.sql
# Point AGENTICS_DATABASE_URL at the restored database and start the app.
```

Verify the restore with `python -m backend.migrate --check` and `/api/ready`
before switching production traffic.

## Disaster recovery

1. Declare the incident and stop write traffic (scale web/workers to zero).
2. Preserve the failed database volume/snapshot for forensics; do not overwrite
   it with the restore target.
3. Restore the most recent backup into a new database or file.
4. Run `python -m backend.migrate --check`; apply pending migrations only after
   confirming the backup is intact.
5. Start one web instance and one worker; verify `/api/ready`, login, queue
   claiming and a test job.
6. Scale workers and web instances back up.
7. Record the recovery point and data loss window (backup schedule determines
   this; no point-in-time recovery is configured here).

Backups on the same disk are not disaster recovery. Copy snapshots off-host and
test restores regularly.

## Workers, scaling and shutdown

- Workers are independent processes. Start more to increase concurrency:
  `python -m backend.worker --name worker-N --queues default`.
- Claiming is atomic. An expired lease is reclaimed by another worker; a worker
  that lost its lease cannot complete the job. Retries use exponential backoff
  and exhausted jobs move to dead-letter.
- `SIGINT`/`SIGTERM` stop the loop after the current job and mark the worker
  offline. Use `--max-jobs N` for bounded runs and `--once` for a single poll
  batch.
- Worker health is visible in `/api/ready` (`workers.total`, `workers.online`)
  and the workers API; there is no separate worker HTTP port.
- Each job carries its own `workspace_id`; handlers never receive an HTTP
  session, so they cannot bypass tenant scoping.

## Reverse proxy and HTTPS

Use `deploy/Caddyfile` with the compose `proxy` profile, or `deploy/nginx.conf`
with your existing nginx/certbot setup. Set `AGENTICS_COOKIE_SECURE=true`,
`AGENTICS_HSTS_SECONDS=31536000`, and `AGENTICS_TRUST_PROXY_HEADERS=true` only
when the app is reachable exclusively through the trusted proxy. Terminate TLS
at the proxy; do not expose uvicorn directly to the internet.

## Security checklist

- [ ] `AGENTICS_ENV=production` (anonymous legacy workspace disabled).
- [ ] Strong database password from a secret manager; file permissions `600`.
- [ ] `AGENTICS_COOKIE_SECURE=true`; HTTPS only.
- [ ] `AGENTICS_CORS_ORIGINS` limited to known origins (or empty).
- [ ] `AGENTICS_RATE_LIMIT_BACKEND=database` for multiple web instances.
- [ ] Proxy passes `X-Forwarded-For`; app trusts it only behind the proxy.
- [ ] Provider credentials supplied by `credential_env`, never committed.
- [ ] Backups copied off-host and restore tested.
- [ ] Logs shipped/retained; watch 5xx, 429 and readiness failures.
- [ ] Firewall: only 80/443 public; database and app ports private.

## Observability

- Every response carries `X-Request-ID`; supply one to correlate logs.
- `AGENTICS_LOG_FORMAT=json` emits one object per request with method, path,
  status, duration, client and request id.
- `/api/health` (liveness) and `/api/ready` (readiness) are the monitoring
  endpoints. A 503 from `/api/ready` means the database or queue checks failed.
- Backup, AI usage, queue dead-letter and worker staleness are recorded in the
  database for the existing monitoring/UI surfaces.

## Estimated infrastructure

These are planning estimates, not quotes, and assume the local-first design with
SQLite or a small PostgreSQL instance:

| Component | Minimum | Comfortable |
| --- | --- | --- |
| Web + 2 workers | 2 vCPU, 2 GB RAM | 2–4 vCPU, 4–8 GB RAM |
| PostgreSQL | 1 vCPU, 1 GB RAM, 10 GB disk | 2 vCPU, 2–4 GB RAM, managed backups |
| Reverse proxy | co-located | co-located or managed LB |
| Ollama (if self-hosted) | CPU-only is slow | GPU with 8–24 GB VRAM |

Rough hosted cost: small VPS $20–60/month, managed PostgreSQL $15–50/month, TLS
via Let's Encrypt free, domain $10–20/year. AI inference is additional and
depends on provider pricing; a mock provider is available at zero cost.

## Remaining external requirements and blockers

- Install and test `requirements-postgres.txt` against a real PostgreSQL server,
  including migrations 001–017 and concurrent worker claims.
- Build the image and run `docker compose` on a host with a Docker daemon;
  verify health checks, restart policies and volume permissions as the non-root
  user.
- Provision DNS, a reverse proxy and TLS; confirm HSTS, secure cookies and
  forwarded client addresses end to end.
- Supply real provider credentials if external AI is required; the mock and
  Ollama adapters remain available.
- Public deployment is intentionally not performed. Owner approval is required
  before exposing the service.
