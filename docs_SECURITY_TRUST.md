# Agentics OS — Security, Privacy & Trust Center (Phase 10)

This document records the Phase 10 audit, the controls that already existed, the
new implementation, its verification and its limits. It is additive: no Phase
1–9 feature was rebuilt or weakened, and no public deployment was performed.

## Scope and non-claims

- Every result below comes from local automated tests and a local smoke run.
- **No penetration test, external security review or certification was
  performed.** The API and UI state this explicitly.
- No security score is calculated or displayed. Counts are read from stored
  records; the threat map keeps a starting risk rating and a separate test
  status.
- Untested surfaces are labelled `not_tested`; partial automated coverage is
  labelled `partial`. Automated coverage is never reported as a passed
  penetration test.
- No payment service, malware scanner, object store, WAF, managed PostgreSQL,
  TLS terminator or SIEM was purchased or configured.

## Stage 1 — Audit of existing controls

| Classification | Controls found before Phase 10 |
| --- | --- |
| Implemented and tested | PBKDF2-HMAC-SHA256 password hashing; hashed bearer tokens; workspace-scoped tables and queries; server-side role permission matrix; parameterised SQL; HTML escaping in views; security headers; per-IP auth rate limiting; simulated billing that rejects card fields; integration/provider credentials referenced by environment-variable name. |
| Implemented but unverified locally | HttpOnly/SameSite cookie session behaviour in real browsers; CORS behind a real reverse proxy; shared database rate limiting on a real PostgreSQL server; worker process/host isolation; backup encryption and off-site storage; TLS/HSTS configuration. |
| Missing (implemented in Phase 10) | Hash-chained security event log; session listing and revocation API/UI; data inventory and classification; retention policies and secure deletion; customer export and deletion requests with history; legal holds; backup expiry planning; secret registry, rotation reminders and exposure detection; environment validation; credential access audit; workspace threat map; security reports; premium `/security` route. |
| Needs external infrastructure | Real PostgreSQL server verification; HTTPS/reverse proxy/WAF; malware scanning for uploads; object storage with signed URLs; email ownership verification and password reset; MFA; payment-provider tokenisation and PCI scope; SIEM/log shipping; disk/KMS encryption; independent penetration test. |

### Reused, not duplicated

- `tenancy.get_workspace_id` / `require_permission` for every security route,
  plus a new `require_authenticated_permission` so the trust center is never
  reachable anonymously, even when development anonymous mode is on.
- The existing `ROLES` / `ROLE_PERMISSIONS` matrix in `services/workspaces.py`;
  Phase 10 adds permissions and a read-only `client` role.
- Existing auth, session, workspace, job/worker, integration, provider and
  billing services. Credential auditing hooks were added to the existing call
  paths instead of creating parallel ones.
- Existing migration runner, backup CLI, security-header middleware, rate
  limiter, Activity feed and premium UI shell.

## Stage 2 — Access control and sessions

- Roles: `owner`, `admin`, `member`, `viewer`, `client`. Security read,
  privacy, secret, threat and report permissions are explicit and checked on
  the server.
- The `client` role is read-only and denied security administration, secrets,
  member management, leads and worker registration. `viewer` can read platform
  infrastructure but cannot register or change workers.
- Security routes require a real authenticated session. Anonymous development
  mode does **not** grant access to `/api/security/*` or `/api/auth/sessions`.
- Session endpoints: `GET /api/auth/sessions`,
  `POST /api/auth/sessions/revoke-others`,
  `POST /api/auth/sessions/{id}/revoke`. Tokens and token hashes are never
  returned.
- Changing a password revokes every other session and keeps the current one.
  Logout revokes the current session.
- Registration, login success/failure, logout, password change and workspace
  membership changes append hash-chained security events with IP and
  user-agent where available.
- Tests cover cross-workspace access (records are invisible and return 404 by
  id), role denial (403), anonymous denial (401), session revocation and
  privilege escalation attempts.

## Stage 3 — Data classification, privacy and retention

- Data assets use four classifications: `public`, `internal`, `confidential`,
  `restricted`. Seeded inventory covers leads, inquiries, drafts, orders,
  tickets, accounts, activity, billing, security logs, credential access and
  privacy history.
- Privacy frameworks are configurable labels: GDPR, UK GDPR, CCPA and PIPEDA.
  The software does **not** determine legal applicability and says so in the UI.
- Privacy requests support export, deletion and rectification, with an
  append-only event history. Requests are scoped by workspace and subject
  email.
- Export strips password hashes, token hashes and credential columns. It only
  returns records for the requesting workspace.
- Deletion is explicit, recorded, and blocked by a legal hold. Audit/security
  event tables are never deletion targets.
- Retention is a whitelist of operational tables. Audit, security, privacy and
  credential tables are intentionally excluded. Execution defaults to dry-run;
  `anonymize` is limited to leads.
- A card-number/CVV scan rejects privacy notes that appear to contain payment
  card data (HTTP 409). Card numbers and CVVs are never stored by the product.
