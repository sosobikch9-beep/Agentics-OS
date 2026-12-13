"""Outcome Assurance (Phase H).

Defines a deliverable, its acceptance criteria, evidence and a verification step.
Verification is deliberately strict:

* An outcome can only become ``verified`` when every required check has passed
  (or been explicitly waived by a human).
* This module never marks a service order delivered and never sends a customer
  message. It records acceptance evidence only; the Phase 7 delivery gates remain
  authoritative.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from ..database import fetch_all, fetch_one, utc_now

OUTCOME_STATUSES = ("draft", "pending_checks", "verified", "failed", "waived")
CHECK_STATUSES = ("pending", "pass", "fail", "waived")


class OutcomeNotFound(LookupError):
    pass


class OutcomeConflict(RuntimeError):
    pass


def _json_list(value: Any) -> list[Any]:
    if isinstance(value, (list, tuple)):
        return list(value)
    try:
        data = json.loads(value or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "service_order_id": row.get("service_order_id"),
        "title": row["title"],
        "description": row.get("description", ""),
        "status": row.get("status", "draft"),
        "acceptance_criteria": _json_list(row.get("acceptance_criteria_json")),
        "verified_by": row.get("verified_by"),
        "verified_at": row.get("verified_at"),
        "created_by": row.get("created_by"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _check_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "outcome_id": row["outcome_id"],
        "criterion": row["criterion"],
        "required": bool(row.get("required", 1)),
        "status": row.get("status", "pending"),
        "evidence_ref": row.get("evidence_ref", ""),
        "checked_by": row.get("checked_by"),
        "created_at": row.get("created_at"),
        "checked_at": row.get("checked_at"),
    }


def create_outcome(
    db,
    workspace_id: str,
    *,
    title: str,
    description: str = "",
    service_order_id: str | None = None,
    acceptance_criteria: list[str] | None = None,
    created_by: str | None = None,
) -> dict[str, Any]:
    cleaned = title.strip()
    if len(cleaned) < 3:
        raise OutcomeConflict("Outcome title must be at least 3 characters.")
    criteria = [str(item).strip() for item in (acceptance_criteria or []) if str(item).strip()]
    now = utc_now()
    outcome_id = uuid.uuid4().hex
    with db.session() as conn:
        if service_order_id:
            order = fetch_one(
                conn,
                "SELECT id FROM service_orders WHERE id = ? AND workspace_id = ?",
                (service_order_id, workspace_id),
            )
            if not order:
                raise OutcomeConflict("Service order not found in this workspace.")
        conn.execute(
            """
            INSERT INTO outcomes
                (id, workspace_id, service_order_id, title, description, status,
                 acceptance_criteria_json, created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?)
            """,
            (
                outcome_id,
                workspace_id,
                service_order_id,
                cleaned[:200],
                description[:4000],
                json.dumps(criteria),
                created_by,
                now,
                now,
            ),
        )
        for criterion in criteria:
            conn.execute(
                """
                INSERT INTO outcome_checks
                    (id, workspace_id, outcome_id, criterion, required, status, created_at)
                VALUES (?, ?, ?, ?, 1, 'pending', ?)
                """,
                (uuid.uuid4().hex, workspace_id, outcome_id, criterion[:300], now),
            )
        row = fetch_one(conn, "SELECT * FROM outcomes WHERE id = ?", (outcome_id,))
    assert row is not None
    return get_outcome(db, workspace_id, row["id"])


def add_check(
    db,
    workspace_id: str,
    outcome_id: str,
    *,
    criterion: str,
    required: bool = True,
) -> dict[str, Any]:
    cleaned = criterion.strip()
    if len(cleaned) < 2:
        raise OutcomeConflict("Criterion must be at least 2 characters.")
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT id FROM outcomes WHERE id = ? AND workspace_id = ?",
            (outcome_id, workspace_id),
        )
        if not row:
            raise OutcomeNotFound("Outcome not found.")
        check_id = uuid.uuid4().hex
        conn.execute(
            """
            INSERT INTO outcome_checks
                (id, workspace_id, outcome_id, criterion, required, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?)
            """,
            (check_id, workspace_id, outcome_id, cleaned[:300], 1 if required else 0, now),
        )
        created = fetch_one(conn, "SELECT * FROM outcome_checks WHERE id = ?", (check_id,))
    assert created is not None
    return _check_public(created)


def record_check(
    db,
    workspace_id: str,
    outcome_id: str,
    check_id: str,
    *,
    status: str,
    evidence_ref: str = "",
    checked_by: str = "owner",
) -> dict[str, Any]:
    if status not in CHECK_STATUSES:
        raise OutcomeConflict(f"Unknown check status '{status}'.")
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM outcome_checks WHERE id = ? AND outcome_id = ? AND workspace_id = ?",
            (check_id, outcome_id, workspace_id),
        )
        if not row:
            raise OutcomeNotFound("Outcome check not found.")
        conn.execute(
            """
            UPDATE outcome_checks
            SET status = ?, evidence_ref = ?, checked_by = ?, checked_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (status, evidence_ref[:2000], checked_by[:120], now, check_id, workspace_id),
        )
        conn.execute(
            "UPDATE outcomes SET status = 'pending_checks', updated_at = ? "
            "WHERE id = ? AND workspace_id = ? AND status IN ('draft','pending_checks')",
            (now, outcome_id, workspace_id),
        )
        updated = fetch_one(conn, "SELECT * FROM outcome_checks WHERE id = ?", (check_id,))
    assert updated is not None
    return _check_public(updated)


