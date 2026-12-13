# Agentics OS — Autonomous Execution Layer Integration Plan

## Status
- **This document is the architectural integration plan requested before implementation.**
- It is grounded in the existing v0.4 codebase (FastAPI + SQLite + vanilla JS SPA, multi-tenant workspaces, existing planner/executor/approvals/orchestrator/departments).

## Existing systems to preserve and integrate (no duplicate orchestration)
- **Planning/execution:** `backend/services/planner.py` creates objective tasks; `backend/services/executor.py` executes a task via `LLMProvider`, stores real output, marks failed honestly, enforces approval gate.
- **Approvals:** `backend/services/approvals.py` + `approvals` table + routes; external actions already gated.
- **Executive orchestration:** `backend/services/orchestrator.py` delegates objectives to departments/projects/messages, runs project tasks through executor, reviews reports. This becomes a workflow strategy inside the unified engine, not a parallel system.
- **Departments/agents:** data-driven registries (`backend/agents/*`), task history, reports, messages.
- **SaaS/workspace isolation:** `workspace_id` on data, `tenancy.require_permission`, roles, subscriptions/usage, settings.
- **LLM abstraction:** `backend/services/llm.py` (`LLMProvider`, `OllamaProvider`, `MockLLMProvider`, disabled).
- **Frontend:** hash router + JS views; existing CEO/Executive/Tasks/Approvals/Settings views.

## Unified execution layer (target architecture)

### 1. Autonomy Policy (workspace-scoped)
- Table: `autonomy_policies` (one active policy per workspace).
- Levels:
  - `read_only` — no mutating tool actions; planning/drafts only.
  - `draft_recommend` — generate drafts/recommendations; no external side effects.
  - `execute_reversible` — allow low-risk reversible tool actions (local files/DB records) when permitted.
  - `execute_approved_workflows` — allow workflow steps marked safe/reversible or explicitly approved; high-impact still requires owner authorization.
- Policy fields: allowed tool categories, require_approval_for (external_send, deploy, financial, contract, destructive, account_change), max_auto_retries, model routing preferences, enabled.
- Enforcement points: tool registry execution, workflow engine step dispatch, executor preflight, approval creation.

### 2. Execution Tool Registry
- Tables: `tool_definitions` (catalog), `tool_integrations` (workspace config/secrets refs), `tool_executions` (audit log).
- Each tool has: name, category, schema (JSON), risk level, reversibility, permission, autonomy minimum, handler, validation.
- Built-in safe handlers (initial, real): `workspace.note.create`, `workspace.record.create`, `file.write_workspace` (sandboxed to workspace export dir), `file.read_workspace`, `http.request` (explicit URL/method allowlist by policy; no silent bypass), `email.draft` (draft record only), `crm.lead.upsert` (uses existing lead service), `report.generate` (uses existing report path).
- Disallowed/fake-by-default: real email sending, deployments, financial transfers, account ownership changes, destructive ops unless explicitly configured + authorized + policy allows.
- Every execution logs input/output summary/status/error/duration/actor/workspace.

### 3. Workflow Orchestration Engine (unifies existing orchestrator)
- Tables: `workflows`, `workflow_runs`, `workflow_steps`, `execution_events`, `alerts`.
- Workflow types: `objective_delegation` (existing), `service_delivery`, `support_case`, `software_factory`, `custom`.
- Engine responsibilities: create run, materialize steps (from planner/orchestrator/service templates), schedule ready steps, enforce dependencies, call tool/agent handlers, record step results, retry recoverable failures (bounded), escalate/alert unresolved failures, mark run state honestly.
- Existing `orchestrator.delegate_objective/run_project/review_project` remain as adapters/strategies invoked by engine; existing task execution remains the agent-work primitive.
- No "success" without stored result evidence.

### 4. Autonomous Software Factory
- Implement as workflow templates + specialist agents (existing CTO/COO + new/extended definitions): requirements_analyst, architect, developer, code_reviewer, qa_tester, deployment, monitoring.
- Initial real capability: generate project plans/specs/code drafts/files in sandboxed workspace dir, run tests via allowed local command tool (policy-gated), record results.
- Deployment/monitoring integrations are adapters with explicit config; unconfigured = honest "not configured" state.

### 5. Autonomous Service Delivery
- Tables: `service_orders`, `service_projects`, `service_deliverables`, `service_events`.
- Workflow: order intake -> requirement summary -> delivery project -> tasks/workflow steps -> QA/review -> package deliverable -> status updates.
- Delivery status only advances on stored deliverable/test evidence.

### 6. Autonomous Customer Support
- Tables: `support_tickets`, `support_messages`.
- Agent flow: classify -> search authorized knowledge (memories/docs/leads/project records) -> draft/respond (draft by default) -> create/escalate ticket.
- No invented answers presented as verified facts; cite stored source records.

