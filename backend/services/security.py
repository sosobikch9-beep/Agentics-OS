"""Security, privacy and trust services (Phase 10).

This module is deliberately honest about what it can verify locally:

* Security events form a hash chain so silent edits are detectable. It is not a
  digital signature and does not replace an external append-only store.
* Secret values are never stored, returned or logged. The registry only keeps
  environment-variable references and reports whether a value is configured.
* Retention, export and deletion operate on an explicit whitelist of tables.
  Audit/security logs are never silently deleted because that would break the
  hash chain and destroy evidence.
* Threat-map statuses only say ``not_tested`` or ``partial``; automated coverage
  is never presented as a penetration test.

The service is additive and never mutates Phase 1-9 tables other than deleting
old operational rows through an explicitly configured retention policy.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from ..database import Database, fetch_all, fetch_one, utc_now

CLASSIFICATIONS = ("public", "internal", "confidential", "restricted")
PRIVACY_FRAMEWORKS = ("gdpr", "uk_gdpr", "ccpa", "pipeda")
SEVERITIES = ("info", "notice", "warning", "critical")
THREAT_RISKS = ("low", "medium", "high", "critical")
THREAT_TEST_STATUSES = ("not_tested", "partial", "tested")
THREAT_REMEDIATION = ("open", "in_progress", "mitigated", "accepted")
PRIVACY_KINDS = ("export", "deletion", "rectification")
PRIVACY_STATUSES = ("pending", "approved", "completed", "rejected", "blocked")
SECRET_KINDS = ("env", "provider", "integration")
SECRET_STATUSES = ("active", "rotating", "retired", "missing")
RETENTION_ACTIONS = ("delete", "anonymize")

# Only these tables may be pruned by a retention policy. Audit and security
# tables are intentionally absent: deleting them would destroy the evidence
# trail and break the hash chain.
RETENTION_TARGETS: dict[str, dict[str, str]] = {
    "activities": {"column": "created_at", "label": "Company activity feed"},
    "usage_events": {"column": "created_at", "label": "Billing usage events"},
    "integration_health_events": {"column": "checked_at", "label": "Integration probe history"},
    "job_events": {"column": "created_at", "label": "Job event history"},
    "delivery_qa_results": {"column": "created_at", "label": "Delivery QA results"},
    "outreach_drafts": {"column": "created_at", "label": "Outreach drafts"},
    "backups": {"column": "created_at", "label": "Backup records"},
    "tool_executions": {"column": "started_at", "label": "Tool execution history"},
    "sessions": {"column": "created_at", "label": "Revoked/expired sessions"},
}

_ASSET_SEEDS = [
    ("Customer leads", "sales", "confidential", "leads", 1, "Legitimate interest / contract"),
    ("Customer inquiries", "support", "confidential", "customer_inquiries", 1, "Contract / legitimate interest"),
    ("Inquiry drafts", "support", "confidential", "inquiry_drafts", 1, "Contract / legitimate interest"),
    ("Service orders", "delivery", "confidential", "service_orders", 1, "Contract"),
    ("Support tickets", "support", "confidential", "support_tickets", 1, "Contract"),
    ("Outreach drafts", "marketing", "internal", "outreach_drafts", 1, "Legitimate interest"),
    ("User accounts", "identity", "restricted", "users", 1, "Contract"),
    ("Workspace activity", "operations", "internal", "activities", 0, "Legitimate interest"),
    ("Billing events", "billing", "confidential", "billing_events", 0, "Legal obligation"),
    ("Security event log", "security", "restricted", "security_events", 0, "Legal obligation / security"),
    ("Credential access log", "security", "restricted", "credential_access_events", 0, "Security"),
    ("Privacy request history", "privacy", "restricted", "privacy_request_events", 1, "Legal obligation"),
]

_THREAT_SEEDS = [
    (
        "login",
        "high",
        "PBKDF2-HMAC-SHA256 password hashes, hashed bearer tokens, HttpOnly cookies, "
        "per-IP login rate limiting, explicit session revocation and chain-backed security events.",
        "No multi-factor authentication, no password-reset flow, and no account lockout beyond rate limiting.",
        "partial",
        "open",
        "Automated tests cover hashing, invalid credentials, logout and revocation. No penetration test was performed.",
    ),
    (
        "registration",
        "high",
        "Email format and password-strength validation, duplicate-email rejection, per-IP rate limiting.",
        "No email ownership verification, CAPTCHA or invite-only registration.",
        "partial",
        "open",
        "Automated tests cover validation and duplicate emails. Abuse and bot resistance are not tested.",
    ),
    (
        "contact_form",
        "high",
        "Customer inquiries are authenticated API calls scoped to the workspace; message content is stored as data and rendered through escaped HTML.",
        "There is no public unauthenticated contact form in this build, so public-form abuse controls cannot be verified.",
        "not_tested",
        "open",
        "The authenticated inquiry API is covered by tests; the public contact-form threat is NOT TESTED.",
    ),
    (
        "file_upload",
        "medium",
        "No file-upload endpoint or customer file storage is implemented in this build. A conservative validator is provided for future uploads.",
        "Upload size/type scanning, malware scanning and object-storage policies require an external storage service.",
        "not_tested",
        "accepted",
        "No upload surface exists to test. The validator itself has unit coverage; end-to-end upload security is NOT TESTED.",
    ),
    (
        "admin_panel",
        "high",
        "Server-side role permissions on every mutating route, workspace-scoped queries, owner-only administration and additive client role.",
        "No multi-factor authentication and no separation-of-duties approvals for security configuration.",
        "partial",
        "open",
        "Automated tests cover role denial and workspace isolation. Privilege-escalation testing is automated only.",
    ),
    (
        "client_portal",
        "high",
        "A read-only client role exists and is denied internal administration, security, member and platform permissions.",
        "There is no dedicated public client portal or per-client record scoping beyond workspace membership.",
        "not_tested",
        "open",
        "The client role is unit-tested. A public portal does not exist, so portal security is NOT TESTED.",
    ),
    (
        "api",
        "high",
        "Bearer/cookie session resolution, server-side permissions, workspace scoping, CORS controls, security headers, request IDs and rate limiting.",
        "No API gateway, WAF or third-party API security review.",
        "partial",
        "open",
        "Automated tests cover auth, roles, isolation, SQL injection and headers. No external API assessment was performed.",
    ),
    (
        "database",
        "high",
        "Parameterised SQL throughout, workspace filters, foreign keys and backup tooling.",
        "Database encryption at rest and disk encryption are deployment concerns and are not configured by the app.",
        "partial",
        "open",
        "Automated tests cover injection and isolation. Encryption at rest and database hardening are NOT TESTED.",
    ),
    (
        "ai_providers",
        "medium",
        "Credentials are referenced by environment-variable name only, masked status is returned, and provider access is audited.",
        "No provider-side key rotation automation or network egress allow-list.",
        "partial",
        "open",
        "Automated tests verify secret references never return values. Live provider security is NOT TESTED.",
    ),
    (
        "workers",
        "medium",
        "Worker registration, heartbeat and removal require platform permissions; workers are separate processes.",
        "No mutual TLS or per-worker signed identity; a compromised database credential could impersonate a worker.",
        "partial",
        "open",
        "Automated tests cover worker authorization. Process isolation and host hardening are NOT TESTED.",
    ),
    (
        "integration_callbacks",
        "high",
        "Outbound integration credentials are referenced by environment-variable name and audited on use.",
        "No inbound webhook signature verification endpoint exists in this build.",
        "not_tested",
        "open",
        "No inbound callback surface exists. Callback signature/replay security is NOT TESTED.",
    ),
    (
        "billing",
        "medium",
        "Billing is simulated. No card number, CVV or payment credential is accepted or stored; invoices reject unknown fields.",
        "Real payment-provider tokenisation, PCI scope and webhook verification require an external provider and are not implemented.",
        "partial",
        "accepted",
        "Automated tests confirm no card storage. Real payment security is NOT TESTED and no payment service was purchased.",
    ),
    (
        "customer_file_storage",
        "medium",
        "No customer file storage is implemented, so there is no file-serving surface in this build.",
        "Object-storage encryption, signed URLs and retention require external infrastructure.",
        "not_tested",
        "accepted",
        "No storage service exists. Storage security is NOT TESTED.",
    ),
]


class SecurityError(ValueError):
    pass


class SecurityNotFound(LookupError):
    pass


class SecurityConflict(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _as_bool(value: Any) -> bool:
    return bool(int(value or 0))


def _days_from_now(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=int(days))).isoformat(timespec="seconds")


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _clean(value: Any, limit: int = 500) -> str:
    return str(value or "").strip()[:limit]


# ---------------------------------------------------------------------------
# Hash-chained security events
# ---------------------------------------------------------------------------


def _event_payload(
    *,
    workspace_id: str,
    event_type: str,
    severity: str,
    actor_user_id: str | None,
    session_id: str | None,
    ip_address: str | None,
    message: str,
    metadata: dict[str, Any],
    created_at: str,
    prev_hash: str,
) -> str:
    return "|".join(
        [
            workspace_id,
            event_type,
            severity,
            actor_user_id or "",
            session_id or "",
            ip_address or "",
            message,
            _canonical(metadata),
            created_at,
            prev_hash,
        ]
    )


def append_event(
    conn,
    workspace_id: str,
    event_type: str,
    message: str,
    *,
    severity: str = "info",
    actor_user_id: str | None = None,
    session_id: str | None = None,
    ip_address: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append one event to the workspace hash chain using an open connection."""

    if severity not in SEVERITIES:
        severity = "info"
    last = fetch_one(
        conn,
        "SELECT entry_hash FROM security_events WHERE workspace_id = ? ORDER BY id DESC LIMIT 1",
        (workspace_id,),
    )
    prev_hash = (last or {}).get("entry_hash") or "GENESIS"
    created_at = utc_now()
    payload = _event_payload(
        workspace_id=workspace_id,
        event_type=_clean(event_type, 80),
        severity=severity,
        actor_user_id=actor_user_id,
        session_id=session_id,
        ip_address=ip_address,
        message=_clean(message, 1000),
        metadata=metadata or {},
        created_at=created_at,
        prev_hash=prev_hash,
    )
    entry_hash = _sha256(payload)
    cursor = conn.execute(
        """
        INSERT INTO security_events
            (workspace_id, event_type, severity, actor_user_id, session_id, ip_address,
             message, metadata_json, prev_hash, entry_hash, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            workspace_id,
            _clean(event_type, 80),
            severity,
            actor_user_id,
            session_id,
            _clean(ip_address, 120),
            _clean(message, 1000),
            json.dumps(metadata or {}),
            prev_hash,
            entry_hash,
            created_at,
        ),
    )
    return {
        "id": getattr(cursor, "lastrowid", None),
        "event_type": event_type,
        "severity": severity,
        "entry_hash": entry_hash,
        "prev_hash": prev_hash,
        "created_at": created_at,
    }


def record_event(db: Database, workspace_id: str, event_type: str, message: str, **kwargs: Any) -> dict[str, Any]:
    """Append an event in its own transaction. Never raises into callers."""

    try:
        with db.session() as conn:
            return append_event(conn, workspace_id, event_type, message, **kwargs)
    except Exception:  # noqa: BLE001 - auditing must not break the request
        return {}


def list_events(
    db: Database,
    workspace_id: str,
    *,
    limit: int = 100,
    event_type: str | None = None,
    severity: str | None = None,
) -> list[dict[str, Any]]:
    where = ["workspace_id = ?"]
    params: list[Any] = [workspace_id]
    if event_type:
        where.append("event_type = ?")
        params.append(event_type)
    if severity:
        where.append("severity = ?")
        params.append(severity)
    params.append(max(1, min(500, int(limit))))
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM security_events WHERE "
            + " AND ".join(where)
            + " ORDER BY id DESC LIMIT ?",
            tuple(params),
        )
    return [
        {
            "id": row["id"],
            "event_type": row["event_type"],
            "severity": row["severity"],
            "actor_user_id": row.get("actor_user_id"),
            "session_id": row.get("session_id"),
            "ip_address": row.get("ip_address"),
            "message": row.get("message", ""),
            "metadata": _json(row.get("metadata_json"), {}),
            "prev_hash": row.get("prev_hash"),
            "entry_hash": row.get("entry_hash"),
            "created_at": row.get("created_at"),
        }
        for row in rows
    ]


def verify_chain(db: Database, workspace_id: str) -> dict[str, Any]:
    """Recompute the hash chain. Returns the first broken entry, if any."""

    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM security_events WHERE workspace_id = ? ORDER BY id ASC",
            (workspace_id,),
        )
    prev = "GENESIS"
    for index, row in enumerate(rows):
        payload = _event_payload(
            workspace_id=row["workspace_id"],
            event_type=row["event_type"],
            severity=row["severity"],
            actor_user_id=row.get("actor_user_id"),
            session_id=row.get("session_id"),
            ip_address=row.get("ip_address"),
            message=row.get("message", ""),
            metadata=_json(row.get("metadata_json"), {}),
            created_at=row.get("created_at", ""),
            prev_hash=prev,
        )
        expected = _sha256(payload)
        if row.get("prev_hash") != prev or row.get("entry_hash") != expected:
            return {
                "valid": False,
                "entries": len(rows),
                "broken_at": row.get("id"),
                "index": index,
                "checked_at": utc_now(),
            }
        prev = row["entry_hash"]
    return {"valid": True, "entries": len(rows), "broken_at": None, "index": None, "checked_at": utc_now()}


# ---------------------------------------------------------------------------
# Seeding and security overview
# ---------------------------------------------------------------------------


def seed_workspace_security(conn, workspace_id: str) -> None:
    """Seed defaults for a workspace without overwriting operator changes."""

    now = utc_now()
    conn.execute(
        """
        INSERT INTO security_settings
            (workspace_id, privacy_frameworks_json, session_timeout_days,
             retention_dry_run, data_export_enabled, deletion_enabled, updated_at)
        VALUES (?, '["gdpr"]', 30, 1, 1, 1, ?)
        ON CONFLICT(workspace_id) DO NOTHING
        """,
        (workspace_id, now),
    )
    for name, category, classification, table, personal, basis in _ASSET_SEEDS:
        conn.execute(
            """
            INSERT INTO data_assets
                (id, workspace_id, name, category, classification, source_table,
                 contains_personal_data, lawful_basis, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?)
            ON CONFLICT(workspace_id, name) DO NOTHING
            """,
            (
                uuid.uuid4().hex,
                workspace_id,
                name,
                category,
                classification,
                table,
                personal,
                basis,
                now,
                now,
            ),
        )
    for component, risk, existing, missing, status, remediation, notes in _THREAT_SEEDS:
        conn.execute(
            """
            INSERT INTO security_threats
                (id, workspace_id, component, risk_rating, existing_protection,
                 missing_protection, test_status, last_assessed_at,
                 remediation_status, remediation_notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(workspace_id, component) DO NOTHING
            """,
            (
                uuid.uuid4().hex,
                workspace_id,
                component,
                risk,
                existing,
                missing,
                status,
                now,
                remediation,
                notes,
                now,
                now,
            ),
        )


def seed_all_workspaces(db: Database) -> None:
    with db.session() as conn:
        rows = fetch_all(conn, "SELECT id FROM workspaces")
        for row in rows:
            seed_workspace_security(conn, row["id"])


def _settings_row(conn, workspace_id: str) -> dict[str, Any]:
    row = fetch_one(conn, "SELECT * FROM security_settings WHERE workspace_id = ?", (workspace_id,))
    if not row:
        seed_workspace_security(conn, workspace_id)
        row = fetch_one(conn, "SELECT * FROM security_settings WHERE workspace_id = ?", (workspace_id,))
    return row or {}


def settings_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "workspace_id": row.get("workspace_id"),
        "privacy_frameworks": _json(row.get("privacy_frameworks_json"), []),
        "session_timeout_days": int(row.get("session_timeout_days") or 30),
        "retention_dry_run": _as_bool(row.get("retention_dry_run")),
        "data_export_enabled": _as_bool(row.get("data_export_enabled")),
        "deletion_enabled": _as_bool(row.get("deletion_enabled")),
        "updated_at": row.get("updated_at"),
        "legal_disclaimer": (
            "Configurable privacy controls are provided for GDPR, UK GDPR, CCPA and PIPEDA "
            "workflows. This software does not determine legal applicability and does not "
            "claim automatic legal compliance."
        ),
    }


def get_settings(db: Database, workspace_id: str) -> dict[str, Any]:
    with db.session() as conn:
        return settings_public(_settings_row(conn, workspace_id))


def update_settings(db: Database, workspace_id: str, **fields: Any) -> dict[str, Any]:
    frameworks = fields.get("privacy_frameworks")
    if frameworks is not None:
        cleaned = []
        for item in frameworks:
            value = str(item).strip().lower()
            if value not in PRIVACY_FRAMEWORKS:
                raise SecurityConflict(f"Unknown privacy framework '{value}'.")
            if value not in cleaned:
                cleaned.append(value)
        fields["privacy_frameworks_json"] = json.dumps(cleaned)
        fields.pop("privacy_frameworks", None)
    allowed = {
        "privacy_frameworks_json",
        "session_timeout_days",
        "retention_dry_run",
        "data_export_enabled",
        "deletion_enabled",
    }
    updates = {key: value for key, value in fields.items() if key in allowed and value is not None}
    if not updates:
        raise SecurityConflict("No security settings to update.")
    if "session_timeout_days" in updates:
        days = int(updates["session_timeout_days"])
        if days < 1 or days > 365:
            raise SecurityConflict("Session timeout must be between 1 and 365 days.")
        updates["session_timeout_days"] = days
    for flag in ("retention_dry_run", "data_export_enabled", "deletion_enabled"):
        if flag in updates:
            updates[flag] = 1 if updates[flag] else 0
    now = utc_now()
    updates["updated_at"] = now
    assignments = ", ".join(f"{key} = ?" for key in updates)
    params = list(updates.values()) + [workspace_id]
    with db.session() as conn:
        _settings_row(conn, workspace_id)
        conn.execute(f"UPDATE security_settings SET {assignments} WHERE workspace_id = ?", tuple(params))
        append_event(
            conn,
            workspace_id,
            "security.settings_updated",
            "Security settings were updated.",
            severity="notice",
            metadata={"fields": sorted(key for key in updates if key != "updated_at")},
        )
        return settings_public(_settings_row(conn, workspace_id))


def _threat_counts(conn, workspace_id: str) -> dict[str, Any]:
    rows = fetch_all(
        conn, "SELECT risk_rating, test_status, remediation_status FROM security_threats WHERE workspace_id = ?",
        (workspace_id,),
    )
    by_risk = {key: 0 for key in THREAT_RISKS}
    by_status = {key: 0 for key in THREAT_TEST_STATUSES}
    by_remediation = {key: 0 for key in THREAT_REMEDIATION}
    for row in rows:
        if row["risk_rating"] in by_risk:
            by_risk[row["risk_rating"]] += 1
        if row["test_status"] in by_status:
            by_status[row["test_status"]] += 1
        if row["remediation_status"] in by_remediation:
            by_remediation[row["remediation_status"]] += 1
    return {
        "total": len(rows),
        "by_risk": by_risk,
        "by_test_status": by_status,
        "by_remediation": by_remediation,
        "untested": by_status["not_tested"],
    }


def overview(db: Database, workspace_id: str) -> dict[str, Any]:
    with db.session() as conn:
        events = fetch_one(
            conn, "SELECT COUNT(*) AS c FROM security_events WHERE workspace_id = ?", (workspace_id,)
        )
        recent_events = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM security_events WHERE workspace_id = ? "
            "AND created_at >= ?",
            (workspace_id, _days_from_now(-7)),
        )
        secrets = fetch_all(conn, "SELECT status, exposure_status FROM secret_registry WHERE workspace_id = ?", (workspace_id,))
        pending_privacy = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM privacy_requests WHERE workspace_id = ? AND status IN ('pending','approved')",
            (workspace_id,),
        )
        retention = fetch_one(
            conn, "SELECT COUNT(*) AS c FROM retention_policies WHERE workspace_id = ? AND enabled = 1",
            (workspace_id,),
        )
        settings = settings_public(_settings_row(conn, workspace_id))
        threats = _threat_counts(conn, workspace_id)
    chain = verify_chain(db, workspace_id)
    secret_missing = sum(1 for row in secrets if row.get("status") == "missing")
    secret_exposed = sum(1 for row in secrets if row.get("exposure_status") == "detected")
    return {
        "workspace_id": workspace_id,
        "generated_at": utc_now(),
        "security_events": int((events or {}).get("c") or 0),
        "security_events_last_7_days": int((recent_events or {}).get("c") or 0),
        "audit_chain": chain,
        "secrets": {
            "total": len(secrets),
            "missing": secret_missing,
            "exposure_detected": secret_exposed,
        },
        "privacy": {
            "pending_requests": int((pending_privacy or {}).get("c") or 0),
            "active_retention_policies": int((retention or {}).get("c") or 0),
            "frameworks": settings["privacy_frameworks"],
        },
        "threat_map": threats,
        "assessment": {
            "method": "automated_tests_only",
            "penetration_test_performed": False,
            "disclaimer": (
                "Counts come from stored records. No security score is invented and no "
                "penetration test is claimed."
            ),
        },
    }


# ---------------------------------------------------------------------------
# Data inventory
# ---------------------------------------------------------------------------


def list_assets(db: Database, workspace_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn, "SELECT * FROM data_assets WHERE workspace_id = ? ORDER BY classification DESC, name ASC",
            (workspace_id,),
        )
    return [
        {
            "id": row["id"],
            "name": row["name"],
            "category": row["category"],
            "classification": row["classification"],
            "source_table": row.get("source_table", ""),
            "contains_personal_data": _as_bool(row.get("contains_personal_data")),
            "lawful_basis": row.get("lawful_basis", ""),
            "retention_policy_id": row.get("retention_policy_id"),
            "notes": row.get("notes", ""),
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
        }
        for row in rows
    ]


def create_asset(db: Database, workspace_id: str, **fields: Any) -> dict[str, Any]:
    name = _clean(fields.get("name"), 160)
    if len(name) < 2:
        raise SecurityConflict("Data asset name must be at least 2 characters.")
    classification = fields.get("classification", "internal")
    if classification not in CLASSIFICATIONS:
        raise SecurityConflict("Unknown data classification.")
    now = utc_now()
    asset_id = uuid.uuid4().hex
    with db.session() as conn:
        if fetch_one(conn, "SELECT id FROM data_assets WHERE workspace_id = ? AND name = ?", (workspace_id, name)):
            raise SecurityConflict("A data asset with that name already exists.")
        conn.execute(
            """
            INSERT INTO data_assets
                (id, workspace_id, name, category, classification, source_table,
                 contains_personal_data, lawful_basis, retention_policy_id, notes,
                 created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                asset_id,
                workspace_id,
                name,
                _clean(fields.get("category") or "operational", 80),
                classification,
                _clean(fields.get("source_table"), 80),
                1 if fields.get("contains_personal_data") else 0,
                _clean(fields.get("lawful_basis"), 200),
                fields.get("retention_policy_id") or None,
                _clean(fields.get("notes"), 1000),
                now,
                now,
            ),
        )
        append_event(conn, workspace_id, "privacy.asset_created", f"Data asset '{name}' was recorded.", severity="notice")
    return next(item for item in list_assets(db, workspace_id) if item["id"] == asset_id)


def update_asset(db: Database, workspace_id: str, asset_id: str, **fields: Any) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM data_assets WHERE id = ? AND workspace_id = ?", (asset_id, workspace_id))
        if not row:
            raise SecurityNotFound("Data asset not found.")
        updates: dict[str, Any] = {}
        if fields.get("name") is not None:
            name = _clean(fields["name"], 160)
            if len(name) < 2:
                raise SecurityConflict("Data asset name must be at least 2 characters.")
            updates["name"] = name
        if fields.get("classification") is not None:
            if fields["classification"] not in CLASSIFICATIONS:
                raise SecurityConflict("Unknown data classification.")
            updates["classification"] = fields["classification"]
        for key in ("category", "source_table", "lawful_basis", "notes"):
            if fields.get(key) is not None:
                updates[key] = _clean(fields[key], 1000 if key == "notes" else 200)
        if fields.get("contains_personal_data") is not None:
            updates["contains_personal_data"] = 1 if fields["contains_personal_data"] else 0
        if fields.get("retention_policy_id") is not None:
            updates["retention_policy_id"] = fields["retention_policy_id"] or None
        if not updates:
            raise SecurityConflict("No data asset fields to update.")
        updates["updated_at"] = utc_now()
        conn.execute(
            f"UPDATE data_assets SET {', '.join(f'{key} = ?' for key in updates)} WHERE id = ? AND workspace_id = ?",
            tuple(updates.values()) + (asset_id, workspace_id),
        )
        append_event(conn, workspace_id, "privacy.asset_updated", "A data asset was updated.", severity="notice", metadata={"asset_id": asset_id})
    return next(item for item in list_assets(db, workspace_id) if item["id"] == asset_id)


# ---------------------------------------------------------------------------
# Retention policies
# ---------------------------------------------------------------------------


def _policy_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "data_category": row["data_category"],
        "target_table": row["target_table"],
        "retention_days": int(row.get("retention_days") or 0),
        "action": row.get("action", "delete"),
        "legal_basis": row.get("legal_basis", ""),
        "enabled": _as_bool(row.get("enabled")),
        "last_run_at": row.get("last_run_at"),
        "next_run_at": row.get("next_run_at"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "target_label": RETENTION_TARGETS.get(row.get("target_table", ""), {}).get("label", ""),
    }


def list_policies(db: Database, workspace_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(conn, "SELECT * FROM retention_policies WHERE workspace_id = ? ORDER BY created_at DESC", (workspace_id,))
    return [_policy_public(row) for row in rows]


def create_policy(db: Database, workspace_id: str, **fields: Any) -> dict[str, Any]:
    name = _clean(fields.get("name"), 160)
    if len(name) < 2:
        raise SecurityConflict("Retention policy name must be at least 2 characters.")
    target = fields.get("target_table")
    if target not in RETENTION_TARGETS:
        raise SecurityConflict("That table is not eligible for automated retention.")
    action = fields.get("action", "delete")
    if action not in RETENTION_ACTIONS:
        raise SecurityConflict("Unknown retention action.")
    if target in ("security_events", "privacy_request_events", "credential_access_events"):
        raise SecurityConflict("Security and privacy audit records are exempt from retention deletion.")
    days = int(fields.get("retention_days") or 0)
    if days < 1 or days > 36500:
        raise SecurityConflict("Retention days must be between 1 and 36500.")
    now = utc_now()
    policy_id = uuid.uuid4().hex
    with db.session() as conn:
        if fetch_one(conn, "SELECT id FROM retention_policies WHERE workspace_id = ? AND name = ?", (workspace_id, name)):
            raise SecurityConflict("A retention policy with that name already exists.")
        conn.execute(
            """
            INSERT INTO retention_policies
                (id, workspace_id, name, data_category, target_table, retention_days,
                 action, legal_basis, enabled, next_run_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                policy_id,
                workspace_id,
                name,
                _clean(fields.get("data_category") or target, 80),
                target,
                days,
                action,
                _clean(fields.get("legal_basis"), 200),
                1 if fields.get("enabled", True) else 0,
                _days_from_now(0),
                now,
                now,
            ),
        )
        append_event(conn, workspace_id, "privacy.retention_created", f"Retention policy '{name}' was created.", severity="notice")
    return next(item for item in list_policies(db, workspace_id) if item["id"] == policy_id)


def update_policy(db: Database, workspace_id: str, policy_id: str, **fields: Any) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM retention_policies WHERE id = ? AND workspace_id = ?", (policy_id, workspace_id))
        if not row:
            raise SecurityNotFound("Retention policy not found.")
        updates: dict[str, Any] = {}
        if fields.get("name") is not None:
            name = _clean(fields["name"], 160)
            if len(name) < 2:
                raise SecurityConflict("Retention policy name must be at least 2 characters.")
            updates["name"] = name
        if fields.get("retention_days") is not None:
            days = int(fields["retention_days"])
            if days < 1 or days > 36500:
                raise SecurityConflict("Retention days must be between 1 and 36500.")
            updates["retention_days"] = days
        if fields.get("legal_basis") is not None:
            updates["legal_basis"] = _clean(fields["legal_basis"], 200)
        if fields.get("enabled") is not None:
            updates["enabled"] = 1 if fields["enabled"] else 0
        if not updates:
            raise SecurityConflict("No retention fields to update.")
        updates["updated_at"] = utc_now()
        conn.execute(
            f"UPDATE retention_policies SET {', '.join(f'{key} = ?' for key in updates)} WHERE id = ? AND workspace_id = ?",
            tuple(updates.values()) + (policy_id, workspace_id),
        )
        append_event(conn, workspace_id, "privacy.retention_updated", "A retention policy was updated.", severity="notice", metadata={"policy_id": policy_id})
    return next(item for item in list_policies(db, workspace_id) if item["id"] == policy_id)


def _retention_cutoff(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=int(days))).isoformat(timespec="seconds")


def run_policy(db: Database, workspace_id: str, policy_id: str, *, dry_run: bool = True) -> dict[str, Any]:
    with db.session() as conn:
        policy = fetch_one(conn, "SELECT * FROM retention_policies WHERE id = ? AND workspace_id = ?", (policy_id, workspace_id))
        if not policy:
            raise SecurityNotFound("Retention policy not found.")
        target = policy["target_table"]
        if target not in RETENTION_TARGETS:
            raise SecurityConflict("That table is not eligible for automated retention.")
        if target in ("security_events", "privacy_request_events", "credential_access_events"):
            raise SecurityConflict("Security and privacy audit records are exempt from retention deletion.")
        column = RETENTION_TARGETS[target]["column"]
        cutoff = _retention_cutoff(int(policy["retention_days"]))
        count_row = fetch_one(
            conn,
            f"SELECT COUNT(*) AS c FROM {target} WHERE workspace_id = ? AND {column} < ?",
            (workspace_id, cutoff),
        )
        matched = int((count_row or {}).get("c") or 0)
        result: dict[str, Any] = {
            "policy_id": policy_id,
            "target_table": target,
            "cutoff": cutoff,
            "matched": matched,
            "action": policy["action"],
            "dry_run": dry_run,
            "affected": 0,
            "note": "No rows were changed." if dry_run else "",
        }
        if dry_run:
            append_event(
                conn,
                workspace_id,
                "privacy.retention_preview",
                f"Retention preview for '{policy['name']}' matched {matched} row(s).",
                severity="info",
                metadata={"policy_id": policy_id, "target_table": target, "matched": matched},
            )
            return result
        if policy["action"] == "anonymize":
            if target == "leads":
                cursor = conn.execute(
                    "UPDATE leads SET contact_name = '', contact_email = '', contact_phone = '', notes = '', updated_at = ? "
                    "WHERE workspace_id = ? AND created_at < ?",
                    (utc_now(), workspace_id, cutoff),
                )
            else:
                raise SecurityConflict("Anonymisation is only implemented for the leads table.")
        else:
            if target == "sessions":
                cursor = conn.execute(
                    "DELETE FROM sessions WHERE workspace_id = ? AND created_at < ? "
                    "AND (revoked_at IS NOT NULL OR expires_at < ?)",
                    (workspace_id, cutoff, utc_now()),
                )
            elif target == "backups":
                cursor = conn.execute(
                    "DELETE FROM backups WHERE workspace_id = ? AND created_at < ?",
                    (workspace_id, cutoff),
                )
            else:
                cursor = conn.execute(
                    f"DELETE FROM {target} WHERE workspace_id = ? AND {column} < ?",
                    (workspace_id, cutoff),
                )
        affected = int(getattr(cursor, "rowcount", 0) or 0)
        conn.execute(
            "UPDATE retention_policies SET last_run_at = ?, next_run_at = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
            (utc_now(), _days_from_now(1), utc_now(), policy_id, workspace_id),
        )
        append_event(
            conn,
            workspace_id,
            "privacy.retention_run",
            f"Retention policy '{policy['name']}' affected {affected} row(s).",
            severity="warning",
            metadata={"policy_id": policy_id, "target_table": target, "affected": affected},
        )
        result["affected"] = affected
        return result


def backup_expiry_plan(db: Database, workspace_id: str, *, older_than_days: int = 30, delete_files: bool = False) -> dict[str, Any]:
    """List (and optionally remove) backup records older than a retention window.

    Only paths inside the configured data directory are ever considered for file
    removal. The default is a read-only plan.
    """

    from ..config import get_config

    data_dir = get_config().data_dir.resolve()
    cutoff = _retention_cutoff(older_than_days)
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM backups WHERE workspace_id = ? AND created_at < ? ORDER BY created_at ASC",
            (workspace_id, cutoff),
        )
    expired = []
    removed_files = 0
    for row in rows:
        path_value = str(row.get("file_path") or "")
        path = None
        if path_value:
            try:
                candidate = (data_dir / path_value).resolve() if not os.path.isabs(path_value) else os.path.realpath(path_value)
                if str(candidate).startswith(str(data_dir)):
                    path = candidate
            except (OSError, ValueError):
                path = None
        expired.append(
            {
                "id": row["id"],
                "file_path": path_value,
                "size_bytes": row.get("size_bytes"),
                "created_at": row.get("created_at"),
                "file_present": bool(path and os.path.isfile(path)),
            }
        )
        if delete_files and path and os.path.isfile(path):
            try:
                os.remove(path)
                removed_files += 1
            except OSError:
                pass
    if not delete_files and rows:
        record_event(
            db,
            workspace_id,
            "privacy.backup_expiry_preview",
            f"Backup expiry preview found {len(rows)} record(s) older than {older_than_days} day(s).",
            severity="info",
            metadata={"older_than_days": older_than_days, "records": len(rows)},
        )
    return {
        "workspace_id": workspace_id,
        "older_than_days": older_than_days,
        "cutoff": cutoff,
        "records": expired,
        "count": len(expired),
        "delete_files": delete_files,
        "removed_files": removed_files,
        "note": (
            "Only files inside the configured data directory can be removed. "
            "Off-site backups require the external storage provider's expiry policy."
        ),
    }


# ---------------------------------------------------------------------------
# Privacy requests: export, deletion and audit history
# ---------------------------------------------------------------------------

_EXPORT_SECTIONS = (
    ("leads", "contact_email"),
    ("customer_inquiries", "customer_email"),
    ("support_tickets", "requester"),
)

_SECRET_COLUMNS = {
    "password_hash",
    "token_hash",
    "credential_env",
    "api_key",
    "secret",
    "cvv",
    "card_number",
}


def _strip_secret_columns(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key not in _SECRET_COLUMNS}


def build_subject_export(db: Database, workspace_id: str, subject_email: str) -> dict[str, Any]:
    email = _clean(subject_email, 254).lower()
    if "@" not in email:
        raise SecurityConflict("A valid subject email is required.")
    sections: dict[str, Any] = {}
    with db.session() as conn:
        for table, column in _EXPORT_SECTIONS:
            rows = fetch_all(
                conn,
                f"SELECT * FROM {table} WHERE workspace_id = ? AND LOWER({column}) = ?",
                (workspace_id, email),
            )
            sections[table] = [_strip_secret_columns(row) for row in rows]

        lead_ids = [row["id"] for row in sections.get("leads", [])]
        if lead_ids:
            placeholders = ",".join("?" for _ in lead_ids)
            outreach = fetch_all(
                conn,
                f"SELECT * FROM outreach_drafts WHERE workspace_id = ? AND lead_id IN ({placeholders})",
                (workspace_id, *lead_ids),
            )
            sections["outreach_drafts"] = outreach
        else:
            sections["outreach_drafts"] = []

        inquiry_ids = [row["id"] for row in sections.get("customer_inquiries", [])]
        if inquiry_ids:
            placeholders = ",".join("?" for _ in inquiry_ids)
            drafts = fetch_all(
                conn,
                f"SELECT * FROM inquiry_drafts WHERE workspace_id = ? AND inquiry_id IN ({placeholders})",
                (workspace_id, *inquiry_ids),
            )
            sections["inquiry_drafts"] = drafts
        else:
            sections["inquiry_drafts"] = []

        orders = fetch_all(
            conn,
            "SELECT * FROM service_orders WHERE workspace_id = ? AND LOWER(customer_contact) LIKE ?",
            (workspace_id, f"%{email}%"),
        )
        sections["service_orders"] = orders

        users = fetch_all(
            conn,
            "SELECT id, email, name, is_active, last_login_at, created_at FROM users WHERE LOWER(email) = ?",
            (email,),
        )
        sections["user_account"] = users
    return {
        "workspace_id": workspace_id,
        "subject_email": email,
        "generated_at": utc_now(),
        "counts": {key: len(value) for key, value in sections.items()},
        "sections": sections,
        "notes": [
            "Password hashes, session token hashes and credential values are never included.",
            "Records excluded here may be retained where a legal obligation requires it.",
        ],
    }


def _privacy_event(conn, workspace_id: str, request_id: str, event_type: str, message: str, actor_user_id: str | None, metadata: dict[str, Any] | None = None) -> None:
    conn.execute(
        """
        INSERT INTO privacy_request_events
            (id, workspace_id, request_id, event_type, message, actor_user_id, metadata_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            uuid.uuid4().hex,
            workspace_id,
            request_id,
            event_type,
            _clean(message, 1000),
            actor_user_id,
            json.dumps(metadata or {}),
            utc_now(),
        ),
    )


def _privacy_public(row: dict[str, Any], events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "kind": row["kind"],
        "subject_email": row["subject_email"],
        "status": row["status"],
        "requested_by": row.get("requested_by"),
        "legal_hold": _as_bool(row.get("legal_hold")),
        "notes": row.get("notes", ""),
        "requested_at": row.get("requested_at"),
        "due_at": row.get("due_at"),
        "completed_at": row.get("completed_at"),
        "updated_at": row.get("updated_at"),
        "has_export": bool(row.get("export_json")),
    }
    if events is not None:
        data["events"] = events
    return data


def list_privacy_requests(db: Database, workspace_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn, "SELECT * FROM privacy_requests WHERE workspace_id = ? ORDER BY requested_at DESC",
            (workspace_id,),
        )
    return [_privacy_public(row) for row in rows]


def get_privacy_request(db: Database, workspace_id: str, request_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM privacy_requests WHERE id = ? AND workspace_id = ?", (request_id, workspace_id))
        if not row:
            raise SecurityNotFound("Privacy request not found.")
        events = fetch_all(
            conn,
            "SELECT * FROM privacy_request_events WHERE workspace_id = ? AND request_id = ? ORDER BY created_at ASC",
            (workspace_id, request_id),
        )
    data = _privacy_public(row)
    data["events"] = [
        {
            "event_type": event["event_type"],
            "message": event.get("message", ""),
            "actor_user_id": event.get("actor_user_id"),
            "metadata": _json(event.get("metadata_json"), {}),
            "created_at": event.get("created_at"),
        }
        for event in events
    ]
    data["export"] = _json(row.get("export_json"), None)
    return data


def create_privacy_request(db: Database, workspace_id: str, *, kind: str, subject_email: str, requested_by: str | None, notes: str = "", legal_hold: bool = False) -> dict[str, Any]:
    if kind not in PRIVACY_KINDS:
        raise SecurityConflict("Unknown privacy request kind.")
    email = _clean(subject_email, 254).lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise SecurityConflict("A valid subject email is required.")
    notes = _clean(notes, 2000)
    if scan_for_payment_card_data(notes)["matches"]:
        raise SecurityConflict("Notes appear to contain payment card data. Remove card numbers and CVV values.")
    now = utc_now()
    request_id = uuid.uuid4().hex
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO privacy_requests
                (id, workspace_id, kind, subject_email, status, requested_by, legal_hold,
                 notes, requested_at, due_at, updated_at)
            VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?)
            """,
            (
                request_id,
                workspace_id,
                kind,
                email,
                requested_by,
                1 if legal_hold else 0,
                notes,
                now,
                _days_from_now(30),
                now,
            ),
        )
        _privacy_event(conn, workspace_id, request_id, "created", f"{kind} request created.", requested_by)
        append_event(
            conn,
            workspace_id,
            "privacy.request_created",
            f"A {kind} request was created for a data subject.",
            severity="notice",
            actor_user_id=requested_by,
            metadata={"request_id": request_id, "kind": kind},
        )
    return get_privacy_request(db, workspace_id, request_id)


def decide_privacy_request(db: Database, workspace_id: str, request_id: str, *, decision: str, actor_user_id: str | None, notes: str = "", legal_hold: bool | None = None) -> dict[str, Any]:
    if decision not in ("approve", "reject", "hold", "release"):
        raise SecurityConflict("Unknown privacy decision.")
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM privacy_requests WHERE id = ? AND workspace_id = ?", (request_id, workspace_id))
        if not row:
            raise SecurityNotFound("Privacy request not found.")
        if row["status"] in ("completed", "rejected"):
            raise SecurityConflict("This privacy request is already closed.")
        now = utc_now()
        status = row["status"]
        hold_value = row.get("legal_hold") or 0
        if decision == "approve":
            status = "approved"
        elif decision == "reject":
            status = "rejected"
        elif decision == "hold":
            hold_value = 1
            status = "blocked"
        elif decision == "release":
            hold_value = 0
            status = "approved" if row["status"] in ("blocked", "pending") else row["status"]
        conn.execute(
            "UPDATE privacy_requests SET status = ?, legal_hold = ?, updated_at = ?, notes = ? WHERE id = ? AND workspace_id = ?",
            (status, hold_value, now, (_clean(notes, 2000) or row.get("notes", "")), request_id, workspace_id),
        )
        _privacy_event(
            conn,
            workspace_id,
            request_id,
            f"decision_{decision}",
            notes or f"Privacy request {decision}.",
            actor_user_id,
            {"legal_hold": bool(hold_value)},
        )
        append_event(
            conn,
            workspace_id,
            "privacy.request_decided",
            f"A privacy request was {decision}.",
            severity="notice",
            actor_user_id=actor_user_id,
            metadata={"request_id": request_id, "decision": decision},
        )
    return get_privacy_request(db, workspace_id, request_id)


def execute_privacy_request(db: Database, workspace_id: str, request_id: str, *, actor_user_id: str | None) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM privacy_requests WHERE id = ? AND workspace_id = ?", (request_id, workspace_id))
        if not row:
            raise SecurityNotFound("Privacy request not found.")
        if row["status"] == "completed":
            return get_privacy_request(db, workspace_id, request_id)
        if row["status"] == "rejected":
            raise SecurityConflict("This privacy request was rejected.")
        if _as_bool(row.get("legal_hold")):
            raise SecurityConflict("A legal hold blocks execution of this privacy request.")
        if row["kind"] == "export":
            export = build_subject_export(db, workspace_id, row["subject_email"])
            conn.execute(
                "UPDATE privacy_requests SET status = 'completed', export_json = ?, completed_at = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
                (json.dumps(export), utc_now(), utc_now(), request_id, workspace_id),
            )
            _privacy_event(conn, workspace_id, request_id, "export_completed", "Data subject export generated.", actor_user_id, {"counts": export["counts"]})
            append_event(conn, workspace_id, "privacy.export_completed", "A data subject export was generated.", severity="warning", actor_user_id=actor_user_id, metadata={"request_id": request_id})
        elif row["kind"] == "deletion":
            deleted = _execute_deletion(conn, workspace_id, row["subject_email"])
            conn.execute(
                "UPDATE privacy_requests SET status = 'completed', completed_at = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
                (utc_now(), utc_now(), request_id, workspace_id),
            )
            _privacy_event(conn, workspace_id, request_id, "deletion_completed", "Customer records were deleted under the deletion workflow.", actor_user_id, {"deleted": deleted})
            append_event(conn, workspace_id, "privacy.deletion_completed", "A data subject deletion was executed.", severity="critical", actor_user_id=actor_user_id, metadata={"request_id": request_id, "deleted": deleted})
        else:
            raise SecurityConflict("Rectification requests must be completed manually and documented in the request history.")
    return get_privacy_request(db, workspace_id, request_id)


def _execute_deletion(conn, workspace_id: str, subject_email: str) -> dict[str, int]:
    email = subject_email.lower()
    deleted: dict[str, int] = {}
    lead_ids = [
        row["id"]
        for row in fetch_all(conn, "SELECT id FROM leads WHERE workspace_id = ? AND LOWER(contact_email) = ?", (workspace_id, email))
    ]
    inquiry_ids = [
        row["id"]
        for row in fetch_all(conn, "SELECT id FROM customer_inquiries WHERE workspace_id = ? AND LOWER(customer_email) = ?", (workspace_id, email))
    ]
    if lead_ids:
        placeholders = ",".join("?" for _ in lead_ids)
        deleted["outreach_drafts"] = int(
            conn.execute(
                f"DELETE FROM outreach_drafts WHERE workspace_id = ? AND lead_id IN ({placeholders})",
                (workspace_id, *lead_ids),
            ).rowcount
            or 0
        )
        deleted["leads"] = int(
            conn.execute(
                f"DELETE FROM leads WHERE workspace_id = ? AND id IN ({placeholders})",
                (workspace_id, *lead_ids),
            ).rowcount
            or 0
        )
    if inquiry_ids:
        placeholders = ",".join("?" for _ in inquiry_ids)
        deleted["inquiry_drafts"] = int(
            conn.execute(
                f"DELETE FROM inquiry_drafts WHERE workspace_id = ? AND inquiry_id IN ({placeholders})",
                (workspace_id, *inquiry_ids),
            ).rowcount
            or 0
        )
        deleted["customer_inquiries"] = int(
            conn.execute(
                f"DELETE FROM customer_inquiries WHERE workspace_id = ? AND id IN ({placeholders})",
                (workspace_id, *inquiry_ids),
            ).rowcount
            or 0
        )
    deleted["service_orders"] = int(
        conn.execute(
            "DELETE FROM service_orders WHERE workspace_id = ? AND LOWER(customer_contact) LIKE ?",
            (workspace_id, f"%{email}%"),
        ).rowcount
        or 0
    )
    deleted["support_tickets"] = int(
        conn.execute(
            "DELETE FROM support_tickets WHERE workspace_id = ? AND LOWER(requester) = ?",
            (workspace_id, email),
        ).rowcount
        or 0
    )
    return deleted


# ---------------------------------------------------------------------------
# Secrets and credential access
# ---------------------------------------------------------------------------

_PLACEHOLDER_VALUES = {
    "changeme",
    "change-me",
    "secret",
    "password",
    "test",
    "example",
    "your-key",
    "your_api_key",
    "api-key",
    "none",
    "null",
}


def _secret_public(row: dict[str, Any]) -> dict[str, Any]:
    reference = str(row.get("reference") or "")
    value = os.getenv(reference, "").strip() if reference else ""
    age_days = None
    rotated = _parse_time(row.get("last_rotated_at"))
    if rotated:
        age_days = max(0, int((datetime.now(timezone.utc) - rotated).total_seconds() // 86400))
    due_days = int(row.get("rotation_due_days") or 90)
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "reference": reference,
        "provider_id": row.get("provider_id"),
        "integration_id": row.get("integration_id"),
        "status": "missing" if not value and row.get("status") != "retired" else row.get("status", "active"),
        "configured": bool(value),
        # Masked status only: the value and any part of it are never returned.
        "masked_value": "••••••••" if value else "",
        "last_rotated_at": row.get("last_rotated_at"),
        "rotation_age_days": age_days,
        "rotation_due_days": due_days,
        "rotation_due": bool(age_days is not None and age_days >= due_days),
        "last_checked_at": row.get("last_checked_at"),
        "exposure_status": row.get("exposure_status", "not_checked"),
        "exposure_checked_at": row.get("exposure_checked_at"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def list_secrets(db: Database, workspace_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(conn, "SELECT * FROM secret_registry WHERE workspace_id = ? ORDER BY created_at DESC", (workspace_id,))
    return [_secret_public(row) for row in rows]


def create_secret(db: Database, workspace_id: str, *, name: str, reference: str, kind: str = "env", provider_id: str | None = None, integration_id: str | None = None, rotation_due_days: int = 90, actor_user_id: str | None = None) -> dict[str, Any]:
    reference = _clean(reference, 120)
    if not reference or not reference.isidentifier():
        raise SecurityConflict("Secret reference must be an environment-variable name (letters, digits, underscore).")
    if kind not in SECRET_KINDS:
        raise SecurityConflict("Unknown secret kind.")
    name = _clean(name, 120)
    if len(name) < 2:
        raise SecurityConflict("Secret name must be at least 2 characters.")
    days = int(rotation_due_days or 90)
    if days < 1 or days > 3650:
        raise SecurityConflict("Rotation due days must be between 1 and 3650.")
    now = utc_now()
    secret_id = uuid.uuid4().hex
    with db.session() as conn:
        existing = fetch_one(conn, "SELECT id FROM secret_registry WHERE workspace_id = ? AND reference = ?", (workspace_id, reference))
        if existing:
            raise SecurityConflict("That environment variable is already registered.")
        conn.execute(
            """
            INSERT INTO secret_registry
                (id, workspace_id, name, kind, reference, provider_id, integration_id,
                 status, rotation_due_days, last_checked_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
            """,
            (secret_id, workspace_id, name, kind, reference, provider_id, integration_id, days, now, now, now),
        )
        append_event(conn, workspace_id, "security.secret_registered", f"Secret reference '{reference}' was registered.", severity="notice", actor_user_id=actor_user_id, metadata={"secret_id": secret_id, "reference": reference})
    return _secret_public(fetch_one_secret(db, workspace_id, secret_id))


def fetch_one_secret(db: Database, workspace_id: str, secret_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM secret_registry WHERE id = ? AND workspace_id = ?", (secret_id, workspace_id))
    if not row:
        raise SecurityNotFound("Secret reference not found.")
    return row


def rotate_secret(db: Database, workspace_id: str, secret_id: str, *, stage: str, actor_user_id: str | None = None, notes: str = "") -> dict[str, Any]:
    if stage not in ("start", "complete"):
        raise SecurityConflict("Rotation stage must be 'start' or 'complete'.")
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM secret_registry WHERE id = ? AND workspace_id = ?", (secret_id, workspace_id))
        if not row:
            raise SecurityNotFound("Secret reference not found.")
        now = utc_now()
        if stage == "start":
            conn.execute(
                "UPDATE secret_registry SET status = 'rotating', updated_at = ? WHERE id = ? AND workspace_id = ?",
                (now, secret_id, workspace_id),
            )
            append_event(conn, workspace_id, "security.secret_rotation_started", f"Rotation started for '{row['reference']}'.", severity="notice", actor_user_id=actor_user_id, metadata={"secret_id": secret_id})
        else:
            if row.get("status") != "rotating":
                raise SecurityConflict("Start the rotation workflow before completing it.")
            if not os.getenv(row["reference"], "").strip():
                raise SecurityConflict("The referenced environment variable is not set; rotation cannot be completed.")
            conn.execute(
                "UPDATE secret_registry SET status = 'active', last_rotated_at = ?, updated_at = ?, exposure_status = 'not_checked' WHERE id = ? AND workspace_id = ?",
                (now, now, secret_id, workspace_id),
            )
            append_event(conn, workspace_id, "security.secret_rotated", f"Rotation completed for '{row['reference']}'.", severity="warning", actor_user_id=actor_user_id, metadata={"secret_id": secret_id, "notes": _clean(notes, 200)})
    return _secret_public(fetch_one_secret(db, workspace_id, secret_id))


def detect_secret_exposure(db: Database, workspace_id: str, secret_id: str, *, actor_user_id: str | None = None) -> dict[str, Any]:
    """Search stored workspace text for the real secret value.

    Only a match count is returned. The secret value is never echoed, logged or
    stored. Findings cover workspace settings, activity, security events, privacy
    notes and integration/provider configuration.
    """

    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM secret_registry WHERE id = ? AND workspace_id = ?", (secret_id, workspace_id))
        if not row:
            raise SecurityNotFound("Secret reference not found.")
        reference = row["reference"]
        value = os.getenv(reference, "").strip()
        if not value or len(value) < 8:
            conn.execute(
                "UPDATE secret_registry SET exposure_status = 'not_checked', exposure_checked_at = ?, last_checked_at = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
                (utc_now(), utc_now(), utc_now(), secret_id, workspace_id),
            )
            return {
                "secret_id": secret_id,
                "reference": reference,
                "status": "value_missing_or_too_short",
                "scanned_fields": 0,
                "matches": 0,
                "locations": [],
            }
        scanned = 0
        locations: list[dict[str, Any]] = []
        sources = [
            ("workspace_settings", "SELECT key, value AS text FROM workspace_settings WHERE workspace_id = ? AND value LIKE ?"),
            ("activities", "SELECT id, message AS text FROM activities WHERE workspace_id = ? AND message LIKE ?"),
            ("security_events", "SELECT id, message AS text FROM security_events WHERE workspace_id = ? AND message LIKE ?"),
            ("privacy_requests", "SELECT id, notes AS text FROM privacy_requests WHERE workspace_id = ? AND notes LIKE ?"),
            ("business_integrations", "SELECT id, config_json AS text FROM business_integrations WHERE workspace_id = ? AND config_json LIKE ?"),
            ("ai_providers", "SELECT id, base_url AS text FROM ai_providers WHERE workspace_id = ? AND base_url LIKE ?"),
        ]
        needle = f"%{value}%"
        for source, sql in sources:
            rows = fetch_all(conn, sql, (workspace_id, needle))
            for found in rows:
                scanned += 1
                text = str(found.get("text") or "")
                if value in text:
                    locations.append({"source": source, "record_id": found.get("id") or found.get("key") or ""})
        exposure_status = "detected" if locations else "clear"
        conn.execute(
            "UPDATE secret_registry SET exposure_status = ?, exposure_checked_at = ?, last_checked_at = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
            (exposure_status, utc_now(), utc_now(), utc_now(), secret_id, workspace_id),
        )
        append_event(
            conn,
            workspace_id,
            "security.secret_exposure_check",
            f"Exposure check for '{reference}' found {len(locations)} stored match(es).",
            severity="critical" if locations else "info",
            actor_user_id=actor_user_id,
            metadata={"secret_id": secret_id, "matches": len(locations)},
        )
    return {
        "secret_id": secret_id,
        "reference": reference,
        "status": exposure_status,
        "scanned_fields": scanned,
        "matches": len(locations),
        "locations": locations,
    }


def validate_environment(db: Database, workspace_id: str) -> dict[str, Any]:
    """Validate configured secret references without revealing any value."""

    from ..config import get_config

    config = get_config()
    findings: list[dict[str, Any]] = []
    with db.session() as conn:
        rows = fetch_all(conn, "SELECT * FROM secret_registry WHERE workspace_id = ? ORDER BY reference", (workspace_id,))
    seen_hashes: dict[str, str] = {}
    for row in rows:
        reference = row["reference"]
        value = os.getenv(reference, "").strip()
        if not value:
            findings.append({"reference": reference, "issue": "missing", "severity": "warning"})
            continue
        if value.lower() in _PLACEHOLDER_VALUES or len(value) < 12:
            findings.append({"reference": reference, "issue": "weak_or_placeholder", "severity": "warning"})
        digest = _sha256(value)
        if digest in seen_hashes:
            findings.append({"reference": reference, "issue": "duplicate_value", "severity": "warning", "other_reference": seen_hashes[digest]})
        else:
            seen_hashes[digest] = reference
    deployment: list[dict[str, Any]] = []
    if config.is_production:
        if config.allow_anonymous_default:
            deployment.append({"issue": "anonymous_access_enabled", "severity": "critical"})
        if not config.cookie_secure:
            deployment.append({"issue": "cookie_not_secure", "severity": "critical"})
        if config.hsts_seconds <= 0:
            deployment.append({"issue": "hsts_disabled", "severity": "warning"})
        if not config.database_url:
            deployment.append({"issue": "sqlite_in_production", "severity": "warning"})
    record_event(
        db,
        workspace_id,
        "security.environment_validated",
        f"Environment validation finished with {len(findings)} secret finding(s) and {len(deployment)} deployment finding(s).",
        severity="warning" if findings or deployment else "info",
        metadata={"secret_findings": len(findings), "deployment_findings": len(deployment)},
    )
    return {
        "workspace_id": workspace_id,
        "checked_at": utc_now(),
        "secret_findings": findings,
        "deployment_findings": deployment,
        "values_returned": False,
        "note": "Only reference names and issue classes are returned; secret values are never included.",
    }


def record_credential_access(
    db: Database,
    workspace_id: str,
    *,
    reference: str,
    context: str,
    actor_user_id: str | None = None,
    outcome: str = "used",
    secret_id: str | None = None,
) -> None:
    if not reference:
        return
    if outcome not in ("used", "missing", "denied"):
        outcome = "used"
    try:
        with db.session() as conn:
            if not secret_id:
                row = fetch_one(
                    conn,
                    "SELECT id FROM secret_registry WHERE workspace_id = ? AND reference = ?",
                    (workspace_id, reference),
                )
                secret_id = (row or {}).get("id")
            conn.execute(
                """
                INSERT INTO credential_access_events
                    (workspace_id, secret_id, reference, actor_user_id, context, outcome, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (workspace_id, secret_id, _clean(reference, 120), actor_user_id, _clean(context, 120), outcome, utc_now()),
            )
    except Exception:  # noqa: BLE001 - audit must not break credential use
        return


def list_credential_access(db: Database, workspace_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM credential_access_events WHERE workspace_id = ? ORDER BY id DESC LIMIT ?",
            (workspace_id, max(1, min(500, int(limit)))),
        )
    return [
        {
            "id": row["id"],
            "secret_id": row.get("secret_id"),
            "reference": row.get("reference"),
            "actor_user_id": row.get("actor_user_id"),
            "context": row.get("context"),
            "outcome": row.get("outcome"),
            "created_at": row.get("created_at"),
        }
        for row in rows
    ]


# ---------------------------------------------------------------------------
# Threat map
# ---------------------------------------------------------------------------


def list_threats(db: Database, workspace_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(conn, "SELECT * FROM security_threats WHERE workspace_id = ? ORDER BY CASE risk_rating WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, component", (workspace_id,))
    return [
        {
            "id": row["id"],
            "component": row["component"],
            "risk_rating": row["risk_rating"],
            "existing_protection": row.get("existing_protection", ""),
            "missing_protection": row.get("missing_protection", ""),
            "test_status": row.get("test_status", "not_tested"),
            "last_assessed_at": row.get("last_assessed_at"),
            "remediation_status": row.get("remediation_status", "open"),
            "remediation_notes": row.get("remediation_notes", ""),
            "updated_at": row.get("updated_at"),
        }
        for row in rows
    ]


def update_threat(db: Database, workspace_id: str, threat_id: str, *, actor_user_id: str | None = None, **fields: Any) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM security_threats WHERE id = ? AND workspace_id = ?", (threat_id, workspace_id))
        if not row:
            raise SecurityNotFound("Threat record not found.")
        updates: dict[str, Any] = {}
        if fields.get("risk_rating") is not None:
            if fields["risk_rating"] not in THREAT_RISKS:
                raise SecurityConflict("Unknown risk rating.")
            updates["risk_rating"] = fields["risk_rating"]
        if fields.get("test_status") is not None:
            if fields["test_status"] not in THREAT_TEST_STATUSES:
                raise SecurityConflict("Unknown test status.")
            updates["test_status"] = fields["test_status"]
        if fields.get("remediation_status") is not None:
            if fields["remediation_status"] not in THREAT_REMEDIATION:
                raise SecurityConflict("Unknown remediation status.")
            updates["remediation_status"] = fields["remediation_status"]
        if fields.get("remediation_notes") is not None:
            updates["remediation_notes"] = _clean(fields["remediation_notes"], 2000)
        if fields.get("existing_protection") is not None:
            updates["existing_protection"] = _clean(fields["existing_protection"], 2000)
        if fields.get("missing_protection") is not None:
            updates["missing_protection"] = _clean(fields["missing_protection"], 2000)
        if fields.get("assessed") is not None:
            updates["last_assessed_at"] = utc_now()
        if not updates:
            raise SecurityConflict("No threat fields to update.")
        updates["updated_at"] = utc_now()
        conn.execute(
            f"UPDATE security_threats SET {', '.join(f'{key} = ?' for key in updates)} WHERE id = ? AND workspace_id = ?",
            tuple(updates.values()) + (threat_id, workspace_id),
        )
        append_event(conn, workspace_id, "security.threat_updated", f"Threat record '{row['component']}' was updated.", severity="notice", actor_user_id=actor_user_id, metadata={"threat_id": threat_id})
    return next(item for item in list_threats(db, workspace_id) if item["id"] == threat_id)


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------


def list_reports(db: Database, workspace_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn, "SELECT * FROM security_reports WHERE workspace_id = ? ORDER BY created_at DESC",
            (workspace_id,),
        )
    return [
        {
            "id": row["id"],
            "report_type": row["report_type"],
            "summary": _json(row.get("summary_json"), {}),
            "generated_by": row.get("generated_by"),
            "created_at": row.get("created_at"),
        }
        for row in rows
    ]


def generate_report(db: Database, workspace_id: str, *, report_type: str = "posture", generated_by: str | None = None) -> dict[str, Any]:
    if report_type not in ("posture", "privacy", "access"):
        raise SecurityConflict("Unknown report type.")
    overview_data = overview(db, workspace_id)
    assets = list_assets(db, workspace_id)
    policies = list_policies(db, workspace_id)
    secrets = list_secrets(db, workspace_id)
    threats = list_threats(db, workspace_id)
    privacy = list_privacy_requests(db, workspace_id)
    summary = {
        "report_type": report_type,
        "generated_at": utc_now(),
        "workspace_id": workspace_id,
        "assessment_method": "automated_tests_only",
        "penetration_test_performed": False,
        "overview": overview_data,
        "data_inventory": {
            "total": len(assets),
            "by_classification": {key: sum(1 for item in assets if item["classification"] == key) for key in CLASSIFICATIONS},
            "personal_data_assets": sum(1 for item in assets if item["contains_personal_data"]),
        },
        "retention": {
            "policies": len(policies),
            "enabled": sum(1 for item in policies if item["enabled"]),
        },
        "secrets": {
            "total": len(secrets),
            "configured": sum(1 for item in secrets if item["configured"]),
            "missing": sum(1 for item in secrets if item["status"] == "missing"),
            "exposure_detected": sum(1 for item in secrets if item["exposure_status"] == "detected"),
        },
        "threats": {
            "total": len(threats),
            "untested": sum(1 for item in threats if item["test_status"] == "not_tested"),
            "high_or_critical": sum(1 for item in threats if item["risk_rating"] in ("high", "critical")),
        },
        "privacy_requests": {
            "total": len(privacy),
            "pending": sum(1 for item in privacy if item["status"] in ("pending", "approved")),
            "completed": sum(1 for item in privacy if item["status"] == "completed"),
        },
        "limitations": [
            "No penetration test was performed.",
            "Untested controls remain marked NOT TESTED.",
            "Database encryption at rest and object-storage controls require external infrastructure.",
        ],
    }
    report_id = uuid.uuid4().hex
    with db.session() as conn:
        conn.execute(
            "INSERT INTO security_reports (id, workspace_id, report_type, summary_json, generated_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (report_id, workspace_id, report_type, json.dumps(summary), generated_by, utc_now()),
        )
        append_event(conn, workspace_id, "security.report_generated", f"A {report_type} security report was generated.", severity="notice", actor_user_id=generated_by, metadata={"report_id": report_id})
    return next(item for item in list_reports(db, workspace_id) if item["id"] == report_id)


# ---------------------------------------------------------------------------
# Payment-card safety, upload validation and misc controls
# ---------------------------------------------------------------------------


def _luhn_valid(value: str) -> bool:
    digits = [int(char) for char in value if char.isdigit()]
    if len(digits) < 13 or len(digits) > 19:
        return False
    checksum = 0
    parity = len(digits) % 2
    for index, digit in enumerate(digits):
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        checksum += digit
    return checksum % 10 == 0


def scan_for_payment_card_data(text: str) -> dict[str, Any]:
    """Detect card-like sequences without returning the matched value."""

    value = str(text or "")
    candidates = re.findall(r"\b(?:\d[ -]?){12,18}\d\b", value)
    matches = [candidate for candidate in candidates if _luhn_valid(candidate)]
    cvv_like = re.findall(r"(?i)\b(?:cvv|cvc|security\s*code)\b\s*[:=]?\s*\d{3,4}\b", value)
    return {
        "matches": len(matches) + len(cvv_like),
        "note": "Only a match count is returned; matched values are never echoed.",
    }


UPLOAD_ALLOWED_EXTENSIONS = {
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".txt",
    ".csv",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".zip",
}
UPLOAD_ALLOWED_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
    "text/plain",
    "text/csv",
    "application/zip",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
UPLOAD_MAX_BYTES = 10 * 1024 * 1024

# A declared content type must belong to the extension's family. This prevents a
# renamed executable or a mislabelled image from slipping through a future route.
UPLOAD_TYPE_FAMILIES: dict[str, set[str]] = {
    ".pdf": {"application/pdf"},
    ".png": {"image/png"},
    ".jpg": {"image/jpeg"},
    ".jpeg": {"image/jpeg"},
    ".gif": {"image/gif"},
    ".webp": {"image/webp"},
    ".txt": {"text/plain"},
    ".csv": {"text/csv", "text/plain"},
    ".zip": {"application/zip"},
    ".doc": {"application/msword"},
    ".docx": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
    ".xls": {"application/vnd.ms-excel"},
    ".xlsx": {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
}


def validate_file_upload(filename: str, content_type: str = "", size_bytes: int = 0) -> dict[str, Any]:
    """Conservative validator for any future upload surface.

    This endpoint does not currently exist in the product. The validator is
    provided and unit-tested so a future upload route cannot ship without basic
    path, type, family and size checks. It never scans content for malware.
    """

    name = str(filename or "").strip()
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return {"allowed": False, "reason": "invalid_filename"}
    suffix = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    if suffix not in UPLOAD_ALLOWED_EXTENSIONS:
        return {"allowed": False, "reason": "extension_not_allowed"}
    declared = content_type.split(";")[0].strip().lower() if content_type else ""
    if declared and declared not in UPLOAD_ALLOWED_TYPES:
        return {"allowed": False, "reason": "content_type_not_allowed"}
    if declared and declared not in UPLOAD_TYPE_FAMILIES.get(suffix, set()):
        return {"allowed": False, "reason": "content_type_mismatch"}
    try:
        size = int(size_bytes)
    except (TypeError, ValueError):
        return {"allowed": False, "reason": "invalid_size"}
    if size < 0 or size > UPLOAD_MAX_BYTES:
        return {"allowed": False, "reason": "size_not_allowed"}
    return {
        "allowed": True,
        "reason": "",
        "max_bytes": UPLOAD_MAX_BYTES,
        "note": "Malware scanning requires a separate antivirus service and is not implemented.",
    }