def verify(db, workspace_id: str, outcome_id: str, *, verified_by: str = "owner") -> dict[str, Any]:
    with db.session() as conn:
        outcome = fetch_one(
            conn,
            "SELECT * FROM outcomes WHERE id = ? AND workspace_id = ?",
            (outcome_id, workspace_id),
        )
        if not outcome:
            raise OutcomeNotFound("Outcome not found.")
        checks = fetch_all(
            conn,
            "SELECT * FROM outcome_checks WHERE outcome_id = ? AND workspace_id = ?",
            (outcome_id, workspace_id),
        )
        required = [check for check in checks if check.get("required")]
        blockers = [
            check
            for check in required
            if check.get("status") not in ("pass", "waived")
        ]
        if blockers:
            raise OutcomeConflict(
                "Cannot verify the outcome: required checks are not complete "
                f"({', '.join(check['criterion'] for check in blockers[:3])})."
            )
        if not checks:
            raise OutcomeConflict("Cannot verify an outcome that has no acceptance checks.")
        now = utc_now()
        conn.execute(
            """
            UPDATE outcomes
            SET status = 'verified', verified_by = ?, verified_at = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (verified_by[:120], now, now, outcome_id, workspace_id),
        )
    return get_outcome(db, workspace_id, outcome_id)


def fail(db, workspace_id: str, outcome_id: str, *, note: str = "") -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        outcome = fetch_one(
            conn,
            "SELECT id FROM outcomes WHERE id = ? AND workspace_id = ?",
            (outcome_id, workspace_id),
        )
        if not outcome:
            raise OutcomeNotFound("Outcome not found.")
        conn.execute(
            "UPDATE outcomes SET status = 'failed', description = ?, updated_at = ? "
            "WHERE id = ? AND workspace_id = ?",
            (note[:4000], now, outcome_id, workspace_id),
        )
    return get_outcome(db, workspace_id, outcome_id)


def get_outcome(db, workspace_id: str, outcome_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM outcomes WHERE id = ? AND workspace_id = ?",
            (outcome_id, workspace_id),
        )
        if not row:
            raise OutcomeNotFound("Outcome not found.")
        checks = fetch_all(
            conn,
            "SELECT * FROM outcome_checks WHERE outcome_id = ? AND workspace_id = ? ORDER BY created_at",
            (outcome_id, workspace_id),
        )
    data = _public(row)
    data["checks"] = [_check_public(check) for check in checks]
    return data


def list_outcomes(db, workspace_id: str, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    clauses = ["workspace_id = ?"]
    params: list[Any] = [workspace_id]
    if status:
        clauses.append("status = ?")
        params.append(status)
    params.append(max(1, min(300, int(limit))))
    with db.session() as conn:
        rows = fetch_all(
            conn,
            f"SELECT * FROM outcomes WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?",
            tuple(params),
        )
    return [_public(row) for row in rows]


def summary(db, workspace_id: str) -> dict[str, Any]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT status, COUNT(*) AS c FROM outcomes WHERE workspace_id = ? GROUP BY status",
            (workspace_id,),
        )
        check_rows = fetch_all(
            conn,
            "SELECT status, COUNT(*) AS c FROM outcome_checks WHERE workspace_id = ? GROUP BY status",
            (workspace_id,),
        )
    by_status = {row["status"]: int(row["c"]) for row in rows}
    checks = {row["status"]: int(row["c"]) for row in check_rows}
    total = sum(by_status.values())
    verified = by_status.get("verified", 0)
    return {
        "total": total,
        "by_status": by_status,
        "verified": verified,
        "verification_rate": round(verified / total, 4) if total else None,
        "failed": by_status.get("failed", 0),
        "pending_checks": by_status.get("pending_checks", 0),
        "checks": {
            "pending": checks.get("pending", 0),
            "pass": checks.get("pass", 0),
            "fail": checks.get("fail", 0),
            "waived": checks.get("waived", 0),
        },
    }