- Backup expiry computes candidates from stored backup records and external
  file paths but does not delete files by default.

## Stage 4 — Secrets and credential hygiene

- The registry stores only a name, an environment-variable reference, kind,
  rotation interval and status. **Values are never stored, returned or logged.**
- Status is masked (`••••••••`) and reports only whether the referenced value is
  currently configured.
- Rotation marks the record and records an event; it does not rotate an
  external provider key automatically.
- Exposure detection scans workspace-owned stored text for the configured value
  and returns match counts and source locations only, never the value.
- Environment validation checks required references and returns
  `values_returned: false`.
- Credential access is audited when AI chat, provider health checks and
  integration health probes use a credential, with actor/context/outcome.
- No homemade vault is implemented. A real secret manager is external
  infrastructure.

## Stage 5 — Threat map

Thirteen components are tracked: login, registration, contact form, file
upload, admin panel, client portal, API, database, AI providers, workers,
integration callbacks, billing and customer file storage.

Initial ratings requested by the brief are preserved: login **High**, contact
form **High**, file upload **Medium**, admin panel **High**. Each component has
a starting risk, implemented controls, known gaps, an honest test status and
remediation state. There is no inbound webhook or public file-upload/contact
surface in this build, so those are marked `not_tested` rather than claimed as
protected.

## Stage 6 — Premium `/security` route

`frontend/js/views/security.js` renders ten sections from real API data:

1. Posture overview (counts and live hash-chain result)
2. Access & sessions
3. Secret references and credential access audit
4. Privacy requests
5. Data inventory & classification
6. Retention & secure deletion, including backup expiry preview
7. Threat map
8. Security events
9. Audit integrity
10. Reports, plus privacy configuration

The page uses the existing Command Center panel style and premium stylesheet.
It contains no invented score, no sample data and no secret values, and it
explicitly states that only automated tests were run.

## Stage 7 — Verification performed

| Suite | Command | Result |
| --- | --- | --- |
| Phase 10 backend matrix | `.venv/bin/python -m pytest -q tests/test_phase10_security.py` | **19 passed** |
| Full backend regression | `.venv/bin/python -m pytest -q` | **245 passed** |
| Frontend | `npm run test:frontend` | **35 passed** |
| Python compile | `.venv/bin/python -m compileall -q backend tests` | clean |
| JS syntax | `node --check` on changed modules | clean |
| Fresh database | temp SQLite through migrations | 10 security tables created |
| Live smoke | TestClient, registered session | all security routes 200, chain valid, no secret leakage |

The Phase 10 matrix covers password/token hashing, failed-login auditing,
session expiry/revocation, password-change revocation, role denial, workspace
isolation, SQL injection, XSS-as-inert-data, upload validation, payment-card
rejection, secret non-leakage, exposure detection, environment validation,
retention/audit preservation, backup expiry, audit tamper detection, privacy
export/deletion/legal hold, integration credential auditing, threat/report
honesty and worker authorization.

The real local database (`data/agentics.db`) is intact: `PRAGMA integrity_check`
returned `ok`, five workspaces remain, and migration `018` is applied. No
customer records were exported or destroyed during verification.

## Stage 8 — Files and migration

### New

- `backend/db/migrations/018_v0.10_security_trust.sql` and `.down.sql`
- `backend/services/security.py`
- `backend/security_models.py`
- `backend/api/routes_security.py`
- `frontend/js/views/security.js`
- `tests/test_phase10_security.py`
- `tests/frontend/phase10_security.test.mjs`
- `docs_SECURITY_TRUST.md`

### Modified

- `backend/services/workspaces.py` — client role, security permissions,
  membership security events
- `backend/saas_models.py` — `client` in role/invite literals
- `backend/tenancy.py` — authenticated permission dependency
- `backend/services/auth.py` — session metadata, revocation helpers, auth and
  password events, login-failure audit
- `backend/api/routes_auth.py` — session endpoints, IP/user-agent propagation,
  logout/password events
- `backend/main.py` — security router and startup seeding
- `backend/api/routes_adi.py`, `backend/services/ai_router.py`,
  `backend/services/providers.py`, `backend/services/integrations.py` —
  credential access auditing
- `frontend/js/routes.js`, `frontend/js/app.js`, `frontend/js/api.js`,
  `frontend/css/premium.css` — navigation, route, API wrappers, styles
- `tests/test_migrations.py`, `tests/test_saas.py` — updated expectations
- `docs/DEPLOYMENT.md`, `docs/RUNBOOK.md` — migration/rollback notes

## Honest readiness

Phase 10 is complete as a locally verified, additive trust center. It is suitable
for owner review and internal use. It is **not** production-certified: external
infrastructure, independent penetration testing, browser/proxy verification,
live PostgreSQL verification, malware scanning, MFA, email verification and
payment-provider compliance remain outstanding. Deployment is intentionally
left pending owner approval.
