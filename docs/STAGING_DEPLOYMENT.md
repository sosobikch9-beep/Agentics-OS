# $0 Managed-Cloud Staging Deployment

This is a **staging** plan, not a production or 24/7 hosting plan. It uses only
free tiers:

- a **private GitHub repository** for source and CI,
- a **Render free web service** for the FastAPI app and static frontend,
- a **Supabase free PostgreSQL** project for the database,
- optional **GitHub Actions scheduled/manual runs** for queue workers.

Nothing in this document has been deployed. No Supabase project, Render account,
GitHub repository or secret was created while preparing it. The commands below
must be run by an operator after approval.

## Honest limits up front

- Render free web services **sleep when idle** and **cold-start** on the next
  request. Staging is therefore intermittently available, not 24/7.
- Render free plan does **not** provide a paid background worker or a persistent
  disk. The web process and worker must be separate processes, and the worker
  needs another host.
- Supabase free projects can **pause after inactivity** and have connection,
  storage and compute limits. Confirm the current limits and backup policy in
  the Supabase dashboard; this repository does not claim them.
- Files written to `/tmp` or the app directory on Render are **lost on restart**.
- The default Ollama model endpoint is unreachable from Render, so AI planning
  and agent chat will fail unless a reachable provider is configured.
- Billing remains **simulated**. No payment processor is contacted.
- The application still auto-applies migrations at startup. Sequence first boot
  and worker runs as described below; do not start several processes that both
  expect to apply the same pending migrations.

## Architecture for $0

```
Browser
   |
   v
Render free web service  ──HTTPS──>  FastAPI (backend.main:app)
   |                                      |
   |                                      +── static frontend
   |
   v
Supabase PostgreSQL  <── read/write ──  GitHub Actions worker run
                                        (manual or scheduled, drains jobs)
```

- One Render web service runs the API and frontend.
- One Supabase PostgreSQL database stores all application state.
- Queue work is drained by short-lived worker processes. A free GitHub Actions
  workflow is the only realistic managed trigger for those processes.
- There is no always-on worker at $0.

## Files prepared

| File | Purpose |
| --- | --- |
| `.gitignore` | Ignores env files, local databases, dumps, backups and secrets. |
| `.env.staging.example` | Sanitized staging environment template. |
| `render.yaml` | Render Blueprint for one free web service (no secrets). |
| `.github/workflows/staging-worker.yml` | Manual worker run; schedule commented out until approved. |
| `backend/verify_staging.py` | Read-only database/driver/migration check. |
| `backend/migrate.py` | Forward migration and one-step rollback CLI. |
| `backend/backup.py` | SQLite or `pg_dump` backup CLI. |
| `docs/STAGING_DEPLOYMENT.md` | This checklist, backup, worker and rollback plan. |

## Prerequisites

1. Accounts for GitHub, Render and Supabase (free tiers).
2. Local PostgreSQL client tools for migrations and backups:
   `pg_dump`, `psql`. These are **not** installed by this repository.
3. A local checkout with the PostgreSQL driver:

   ```bash
   python -m venv .venv
   .venv/bin/pip install -r requirements.txt -r requirements-postgres.txt
   ```

4. The full test suite passing locally before any push (see Verification).

## Deployment checklist

### 1. Verify the repository is clean

- [ ] No `.env`, `.env.staging`, database file, dump or backup is tracked.
- [ ] `git status` shows only intended source and documentation changes.
- [ ] `git check-ignore -v .env data/agentics.db backups/example.sql` confirms
      they are ignored.
- [ ] Create the GitHub repository as **private**.

```bash
git init
git add .
git status                 # inspect before committing
git commit -m "Prepare $0 staging deployment"
git remote add origin https://github.com/OWNER/agentics-os.git
git push -u origin main
```

Never add a database URL, password, service key or dump to Git.

### 2. Create the Supabase database

- [ ] Create a Supabase project and record its region.
- [ ] Open **Project Settings → Database** and copy a connection string.
- [ ] Prefer the **Supavisor session-mode** URL (port `5432`) while the app uses
      psycopg's default server-side prepared statements.
- [ ] Keep the password in a password manager. Do not paste it into a tracked
      file, an issue, a chat or a log.
- [ ] URL-encode special characters in the password.

The staging URL looks like:

```text
postgresql://postgres.PROJECT_REF:PASSWORD@aws-0-REGION.pooler.supabase.com:5432/postgres?sslmode=require&connect_timeout=10
```

Transaction-mode pooling (port `6543`) is not verified with this driver and may
break prepared statements. Confirm the correct string in the dashboard.

### 3. Verify and migrate from a trusted machine

Export the URL only in the current shell:

```bash
export AGENTICS_DATABASE_URL='postgresql://...'
```

