# Agentics OS — Platform Transformation (Phases A–K)

This document records the audit of the existing project and the dependency-aware
implementation plan for the distributed, multi-tenant platform transformation.
It is additive: every existing Phase 1–8 capability is preserved.

## Phase A — Repository audit

### What exists today

| Area | Location | Notes |
| --- | --- | --- |
| API app factory | `backend/main.py` | FastAPI, routers under `/api`, static SPA at `/`. |
| Persistence | `backend/database.py` | SQLite only, WAL mode, numbered SQL migrations, `init()` idempotent. |
| Tenancy | `backend/tenancy.py`, `backend/services/workspaces.py` | Workspace-scoped tables, role permission matrix, owner/admin/member/viewer. |
| Auth | `backend/services/auth.py`, `routes_auth.py` | Session tokens, workspace switching, password hashing. |
| SaaS | `services/subscriptions.py`, `billing.py`, `routes_billing.py` | Plans, usage counters/events, simulated billing only. |
| AI | `services/llm.py` | Ollama, OpenAI-compatible, mock providers; single configured provider. |
| Execution | `services/execution_engine.py`, `delivery_support.py` | Workflow runs, alerts, service orders, QA, evidence, approvals. |
| Command Center | `services/command_center.py`, `routes_overview.py`, `routes_command_center.py` | Real workspace bookings, 10 metrics, trends, activity, search. |
| Frontend | `frontend/js`, `frontend/css` | Vanilla ES modules, hash router, premium Phase 8 layer. |
| Tests | `tests/` | 192 backend tests, 29 frontend Node tests, 16 migrations (platform test files added in Phase K). |

### Reusable components

- Workspace scoping helpers (`get_workspace_id`, `require_permission`, `ws_clause`).
- Permission seeding and role matrix (`ROLE_PERMISSIONS`), additive by design.
- Activity logging (`services/activity.py`) and alert creation (`execution_engine.create_alert`).
- Simulated billing provider abstraction and usage metering.
- Existing AI provider interface (`services/llm.py`) and mock provider.
- Phase 7 delivery/QA/evidence/approval gates.
- Phase 8 Command Center aggregation, charts and navigation metadata.
- Existing SVG icon system and premium stylesheet.

### Weaknesses and risks found

1. **No durable queue.** Long AI work would block request threads; no retries,
   dead-letter queue, idempotency or dependency tracking.
2. **Single AI provider selection.** `select_provider_for_task` picks one
   provider; no server registry, capacity, health, failover or load balancing.
3. **No provider profit/cost guard.** Cloud usage is unbounded by subscription.
4. **No worker registry.** Background processing cannot be observed or scaled.
5. **No business discovery layer.** Automation is not preceded by a structured
   problem diagnosis.
6. **Billing has plans/usage but no entitlement snapshots or invoice records.**
7. **SQLite only.** Fine for local development; production requires a shared
   database and shared object storage (not provided by this change).
8. **Anonymous default access is on by default.** Must be disabled in production.
9. **No rate limiting.** Auth endpoints rely on external protection today.
10. **Integration records exist but no health/credential reference discipline
    or data-trust view.**

### Security invariants preserved

- Every new tenant table carries `workspace_id` and every service filters on it.
- Workers process only the job payload they lease; they never receive a session
  that bypasses workspace permissions.
- Provider credentials are **references** (`credential_env`) only. Secret values
  are read from the environment at call time and never stored or returned.
- No real payment, outreach, message delivery or infrastructure provisioning is
  performed. Billing stays simulated unless a real provider is implemented.
- Existing delivery gates remain authoritative: no automatic "delivered" mark.

## Phases and delivery order

| Phase | Scope | Additive artifacts |
| --- | --- | --- |
| B | Provider abstraction + multi-server registry | `012`, `services/providers.py`, `services/ai_servers.py` |
| C | Intelligent routing + load balancing | `services/ai_router.py` |
| D | Durable queue + distributed workers | `013`, `services/jobs.py`, `services/workers.py`, `backend/worker.py` |
| E | Failover, reliability, capacity | `services/capacity.py`, `services/reliability.py` |
| F | Business Solution Engine | `014`, `services/business_engine.py` |
| G | Integration Intelligence + Data Trust | `015`, `services/integrations.py`, `services/data_trust.py` |
| H | Outcome Assurance + Business Intelligence | `014`, `services/outcomes.py`, `services/business_intelligence.py` |
| I | Entitlements, invoices, usage | `016`, `services/entitlements.py`, `services/invoices.py` |
| J | Cloud deployment + production security | `Dockerfile`, `docker-compose.yml`, `docs/DEPLOYMENT.md`, `services/rate_limit.py`, readiness checks |
| K | Command Center integration + verification | `command_center.py`, new views, tests |

## Explicit non-goals / external dependencies

- A production PostgreSQL adapter is **not** implemented. The SQLite layer is
  preserved; the deployment guide documents the required adapter work and a
  shared database requirement for multiple app instances.
- Autoscaling never provisions resources. It evaluates policies and records a
  recommendation; a connected infrastructure adapter is required to act on it.
- Real payment processing, real outreach delivery, real customer messaging and
  real cloud provisioning remain disabled until authorized credentials and
  human oversight are configured.
- No claim of 24/7 availability is made; that requires deployed, monitored
  infrastructure.

## Verification performed (Phase K)

- `compileall backend tests` — all Python modules compile.
- `node --check` over every `frontend/js/**/*.js` file — all pass.
- Backend suite: **192 passed** (`AGENTICS_RATE_LIMIT_ENABLED=false` via
  `tests/conftest.py`).
- Frontend suite: **29 passed** (`node --test tests/frontend/*.test.mjs`).
- Fresh SQLite database: 16 migrations applied, 77 tables, all new GET routes
  return 200.
- Live `uvicorn` boot check: `/api/health`, `/api/ready`,
  `/api/platform/overview`, `/api/jobs/stats` and `/api/billing/entitlements`
  return 200 against a freshly registered workspace.
- New test files: `tests/test_platform_adi.py`,
  `tests/test_platform_jobs.py`, `tests/test_platform_business.py`,
  `tests/test_platform_integrations.py`, `tests/test_platform_outcomes.py`,
  `tests/test_platform_billing_ops.py`,
  `tests/frontend/platform_transformation.test.mjs`.
