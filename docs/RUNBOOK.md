# Operations runbook

Day-2 procedures for a deployed Agentics OS instance. See `DEPLOYMENT.md` for
topology, configuration and backup details.

## Deploy

```bash
# On the host, from the repository checkout.
docker compose pull           # if images are prebuilt
docker compose up -d --build  # build, migrate, start web + workers
docker compose ps
docker compose logs --tail=100 migrate web worker-1 worker-2
curl -fsS http://127.0.0.1:8000/api/ready | python3 -m json.tool
```

The `migrate` service runs before web/workers. A failed migration leaves web and
workers stopped, which is the safe outcome.

## Free staging ($0)

Free staging uses Render + Supabase instead of compose. It is not 24/7. See
`STAGING_DEPLOYMENT.md` for the full checklist. Minimal checks:

```bash
export AGENTICS_DATABASE_URL='postgresql://...'
python -m backend.verify_staging        # read-only; exit 0 = ready
python -m backend.migrate --check --url "$AGENTICS_DATABASE_URL"
python -m backend.worker --name staging-1 --max-jobs 5 --once
```

If Render or Supabase is asleep or paused, the check fails instead of pretending
the service is available. Workers are short-lived GitHub Actions runs or a local
process; there is no free always-on worker.

## Health checks

- Liveness: `GET /api/health` → `status: ok`.
- Readiness: `GET /api/ready` → `status: ready`, database ok, migrations present,
  queue counts, online workers, rate-limit backend.
- Workers: `workers.online` in readiness, or the workers API. Stale heartbeats
  are reported, not hidden.
- Queue: `queue.pending`, `queue.active`, `queue.dead`. Investigate a growing
  `dead` count through the dead-letter listing and job events.

## Scale workers

```bash
docker compose up -d --scale worker-1=2   # name collisions? use distinct services
# or run additional processes with unique names:
python -m backend.worker --name worker-3 --queues default
```

Use distinct worker names. Workers may share all queues or be restricted with
`--workspace` for isolation. Stop a worker with `SIGTERM`; it finishes the
current job and marks itself offline.

## Roll back an application change

1. Pin the previous image tag (do not rebuild in place):
   ```bash
   docker compose down
   # edit compose/.env to the previous image tag
   docker compose up -d
   ```
2. If a schema migration must be reverted, back up first, then:
   ```bash
   python -m backend.migrate --down 018_v0.10_security_trust.sql
   ```
   Migration `018` drops only the Phase 10 security, privacy, threat and secret
   reference tables; business, tenant and user data are preserved. Downgrading
   also destroys the Phase 10 audit chain and privacy request history, so export
   any records you still need first. For any future migration, read its
   `.down.sql` before running it.
3. Verify `/api/ready`, login, and one queue job before restoring traffic.

## Database maintenance

```bash
# SQLite snapshot
python -m backend.backup --label pre-change

# PostgreSQL dump
python -m backend.backup --label pre-change
python -m backend.migrate --check
python -m backend.migrate
```

Run migrations during a maintenance window when possible. The application also
applies pending migrations at startup; the explicit CLI gives you a backup point
and a dry run.

## Restore drills

- SQLite: stop writers, replace the database file with a snapshot, remove
  `-wal`/`-shm`, start web then workers.
- PostgreSQL: restore the dump into a new database, point a staging instance at
  it, run `migrate --check`, verify readiness and a test job, then switch over.
- Record how long the drill took and the newest recoverable timestamp. A backup
  that has never been restored is unverified.

## Incident: queue backlog or duplicate work

- Check `/api/ready` queue counts and worker online count.
- Confirm workers run the same code version and database URL.
- Look for expired leases (`lease_expired` events). Another worker should
  reclaim the job; a worker that lost its lease cannot complete it.
- Inspect dead-letter jobs and their `error_class`; job retries use exponential
  backoff (`--lease-seconds`, `backoff_seconds`, `max_attempts`).
- Never edit `jobs` rows manually while workers run.

## Incident: auth or rate-limit failures

- 429 from `/api/auth/*` is expected after `AGENTICS_AUTH_RATE_LIMIT_PER_MINUTE`
  attempts per client per minute. Check proxy `X-Forwarded-For` handling.
- Multiple web instances must use `AGENTICS_RATE_LIMIT_BACKEND=database`.
- Cookie login requires HTTPS and `AGENTICS_COOKIE_SECURE=true`; a cookie set
  over HTTP will not be replayed by browsers.
- Production disables anonymous access by design; use bearer tokens or log in.

## Incident: database unavailable

- Web returns 503 from `/api/ready`; workers log connection errors and retry.
- Confirm the database host/port, credentials and disk space.
- Do not delete the data volume. Restore from backup into a new volume or
  database and repoint the environment.
- After recovery, run `migrate --check` and verify queue state before scaling
  workers back up.

## Secrets

- Keep production secrets in an untracked `.env` with `chmod 600`, or in a
  platform secret manager injected as environment variables.
- Rotate the database password and provider credentials by updating the secret
  and restarting affected services.
- Provider values are read at call time from `credential_env`; they are never
  stored in the database or returned by the API.