Read-only preflight (safe on a new database):

```bash
.venv/bin/python -m backend.verify_staging
```

Expected first run: driver found, connection succeeds, `tables: 0`, all 18
migrations pending. The command exits `3` in that state and never mutates data.

Take a backup before the first migration if the database already has data. A new
Supabase project has no application data, so the first forward migration is the
baseline. For later migrations always back up first:

```bash
mkdir -p backups
pg_dump --no-owner --no-privileges \
  --file "backups/staging-$(date -u +%Y%m%dT%H%M%SZ).sql" \
  "$AGENTICS_DATABASE_URL"
```

Apply all forward migrations:

```bash
.venv/bin/python -m backend.migrate --url "$AGENTICS_DATABASE_URL"
```

Re-check:

```bash
.venv/bin/python -m backend.verify_staging
# exit 0 = ready, exit 3 = pending migrations, exit 1 = connection/driver failure
```

Confirm the schema is complete and no migration is pending:

```bash
.venv/bin/python -m backend.migrate --check --url "$AGENTICS_DATABASE_URL"
```

Do not proceed while `pending:` lists anything.

### 4. Create the Render web service

- [ ] In Render, create a new **Blueprint** from the private repository.
- [ ] Render reads `render.yaml` and creates one free web service.
- [ ] When prompted for `AGENTICS_DATABASE_URL`, paste the Supabase URL.
- [ ] Set `AGENTICS_CORS_ORIGINS` to the final Render URL if the browser client
      is served from a different origin. Same-origin use needs no value.
- [ ] Keep `autoDeploy: false`; deploy manually so a commit cannot surprise
      staging.
- [ ] Do **not** add a persistent disk or a paid worker.

The start command is:

```text
python -m uvicorn backend.main:app --host 0.0.0.0 --port $PORT
```

The health check is `GET /api/health`. Readiness is `GET /api/ready`.

### 5. Verify the first Render boot

- [ ] Build log shows the PostgreSQL driver installing from
      `requirements-postgres.txt`.
- [ ] Startup log does not print the database URL or password.
- [ ] `GET https://YOUR-SERVICE.onrender.com/api/health` returns
      `status: ok`.
- [ ] `GET /api/ready` reports the database as reachable.
- [ ] `GET /api/docs` loads (staging only; keep the repository private).
- [ ] Register a real staging user; anonymous default access is disabled.
- [ ] Treat the public `onrender.com` URL as semi-public: registration is open,
      so use synthetic data and share the URL only with testers.
- [ ] Create a workspace, objective and task; reload to confirm persistence.
- [ ] The first request after idle is slow. That is a cold start, not an error.

### 6. Exercise the worker

Workers do not start automatically. Run one manually from a trusted machine
first:

```bash
AGENTICS_DATABASE_URL='postgresql://...' \
  .venv/bin/python -m backend.worker \
  --name staging-manual-1 --kind worker --max-jobs 5 --once --poll-seconds 1
```

Expected: the worker registers, drains available jobs, marks itself offline and
exits. It never receives HTTP sessions or bypasses workspace permissions.

Then enable the GitHub Actions workflow:

1. Add repository secret `AGENTICS_DATABASE_URL`.
2. Run **Actions → Staging worker (manual) → Run workflow** once.
3. Only after that succeeds and the user approves, uncomment the `schedule`
   block in `.github/workflows/staging-worker.yml`.

## Worker deployment strategy at $0

There is no free always-on worker. Choose one honest option:

| Option | Cost | Behavior |
| --- | --- | --- |
| GitHub Actions manual/scheduled run | $0 within GitHub's free minutes | Starts, drains up to `--max-jobs`, exits. Jobs wait between runs. |
| A home machine / mini-PC | Electricity + hardware | Can poll continuously, but is not managed and dies with the machine. |
| Render free web service | $0 | Cannot host a separate always-on worker. Do not run the worker inside the web process; the app does not support that. |
| Render paid background worker | Paid | Out of scope for this plan. |

GitHub Actions caveats:

- Scheduled workflows are delayed under load and have a minimum interval
  (currently 5 minutes). They are not a real-time queue.
- Private repositories consume free Actions minutes; check the current quota.
- Each run installs dependencies and boots the worker, so short runs are common.
- Keep `concurrency` enabled so two drains do not overlap.
- The workflow deliberately ships with `workflow_dispatch` only. A commented
  `schedule` must not be enabled until operationally approved.
- If the database is paused or unreachable, the run fails; it does not silently
  pretend to work.

## Database migration and backup instructions

### Migrations

- Forward migrations are applied by `backend.migrate` or at application
  startup. Prefer an explicit `backend.migrate` run before deployment.
