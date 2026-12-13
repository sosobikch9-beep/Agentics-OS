# Agentics OS

A local-first AI company operating system: a CEO agent decomposes an objective into delegated tasks, eight specialist agents produce deliverables, and a human approval gate blocks external actions.

> **Status:** this README documents the original v0.1 local milestone. Later
> phases added authentication, workspace tenancy, durable jobs and workers,
> analytics, monitoring, and a production deployment path. See
> `docs/DEPLOYMENT.md` and `docs/RUNBOOK.md` for current deployment guidance.

Agentics OS v0.1 is a working local application, not a hosted service. It runs on your machine, stores everything in SQLite, and talks only to a local Ollama instance. There are no cloud API keys, paid services, or external integrations.

## What works in v0.1

- FastAPI + SQLite backend with a modular REST API.
- Eight seeded agent definitions: CEO, CTO, COO, CFO, CMO, CRO, Researcher, Copywriter.
- CEO planning with a strict JSON plan from Ollama, plus a clearly labelled deterministic fallback.
- Explicit task execution that only marks a task `completed` after a non-empty model response is stored.
- Human approval gate for external-action wording and manually gated tasks.
- Consolidated objective reports built from stored task records, with a local fallback report.
- Company memory that automatically stores completed task outputs and accepts manual entries.
- Activity audit trail, runtime settings, and Ollama connection status.
- Responsive dark dashboard with Overview, CEO Command Center, Agent Directory, Task Manager, Activity Feed, Approval Center, Company Memory, and Settings.
- Pytest suite using a fake model — no Ollama installation required to run tests.

### Deliberately not included

- Authentication or multi-user accounts.
- External connectors (email, social media, payments, deployment, CRM).
- Cloud model providers or API-key storage.
- Background job queue; task execution waits for the model response.
- File uploads, document ingestion, or vector search.
- Automated backups or production hardening.

Keep the server bound to `127.0.0.1` unless you add authentication and TLS.

## Requirements

- Python 3.10 or newer.
- Ollama is optional for browsing and planning fallback, but required for real AI planning and task execution.
- No API keys are required.

### Termux / Android

Termux does not have prebuilt Android wheels for `pydantic-core`, so Rust is required to compile it from source. This build can take several minutes.

```bash
pkg update
pkg install python rust git
git clone <your-repo-url> Agentics-Os   # or copy the project folder
cd Agentics-Os
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If the build reports a missing compiler, install the Termux build tools:

```bash
pkg install clang make
```

Then retry `pip install -r requirements.txt`. The environment used to build this project was Python 3.14 on Termux with `rust` installed.

### Windows / Linux / macOS

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## Start the application

```bash
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Or use the launcher, which creates `.venv` and installs dependencies on first run:

```bash
# Termux / Linux / macOS
./run.sh

# Windows
run.bat
```

Open:

- Dashboard: <http://127.0.0.1:8000>
- API docs: <http://127.0.0.1:8000/api/docs>
- Health check: <http://127.0.0.1:8000/api/health>

The first startup creates the SQLite schema and seeds agents and default settings.

## Connect Ollama

The default model is `qwen3.5:4b`, as requested for this project. The model tag must exist in your local Ollama installation; if it does not, pull a model you have available and change the model name in Settings.

```bash
# In a separate terminal
ollama serve

# In another terminal
ollama pull qwen3.5:4b
```

Verify Ollama directly:

```bash
curl http://127.0.0.1:11434/api/tags
```

Then open **Settings → Local model connection → Test connection**. The test uses saved settings, so save first.

If Ollama is unavailable:

- Planning falls back to a deterministic plan and records `plan_mode = "heuristic"`.
- Task execution fails honestly with the provider error; it does not fabricate output.
- Reports compile locally from stored records and are labelled as such.

## How to use it

1. Open **CEO Command Center** and create an objective with context and constraints.
2. The CEO plans it into agent-assigned tasks. Review the plan rationale and fallback badge.
3. Open **Task Manager** and execute tasks individually. A task only completes after a real model response is stored.
4. If a task is gated, its action button reads **Request approval**. Clicking it creates the pending approval record and makes no model call; the task moves to `waiting_approval`.
   - Review and decide it in **Approval Center**.
   - **Approve** moves the task back to `pending`; you must still execute it.
   - **Reject** cancels the task.
   - Approval does not publish, send, deploy, or purchase anything. There are no external integrations in v0.1.
5. Generate a consolidated report from the objective workspace. Pending, failed, and cancelled tasks are reported as such.
6. Review stored deliverables and manually added context in **Company Memory**.

### Approval gate

A task is gated when:

- You manually check “Require human approval”, or
- Its title/brief contains external-action wording such as publish, post, send, email, outreach, contact, deploy, launch, purchase, pay, invoice, sign, contract, delete, advertise, spend, or apply.

Tasks in `waiting_approval` never call the model. The gate cannot be disabled in v0.1.

## Project layout

```text
Agentics-Os/
├── backend/
│   ├── main.py                 # FastAPI app factory and static frontend mount
│   ├── config.py               # Environment configuration and .env loader
│   ├── database.py             # SQLite connection/session helpers
│   ├── models.py               # Pydantic request and plan schemas
│   ├── serializers.py          # SQLite rows -> API JSON
│   ├── db/schema.sql           # Tables and indexes
│   ├── agents/
│   │   ├── registry.py         # Definition validation and SQLite upsert
│   │   └── definitions/        # Data-driven agent JSON files
│   ├── api/                    # Modular REST routers
│   └── services/
│       ├── llm.py              # Ollama provider abstraction
│       ├── planner.py          # CEO AI planning + deterministic fallback
│       ├── executor.py         # Approval gate and honest task execution
│       ├── approvals.py        # Human decision workflow
│       ├── reports.py          # Stored-record report compilation
│       ├── activity.py         # Audit logging
│       └── settings.py         # Runtime settings in SQLite
├── frontend/
│   ├── index.html
│   ├── css/                    # Tokens, base, layout, components, views
│   └── js/                     # API client, store, router, views
├── tests/                      # Pytest suite with FakeLLM
├── data/                       # Local SQLite database (gitignored)
├── requirements.txt
├── requirements-dev.txt
├── run.sh
└── run.bat
```