### 7. Self-Monitoring
- Tables: `execution_events`, `alerts`, `health_checks`.
- Monitor: workflow step failures, provider failures, tool failures, stuck runs, approval backlog, resource/usage counters.
- Retry policy: bounded exponential/backoff metadata; no infinite loops.
- Alerts surfaced in dashboard and activity feed; failed tasks never reported as success.

### 8. Model & Provider Architecture
- Extend `LLMProvider` with capability/cost/latency metadata and provider id.
- Providers: `ollama` (local), `mock` (dev), `disabled`, `openai_compatible` (cloud adapter; requires API key/base URL/model; fails honestly when missing).
- Routing policy: selects provider by task kind/complexity/policy/availability; records chosen provider in execution audit.
- No assumption of unlimited free usage; usage metering hooks into existing subscription usage.

### 9. Execution Dashboard
- New "Execution" view: active workflows/runs, step timeline, tool executions, failed/escalated items, alerts, autonomy policy, integrations, resource usage.
- Reuse existing approvals/tasks/activity views; add links, not duplicate pages.

### 10. Security/compatibility rules
- Workspace isolation on every new table/query.
- Permission checks + autonomy checks + approval checks before side effects.
- Audit log for every tool/workflow action.
- Secrets/config via env/settings; never stored in source.
- Android Termux/Windows compatible: pure Python/SQLite, no Docker requirement; sandbox paths under data dir.

## Incremental implementation order
1. **Foundation (this change set):** migration, autonomy policy service/API, tool registry + audit + safe built-ins, workflow/run/step/event models + engine skeleton, provider routing config, execution/monitoring APIs, tests.
2. **Integrate engine with existing orchestrator:** objective delegation/run/review become workflow runs with step events.
3. **Service delivery + support models/APIs/UI:** real records/statuses, no fake delivery.
4. **Software factory workflow templates:** sandboxed file generation/test runs; deployment adapters behind explicit config.
5. **Dashboard execution UI:** workflows, tools, alerts, policies.
6. **Hardening:** retries/backoff, health checks, backup hooks, more tests.

## Non-fake guarantees
- Tool execution returns stored result/error; no success without handler result.
- Workflow step/run states are persisted transitions.
- External/high-impact actions require policy + permission + approval/config.
- Unconfigured integrations/providers return explicit "not configured/unavailable" errors.

## v0.5 Implementation status (this change set)

Implemented and wired into the running app:

- `005_v0.5_execution_layer.sql` + `006_v0.5_monitoring.sql`: additive migrations, applied through the existing `schema_migrations` mechanism.
- Workspace autonomy policy service/API: strict defaults (`draft_recommend`), explicit high-impact approval flags, bounded auto retries.
- Tool registry/API: 7 real tools (workspace memory, sandboxed file read/write, CRM lead upsert, outreach draft, email draft artifact, allowlisted HTTP request). Every invocation is policy-checked and audited in `tool_executions`; denials/failures are stored honestly. Email and outreach are draft-only; HTTP requires an active allowlisted integration and approval.
- Unified workflow engine/API: wraps existing `planner`/`executor`/`orchestrator` for objective workflows; tool calls become workflow runs. Steps, events, alerts, retries and final statuses are persisted; failures are never reported as success.
- Service delivery records: orders can be started into a real objective workflow using existing project/task machinery. Order status advances to `qa` only when the workflow actually completes; failure becomes `blocked`; `delivered` requires explicit status transition with real evidence.
- Support tickets: classification fields, real LLM-generated support answer drafts from authorized workspace memories, stored in ticket metadata. Drafts never auto-resolve or send messages.
- Provider architecture: Ollama, mock, disabled, conservative auto routing and an OpenAI-compatible cloud adapter that fails honestly when base URL/model/API key env var are missing.
- Self-monitoring: real database integrity/execution health checks and real SQLite online backups, with stored history and failure alerts.
- Dashboard: new “Execution” navigation/view with workflows, tool audit, alerts, registry, service orders, support tickets, health checks, backups and policy controls. Works without Ollama by showing explicit provider/tool failures.
- Tests: targeted execution-layer tests plus full suite. Full suite result after these changes: **97 passed**.

Deliberately not faked / still bounded:

- No real email sending, social posting, financial transfer, contract signing, account ownership change, destructive operation, deployment, or public lead discovery is performed by this layer. These require explicit integrations/approvals and some are intentionally unavailable.
- "Isolated code execution" is not claimed: no container/VM runner is bundled. The current safe tool set uses sandbox paths and audited subprocess-free handlers. A truly isolated runner/deployment adapters need operator-configured infrastructure.
- Automated recovery from backups is not automatically executed; backups are real and recorded, restore remains a deliberate operator action.