- `backend.migrate --check` is read-only and exits without creating a database.
- `backend.migrate --down FILE.sql` rolls back exactly one migration that has a
  matching down file. There is no automatic multi-step rollback.
- Never run migrations concurrently from Render, CI and a laptop. Apply them
  once, then start processes that have nothing pending.

Local check against SQLite:

```bash
.venv/bin/python -m backend.migrate --check
```

### Backups

- SQLite: `python -m backend.backup` uses the online backup API.
- PostgreSQL: `python -m backend.backup` or `pg_dump`. `pg_dump` must be
  installed. Render's native Python runtime does **not** include it.
- The in-app endpoint `POST /api/execution/monitoring/backups` will record a
  failed backup on Render when `pg_dump` is absent. Do not rely on it there.
- Supabase free-tier automated backup availability is not assumed. Check the
  dashboard and take your own dumps before risky changes.
- Store dumps outside the repository, encrypted at rest, with access limited to
  operators. Never commit a dump or paste it into an issue.
- Test a restore into a throwaway project before relying on a backup.

Restore sketch (only with explicit approval, never against production data):

```bash
# Fresh, empty database only.
psql "$RESTORE_DATABASE_URL" --file backups/staging-YYYYMMDDTHHMMSSZ.sql
.venv/bin/python -m backend.verify_staging --url "$RESTORE_DATABASE_URL"
```

### Secrets

- Database URL: Render secret env var and GitHub Actions secret only.
- Do not store Supabase `service_role` keys; the app needs only the database URL.
- Rotate the database password if it is ever exposed, then update Render and the
  Actions secret and redeploy.
- Logs are JSON in staging and must never contain the URL or password. Verify
  after the first boot.

## Features that cannot operate reliably on free hosting

| Feature | Free-hosting reality |
| --- | --- |
| 24/7 availability | Not provided. Render sleeps and Supabase may pause. |
| Always-on background workers | No free Render worker. Jobs wait for GitHub Actions or a local machine. |
| Real-time queue processing | Cron runs are delayed and periodic, not immediate. |
| Durable local files | Render has no persistent disk; `/tmp` and workspace exports are lost on restart. |
| In-app PostgreSQL backups | `pg_dump` is absent from the Render runtime; use the local CLI. |
| Large or long jobs | Free CPU/RAM is shared and request timeouts apply. |
| AI planning / chat | No local Ollama on Render; no cloud provider is configured by default. |
| Uploads / customer files | No upload endpoint exists; file storage is not implemented. |
| Billing | Simulated only. |
| High availability / failover | Single free web instance, single free database. |
| Fine-grained database restore | Depends on Supabase's free-tier policy; verify, do not assume. |
| Rate limiting | Works via the PostgreSQL backend, but shared free compute limits still apply. |
| Supabase paused database | Startup and migrations fail until the project is resumed in the Supabase dashboard. |
| Open registration | Anyone with the staging URL can create a workspace. There is no invite gate; keep the URL private and store no real customer data. |

## Rollback plan

### Application rollback

1. In Render, stop automatic deploys before changing code.
2. Use **Rollback** to the previous successful deploy, or redeploy the previous
   known-good commit.
3. Confirm `GET /api/health` and `GET /api/ready`.
4. Roll back the worker workflow by disabling it or pointing it at the previous
   commit.

### Database rollback

1. Stop the web service and disable the worker workflow.
2. Take a fresh backup of the current state if it is reachable.
3. If the change was an additive migration and a matching down file exists:

   ```bash
   .venv/bin/python -m backend.migrate \
     --url "$AGENTICS_DATABASE_URL" \
     --down 018_v0.10_security_trust.sql
   ```

   Repeat one migration at a time, newest first. Review each down file before
   running it; some drops remove data.
4. If the database is damaged, restore the pre-change dump into a fresh
   Supabase project, point Render at the new URL, and verify before re-enabling
   traffic.
5. Record what was rolled back, when, and why. Do not delete the old project
   until the replacement is verified and approval is recorded.

### Emergency stop

- Suspend the Render service in its dashboard.
- Disable the GitHub Actions workflow.
- Rotate the database password if exposure is suspected.
- Preserve logs and a dump for investigation. Never paste secrets into tickets.

## Verification before approval

Run from the repository root:

```bash
.venv/bin/python -m pytest -q
npm run test:frontend
.venv/bin/python -m compileall -q backend tests
```

Also run the targeted staging checks:

```bash
.venv/bin/python -m pytest -q tests/test_staging_postgres_compat.py
.venv/bin/python -m backend.verify_staging --help
```

A real Supabase connection, Render deploy, cold-start behavior, GitHub Actions
run and `pg_dump` restore are **external integration steps** and remain
unverified until an operator performs them after approval.