## Configuration

Copy `.env.example` to `.env` only if you need overrides. Real environment variables take precedence.

| Variable | Default | Purpose |
| --- | --- | --- |
| `AGENTICS_COMPANY_NAME` | `Agentics OS` | Initial company name |
| `AGENTICS_HOST` | `127.0.0.1` | Used by launchers |
| `AGENTICS_PORT` | `8000` | Used by launchers |
| `AGENTICS_DATA_DIR` | `./data` | Data directory |
| `AGENTICS_DB_PATH` | `./data/agentics.db` | SQLite database path |
| `AGENTICS_OLLAMA_URL` | `http://127.0.0.1:11434` | Local Ollama endpoint |
| `AGENTICS_OLLAMA_MODEL` | `qwen3.5:4b` | Default model |
| `AGENTICS_REQUEST_TIMEOUT` | `120` | Model request timeout in seconds |

These environment values seed the database; runtime values for provider, model, temperature, token limits, timeout, planning limit, and company name are stored in SQLite and editable in Settings.

Do not put secrets in `.env` for this version — none are required. For the
PostgreSQL staging path, set `AGENTICS_DATABASE_URL` from a secret store and see
[`docs/STAGING_DEPLOYMENT.md`](docs/STAGING_DEPLOYMENT.md). Free staging is
intermittently available and not a 24/7 deployment.

## API overview

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Health and counts |
| GET | `/api/overview` | Dashboard aggregation |
| GET | `/api/agents` | List agents with load stats |
| GET | `/api/agents/{id}` | Agent profile and recent tasks |
| GET, POST | `/api/objectives` | List or create objectives |
| GET | `/api/objectives/{id}` | Objective with tasks |
| POST | `/api/objectives/{id}/plan` | CEO planning |
| POST | `/api/objectives/{id}/report` | Consolidated report |
| GET, POST | `/api/tasks` | List or create tasks |
| GET, PATCH, DELETE | `/api/tasks/{id}` | Task detail, edit, delete |
| POST | `/api/tasks/{id}/execute` | Approval gate + model execution |
| POST | `/api/tasks/{id}/cancel` | Cancel a task |
| GET | `/api/approvals` | List approvals |
| POST | `/api/approvals/{id}/decision` | Approve or reject |
| GET | `/api/activity` | Audit feed with type filter |
| GET, POST | `/api/memory` | List or add company memory |
| DELETE | `/api/memory/{id}` | Delete a memory |
| GET, PUT | `/api/settings` | Read or save runtime settings |
| GET | `/api/llm/status` | Ollama reachability and model status |

## Tests

```bash
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest
```

The suite uses `FakeLLM` and a temporary SQLite database. It covers:

- Agent seeding, health, overview, validation, activity filters, security headers.
- AI planning, invalid JSON fallback, provider failure fallback, and plan conflicts.
- Execution success, empty responses, model errors, and disabled providers.
- Approval gating, duplicate approvals, approval unlock, and rejection cancellation.
- Report honesty for completed, failed, pending, and no-output cases.
- Memory CRUD, search, and category filters.
- Settings persistence, validation, and disabled-provider status.
- Frontend index and all static view assets.

## Troubleshooting

**`pydantic-core` fails to build on Termux**
Install Rust (`pkg install rust`); if the compiler is missing, also install `clang make`. Retry the pip install. Building from source is expected on Android.

**Ollama is unreachable**
Run `ollama serve`, confirm the URL in Settings, and check `curl http://127.0.0.1:11434/api/tags`. On Android, Ollama may need to run on another machine; point the URL at that host only on a trusted network.

**The model is missing**
Pull the exact tag shown in Settings, for example `ollama pull qwen3.5:4b`. Alternatively change the model to an installed tag.

**A task failed instead of completing**
That is intentional when the provider errors or returns an empty response. Open the task drawer to see the stored error, fix the provider, and retry the failed task.

**Port 8000 is busy**
Start on another port: `python -m uvicorn backend.main:app --host 127.0.0.1 --port 8001`.

**Reset local data**
Stop the server, then remove `data/agentics.db` (and any `-wal`/`-shm` files) to recreate a clean database on next startup. This permanently deletes objectives, tasks, approvals, activity, memory, and settings.

## Security notes

- No authentication: keep the default loopback binding.
- No secrets are stored in source; local Ollama needs no key.
- Model output is rendered through an escaping Markdown renderer, not injected as raw HTML.
- External actions are gated, but v0.1 has no external integrations to call.
- Company memory is stored unencrypted in local SQLite. Do not put passwords, API keys, or sensitive customer data in it.
- Review AI output before using it. The system does not verify factual claims.

## Roadmap after v0.1

- Authentication and multi-user permissions.
- Background execution with progress events.
- Opt-in external integrations behind approval and audited credentials.
- Vector or keyword memory retrieval with source provenance.
- Configurable agent roster beyond the eight seeded definitions.
- Export/import and database backups.
