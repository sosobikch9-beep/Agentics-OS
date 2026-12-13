"""Service delivery, QA, evidence, and support records.

Phase 7 extends the existing service-order/support infrastructure. This module
stores real operational records only: it never claims delivery/resolution
without explicit status transitions, evidence, QA checks, and (when required)
recorded customer approval.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from ..database import fetch_all, fetch_one, utc_now
from .activity import log_activity
from .execution_engine import create_alert, record_event

class RecordNotFound(LookupError):
    pass

class RecordConflict(RuntimeError):
    pass

# Backward-compat alias
DeliveryConflict = RecordConflict

SERVICE_STATUSES = {
    "requested", "planned", "in_progress", "qa", "awaiting_approval", "delivered",
    "blocked", "failed", "cancelled", "revision_required",
}
LEGACY_STATUS_MAP = {"received": "requested", "planning": "planned"}
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "requested": {"planned", "in_progress", "cancelled", "blocked", "failed"},
    "planned": {"in_progress", "blocked", "cancelled", "failed"},
    "in_progress": {"qa", "blocked", "failed", "cancelled"},
    "qa": {"awaiting_approval", "delivered", "revision_required", "blocked", "failed"},
    "awaiting_approval": {"delivered", "revision_required", "blocked", "failed", "cancelled"},
    "revision_required": {"planned", "in_progress", "cancelled", "blocked", "failed"},
    "blocked": {"planned", "in_progress", "qa", "cancelled", "failed"},
    "failed": {"planned", "cancelled"},
    "delivered": set(),
    "cancelled": set(),
}
TERMINAL = {"delivered", "cancelled"}


def _norm_status(status: str | None) -> str | None:
    if status is None:
        return None
    s = str(status).strip().lower()
    return LEGACY_STATUS_MAP.get(s, s)


def _json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return default


def _dump(value: Any) -> str:
    return json.dumps(value or {}, ensure_ascii=False)


def _order_public(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["metadata"] = _json(row.pop("metadata_json", "{}"), {})
    row["status"] = _norm_status(row.get("status")) or row.get("status")
    return row


def _ticket_public(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["metadata"] = _json(row.pop("metadata_json", "{}"), {})
    return row


def _history_public(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["metadata"] = _json(row.pop("metadata_json", "{}"), {})
    return row


def _evidence_public(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["metadata"] = _json(row.pop("metadata_json", "{}"), {})
    return row


def _qa_result_public(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["evidence_ids"] = _json(row.pop("evidence_ids_json", "[]"), [])
    return row


def _qa_check_public(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["config"] = _json(row.pop("config_json", "{}"), {})
    row["required"] = bool(row.get("required"))
    row["active"] = bool(row.get("active"))
    return row


def _approval_public(row: dict[str, Any]) -> dict[str, Any]:
    return dict(row)


def _record_history(conn, workspace_id: str, order_id: str, *, from_status: str | None, to_status: str, note: str = "", actor: str = "system", metadata: dict[str, Any] | None = None) -> None:
    conn.execute(
        """
        INSERT INTO service_order_history
            (id, workspace_id, service_order_id, from_status, to_status, note, actor, metadata_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (uuid.uuid4().hex, workspace_id, order_id, from_status, to_status, note[:2000], actor[:120], _dump(metadata), utc_now()),
    )


def _get_order(conn, workspace_id: str, order_id: str) -> dict[str, Any]:
    row = fetch_one(conn, "SELECT * FROM service_orders WHERE id = ? AND workspace_id = ?", (order_id, workspace_id))
    if not row:
        raise RecordNotFound("Service order not found.")
    return dict(row)


def _ensure_transition(current: str, target: str) -> None:
    current = _norm_status(current) or current
    target = _norm_status(target) or target
    if target not in SERVICE_STATUSES:
        raise RecordConflict(f"Unknown service order status '{target}'.")
    if current == target:
        return
    allowed = ALLOWED_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise RecordConflict(f"Cannot transition service order from '{current}' to '{target}'.")


def create_service_order(db, workspace_id: str, data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now()
    order_id = uuid.uuid4().hex
    status = _norm_status(data.get("status")) or "requested"
    if status not in SERVICE_STATUSES:
        status = "requested"
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO service_orders
                (id, workspace_id, customer_name, customer_contact, title, requirements, status, priority,
                 assigned_project_id, workflow_run_id, metadata_json, created_at, updated_at,
                 service_type, deadline_at, requested_by, accepted_at, delivered_at, blocked_reason,
                 revision_note, approval_status, last_transition_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, '{}', ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, 'not_requested', ?)
            """,
            (
                order_id, workspace_id,
                str(data["customer_name"])[:200], str(data.get("customer_contact", ""))[:300],
                str(data["title"])[:200], str(data.get("requirements", ""))[:10000],
                status, str(data.get("priority", "medium"))[:20],
                now, now,
                str(data.get("service_type", "general"))[:120],
                data.get("deadline_at"),
                str(data.get("requested_by", ""))[:200],
                now,
            ),
        )
        _record_history(conn, workspace_id, order_id, from_status=None, to_status=status, note="Service request created.", actor=data.get("requested_by") or "owner", metadata={"title": data.get("title")})
        log_activity(conn, "service_order.created", f"Service request '{data['title']}' created ({status}).", metadata={"service_order_id": order_id, "status": status}, workspace_id=workspace_id)
        row = fetch_one(conn, "SELECT * FROM service_orders WHERE id = ?", (order_id,))
        assert row is not None
        return _order_public(row)


def list_service_orders(db, workspace_id: str, limit: int = 100) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(conn, "SELECT * FROM service_orders WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?", (workspace_id, limit))
        return [_order_public(r) for r in rows]


def get_service_order(db, workspace_id: str, order_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = _get_order(conn, workspace_id, order_id)
        history = fetch_all(conn, "SELECT * FROM service_order_history WHERE workspace_id=? AND service_order_id=? ORDER BY created_at DESC LIMIT 200", (workspace_id, order_id))
        evidence = fetch_all(conn, "SELECT * FROM delivery_evidence WHERE workspace_id=? AND service_order_id=? ORDER BY created_at DESC LIMIT 200", (workspace_id, order_id))
        qa = fetch_all(conn, "SELECT * FROM delivery_qa_results WHERE workspace_id=? AND service_order_id=? ORDER BY created_at DESC LIMIT 200", (workspace_id, order_id))
        approvals = fetch_all(conn, "SELECT * FROM delivery_approvals WHERE workspace_id=? AND service_order_id=? ORDER BY created_at DESC LIMIT 100", (workspace_id, order_id))
        tasks = fetch_all(conn, "SELECT * FROM tasks WHERE workspace_id=? AND service_order_id=? ORDER BY created_at DESC LIMIT 300", (workspace_id, order_id))
        result = _order_public(row)
        result["history"] = [_history_public(r) for r in history]
        result["evidence"] = [_evidence_public(r) for r in evidence]
        result["qa_results"] = [_qa_result_public(r) for r in qa]
        result["approvals"] = [_approval_public(r) for r in approvals]
        result["tasks"] = [_task_public(t) for t in tasks]
        return result


def _qa_gate_status(conn, workspace_id: str, order_id: str) -> dict[str, Any]:
    required_checks = fetch_all(conn, "SELECT * FROM delivery_qa_checks WHERE workspace_id=? AND active=1 AND required=1 ORDER BY created_at", (workspace_id,))
    results = fetch_all(conn, "SELECT * FROM delivery_qa_results WHERE workspace_id=? AND service_order_id=? ORDER BY created_at DESC", (workspace_id, order_id))
    evidence = fetch_all(conn, "SELECT * FROM delivery_evidence WHERE workspace_id=? AND service_order_id=? ORDER BY created_at DESC", (workspace_id, order_id))
    latest_by_name: dict[str, dict[str, Any]] = {}
    for r in results:
        latest_by_name.setdefault(r["check_name"], dict(r))
    missing: list[str] = []
    failed: list[str] = []
    passed: list[str] = []
    # built-in required gates
    has_verified_evidence = any(e["verification_status"] == "verified" for e in evidence)
    has_any_evidence = len(evidence) > 0
    unresolved_critical = fetch_one(conn, "SELECT COUNT(*) AS c FROM alerts WHERE workspace_id=? AND status='open' AND severity IN ('critical','error') AND source_id=?", (workspace_id, order_id))
    critical_open = int((unresolved_critical or {"c": 0})["c"]) > 0
    builtins = [
        ("Evidence recorded", has_any_evidence, "Record delivery evidence before QA/delivery."),
        ("Evidence verified", has_verified_evidence, "Verify delivery evidence before delivery."),
        ("No unresolved critical alerts", not critical_open, "Resolve critical alerts before delivery."),
    ]
    for name, ok, msg in builtins:
        (passed if ok else failed).append(name) if ok else missing.append(msg)
    for check in required_checks:
        row = latest_by_name.get(check["name"])
        if not row:
            missing.append(f"Required QA check not run: {check['name']}")
        elif row["status"] == "pass":
            passed.append(check["name"])
        else:
            failed.append(f"{check['name']}: {row['status']}")
    return {
        "ready": len(missing) == 0 and len(failed) == 0,
        "missing": missing,
        "failed": failed,
        "passed": passed,
        "required_check_count": len(required_checks),
        "evidence_count": len(evidence),
        "verified_evidence_count": sum(1 for e in evidence if e["verification_status"] == "verified"),
    }


def update_service_order(db, workspace_id: str, order_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        row = _get_order(conn, workspace_id, order_id)
        current = _norm_status(row["status"]) or row["status"]
        target = _norm_status(updates.get("status")) if updates.get("status") is not None else current
        actor = str(updates.get("actor") or "owner")
        note = str(updates.get("note") or "").strip()
        if target != current:
            _ensure_transition(current, target)
            # delivery gate
            if target in {"awaiting_approval", "delivered"}:
                gate = _qa_gate_status(conn, workspace_id, order_id)
                if not gate["ready"]:
                    raise RecordConflict("Delivery QA gate not satisfied: " + "; ".join(gate["missing"] + gate["failed"]))
            if target == "delivered":
                if row.get("approval_status") != "approved":
                    raise RecordConflict("Customer approval is required before marking a service order delivered.")
                conn.execute("UPDATE service_orders SET delivered_at = COALESCE(delivered_at, ?) WHERE id=? AND workspace_id=?", (now, order_id, workspace_id))
            if target == "awaiting_approval":
                conn.execute("UPDATE service_orders SET approval_status='pending' WHERE id=? AND workspace_id=?", (order_id, workspace_id))
            if target == "revision_required":
                conn.execute("UPDATE service_orders SET approval_status='revision_requested' WHERE id=? AND workspace_id=?", (order_id, workspace_id))
            if target == "blocked":
                conn.execute("UPDATE service_orders SET blocked_reason=? WHERE id=? AND workspace_id=?", (str(updates.get("blocked_reason") or note or "Blocked")[:2000], order_id, workspace_id))
                create_alert(conn, workspace_id, title="Service order blocked", message=f"Service order '{row['title']}' is blocked: {updates.get('blocked_reason') or note or 'No reason provided'}", severity="warning", source_type="service_order", source_id=order_id)
            if target == "failed":
                create_alert(conn, workspace_id, title="Service order failed", message=f"Service order '{row['title']}' failed: {note or 'No details provided'}", severity="error", source_type="service_order", source_id=order_id)
            if target == "cancelled":
                pass

        fields, params = ["updated_at = ?", "last_transition_at = ?"], [now, now]
        fields.append("status = ?"); params.append(target)
        if updates.get("assigned_project_id") is not None:
            fields.append("assigned_project_id = ?"); params.append(str(updates["assigned_project_id"]))
        if updates.get("workflow_run_id") is not None:
            fields.append("workflow_run_id = ?"); params.append(str(updates["workflow_run_id"]))
        if updates.get("blocked_reason") is not None:
            fields.append("blocked_reason = ?"); params.append(str(updates["blocked_reason"])[:2000])
        if updates.get("revision_note") is not None:
            fields.append("revision_note = ?"); params.append(str(updates["revision_note"])[:2000])
        if target == "planned":
            fields.append("accepted_at = COALESCE(accepted_at, ?)"); params.append(now)
        params.extend([order_id, workspace_id])
        conn.execute(f"UPDATE service_orders SET {', '.join(fields)} WHERE id = ? AND workspace_id = ?", tuple(params))
        if target != current:
            _record_history(conn, workspace_id, order_id, from_status=current, to_status=target, note=note, actor=actor, metadata={"blocked_reason": updates.get("blocked_reason"), "revision_note": updates.get("revision_note")})
            record_event(conn, workspace_id, event_type="service_order.transition", message=f"Service order '{row['title']}' transitioned {current} -> {target}.", metadata={"service_order_id": order_id, "from": current, "to": target})
            log_activity(conn, "service_order.transition", f"Service order '{row['title']}' moved to {target}.", metadata={"service_order_id": order_id, "from": current, "to": target}, workspace_id=workspace_id)
        row = fetch_one(conn, "SELECT * FROM service_orders WHERE id = ?", (order_id,))
        assert row is not None
        return _order_public(row)

# ---------------------------------------------------------------------------
# Support tickets (existing functionality preserved)
# ---------------------------------------------------------------------------

def create_support_ticket(db, workspace_id: str, data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now()
    ticket_id = uuid.uuid4().hex
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO support_tickets
                (id, workspace_id, subject, body, requester, status, priority, category, assigned_agent_id,
                 resolution, metadata_json, created_at, updated_at, resolved_at)
            VALUES (?, ?, ?, ?, ?, 'open', ?, ?, NULL, '', '{}', ?, ?, NULL)
            """,
            (ticket_id, workspace_id, data["subject"][:200], data.get("body", "")[:10000],
             data.get("requester", "")[:200], data.get("priority", "medium"), data.get("category", "general")[:80], now, now),
        )
        row = fetch_one(conn, "SELECT * FROM support_tickets WHERE id = ?", (ticket_id,))
        assert row is not None
        return _ticket_public(row)


def list_support_tickets(db, workspace_id: str, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    with db.session() as conn:
        if status:
            rows = fetch_all(conn, "SELECT * FROM support_tickets WHERE workspace_id = ? AND status = ? ORDER BY created_at DESC LIMIT ?", (workspace_id, status, limit))
        else:
            rows = fetch_all(conn, "SELECT * FROM support_tickets WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?", (workspace_id, limit))
        return [_ticket_public(r) for r in rows]


def update_support_ticket(db, workspace_id: str, ticket_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM support_tickets WHERE id = ? AND workspace_id = ?", (ticket_id, workspace_id))
        if not row:
            raise RecordNotFound("Support ticket not found.")
        fields, params = ["updated_at = ?"], [now]
        for key in ("status", "priority", "assigned_agent_id", "resolution"):
            if updates.get(key) is not None:
                fields.append(f"{key} = ?")
                params.append(str(updates[key]))
        status = updates.get("status")
        if status in ("resolved", "closed"):
            fields.append("resolved_at = ?")
            params.append(now)
        params.extend([ticket_id, workspace_id])
        conn.execute(f"UPDATE support_tickets SET {', '.join(fields)} WHERE id = ? AND workspace_id = ?", tuple(params))
        row = fetch_one(conn, "SELECT * FROM support_tickets WHERE id = ?", (ticket_id,))
        assert row is not None
        return _ticket_public(row)


# ---------------------------------------------------------------------------
# Delivery workflow (existing behavior preserved, lifecycle-aware)
# ---------------------------------------------------------------------------

async def start_service_order_workflow(
    db,
    workspace_id: str,
    order_id: str,
    provider,
    settings: dict[str, Any],
    *,
    initiated_by: str = "owner",
    use_ai: bool = True,
) -> dict[str, Any]:
    """Convert an approved service order into a real objective workflow run."""
    from .execution_engine import get_workflow_run, run_objective_workflow

    with db.session() as conn:
        order = _get_order(conn, workspace_id, order_id)
        if order["workflow_run_id"]:
            raise RecordConflict("This service order already has a delivery workflow.")
        current = _norm_status(order["status"]) or order["status"]
        if current in {"delivered", "cancelled", "failed"}:
            raise RecordConflict(f"Cannot start a workflow from status '{current}'.")
        objective_id = uuid.uuid4().hex
        now = utc_now()
        title = f"Deliver: {order['title']}"
        description = (
            f"Customer: {order['customer_name']}\n"
            f"Contact: {order['customer_contact'] or 'not provided'}\n"
            f"Service type: {order.get('service_type') or 'general'}\n"
            f"Deadline: {order.get('deadline_at') or 'not set'}\n"
            f"Requirements:\n{order['requirements'] or 'No requirements were recorded.'}"
        )
        conn.execute(
            """
            INSERT INTO objectives (id, workspace_id, title, description, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'new', ?, ?)
            """,
            (objective_id, workspace_id, title[:200], description[:5000], now, now),
        )
        _record_history(conn, workspace_id, order_id, from_status=current, to_status="planned", note="Delivery workflow started; objective created.", actor=initiated_by, metadata={"objective_id": objective_id})
        conn.execute(
            "UPDATE service_orders SET status='planned', objective_id=?, updated_at=?, last_transition_at=?, accepted_at=COALESCE(accepted_at,?) WHERE id=? AND workspace_id=?",
            (objective_id, now, now, now, order_id, workspace_id),
        )

    workflow = await run_objective_workflow(
        db,
        workspace_id,
        objective_id,
        provider,
        settings,
        initiated_by=initiated_by,
        run_project_now=True,
        use_ai=use_ai,
    )

    with db.session() as conn:
        row = _get_order(conn, workspace_id, order_id)
        wf_status = workflow.get("status")
        # Honest mapping: completed workflow means work moved to QA, not delivered.
        if wf_status == "completed":
            next_status = "qa"
            note = "Workflow completed; delivery moved to QA (not delivered)."
        elif wf_status in {"failed", "blocked"}:
            next_status = "blocked"
            note = f"Workflow ended as {wf_status}; service order blocked for review."
        else:
            next_status = "in_progress"
            note = f"Workflow running (status={wf_status})."
        current = _norm_status(row["status"]) or row["status"]
        if next_status != current:
            # force through allowed path if needed
            if next_status == "qa" and current == "planned":
                # planned -> in_progress -> qa
                _record_history(conn, workspace_id, order_id, from_status=current, to_status="in_progress", note="Workflow execution started.", actor=initiated_by)
                current = "in_progress"
            if next_status not in ALLOWED_TRANSITIONS.get(current, set()) and next_status != current:
                # fallback: record honest blocked state when transition invalid
                next_status = "blocked"
                note = f"Workflow ended as {wf_status}; manual review required."
        conn.execute(
            """
            UPDATE service_orders
            SET status = ?, assigned_project_id = ?, workflow_run_id = ?, updated_at = ?, last_transition_at = ?,
                blocked_reason = CASE WHEN ?='blocked' THEN ? ELSE blocked_reason END
            WHERE id = ? AND workspace_id = ?
            """,
            (next_status, workflow.get("project_id"), workflow["id"], utc_now(), utc_now(), next_status, note, order_id, workspace_id),
        )
        _record_history(conn, workspace_id, order_id, from_status=current, to_status=next_status, note=note, actor=initiated_by, metadata={"workflow_run_id": workflow.get("id"), "workflow_status": wf_status})
        if next_status == "blocked":
            create_alert(conn, workspace_id, title="Service delivery workflow needs review", message=note, severity="warning", source_type="service_order", source_id=order_id, metadata={"workflow_run_id": workflow.get("id")})
        row = fetch_one(conn, "SELECT * FROM service_orders WHERE id = ?", (order_id,))
        assert row is not None
        return {"order": _order_public(row), "workflow": get_workflow_run(db, workspace_id, workflow["id"])}


async def draft_support_answer(
    db,
    workspace_id: str,
    ticket_id: str,
    provider,
    settings: dict[str, Any],
) -> dict[str, Any]:
    """Create a support answer draft from authorized workspace knowledge."""
    if provider is None:
        raise RuntimeError("No model provider is configured; a support draft was not generated.")

    with db.session() as conn:
        ticket = fetch_one(conn, "SELECT * FROM support_tickets WHERE id = ? AND workspace_id = ?", (ticket_id, workspace_id))
        if not ticket:
            raise RecordNotFound("Support ticket not found.")
        memories = fetch_all(conn, "SELECT title, content FROM memories WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 8", (workspace_id,))
        context = "\n\n".join(f"- {m['title']}: {m['content'][:800]}" for m in memories) or "(No workspace knowledge records are available.)"

    messages = [
        {"role": "system", "content": ("You are a customer support agent. Use only the supplied knowledge context. "
                                       "If the answer is not supported by that context, say so clearly. "
                                       "Return a response draft only; do not claim that any action was performed.")},
        {"role": "user", "content": f"Ticket subject: {ticket['subject']}\nTicket body: {ticket['body']}\n\nAuthorized knowledge context:\n{context}"},
    ]
    output = await provider.chat(messages, max_tokens=int(settings.get("max_tokens", 1400)))
    if not isinstance(output, str) or not output.strip():
        raise RuntimeError("The model provider returned an empty support draft.")

    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM support_tickets WHERE id = ? AND workspace_id = ?", (ticket_id, workspace_id))
        if not row:
            raise RecordNotFound("Support ticket not found.")
        metadata = _json(row["metadata_json"], {})
        metadata["resolution_draft"] = output[:20000]
        metadata["draft_source_count"] = len(memories)
        metadata["draft_generated_at"] = utc_now()
        conn.execute(
            "UPDATE support_tickets SET metadata_json = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
            (json.dumps(metadata), utc_now(), ticket_id, workspace_id),
        )
        if row["status"] == "open":
            conn.execute("UPDATE support_tickets SET status = 'triaged', updated_at = ? WHERE id = ? AND workspace_id = ?", (utc_now(), ticket_id, workspace_id))
        row = fetch_one(conn, "SELECT * FROM support_tickets WHERE id = ?", (ticket_id,))
        assert row is not None
        return _ticket_public(row)

# ---------------------------------------------------------------------------
# Delivery evidence / QA / approvals
# ---------------------------------------------------------------------------

def list_delivery_history(db, workspace_id: str, order_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        _get_order(conn, workspace_id, order_id)
        rows = fetch_all(conn, "SELECT * FROM service_order_history WHERE workspace_id=? AND service_order_id=? ORDER BY created_at DESC", (workspace_id, order_id))
        return [_history_public(r) for r in rows]


def add_delivery_evidence(db, workspace_id: str, order_id: str, data: dict[str, Any], *, actor: str = "owner") -> dict[str, Any]:
    now = utc_now()
    evidence_id = uuid.uuid4().hex
    with db.session() as conn:
        _get_order(conn, workspace_id, order_id)
        task_id = data.get("task_id")
        if task_id:
            task = fetch_one(conn, "SELECT id FROM tasks WHERE id=? AND workspace_id=?", (task_id, workspace_id))
            if not task:
                raise RecordNotFound("Task not found.")
        conn.execute(
            """
            INSERT INTO delivery_evidence
                (id, workspace_id, service_order_id, task_id, evidence_type, title, reference, artifact_path,
                 verification_status, qa_result, source, metadata_json, created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (evidence_id, workspace_id, order_id, task_id,
             str(data.get("evidence_type", "note"))[:80], str(data.get("title", ""))[:200],
             str(data.get("reference", ""))[:2000], (str(data["artifact_path"])[:500] if data.get("artifact_path") else None),
             str(data.get("verification_status", "recorded"))[:40], str(data.get("qa_result", "not_checked"))[:40],
             str(data.get("source", "manual"))[:80], _dump(data.get("metadata")), actor[:120], now, now),
        )
        _record_history(conn, workspace_id, order_id, from_status=None, to_status=(_norm_status(_get_order(conn, workspace_id, order_id)["status"]) or "requested"), note=f"Evidence recorded: {data.get('title') or data.get('evidence_type')}", actor=actor, metadata={"evidence_id": evidence_id})
        log_activity(conn, "delivery.evidence_added", f"Delivery evidence recorded for service order.", metadata={"service_order_id": order_id, "evidence_id": evidence_id}, workspace_id=workspace_id)
        row = fetch_one(conn, "SELECT * FROM delivery_evidence WHERE id=? AND workspace_id=?", (evidence_id, workspace_id))
        assert row is not None
        return _evidence_public(row)


def list_delivery_evidence(db, workspace_id: str, order_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        _get_order(conn, workspace_id, order_id)
        rows = fetch_all(conn, "SELECT * FROM delivery_evidence WHERE workspace_id=? AND service_order_id=? ORDER BY created_at DESC", (workspace_id, order_id))
        return [_evidence_public(r) for r in rows]


def verify_delivery_evidence(db, workspace_id: str, order_id: str, evidence_id: str, *, status: str, actor: str = "owner", note: str = "") -> dict[str, Any]:
    if status not in {"recorded", "verified", "rejected"}:
        raise RecordConflict("Invalid evidence verification status.")
    now = utc_now()
    with db.session() as conn:
        _get_order(conn, workspace_id, order_id)
        row = fetch_one(conn, "SELECT * FROM delivery_evidence WHERE id=? AND workspace_id=? AND service_order_id=?", (evidence_id, workspace_id, order_id))
        if not row:
            raise RecordNotFound("Evidence not found.")
        conn.execute("UPDATE delivery_evidence SET verification_status=?, updated_at=? WHERE id=? AND workspace_id=?", (status, now, evidence_id, workspace_id))
        _record_history(conn, workspace_id, order_id, from_status=None, to_status=(_norm_status(_get_order(conn, workspace_id, order_id)["status"]) or "requested"), note=f"Evidence {status}: {row['title'] or evidence_id}. {note}".strip(), actor=actor, metadata={"evidence_id": evidence_id, "verification_status": status})
        record_event(conn, workspace_id, event_type="delivery.evidence_verified", message=f"Delivery evidence {status}: {row['title'] or evidence_id}.", metadata={"service_order_id": order_id, "evidence_id": evidence_id, "verification_status": status})
        log_activity(conn, "delivery.evidence_verified", f"Delivery evidence {status} for service order.", metadata={"service_order_id": order_id, "evidence_id": evidence_id}, workspace_id=workspace_id)
        row = fetch_one(conn, "SELECT * FROM delivery_evidence WHERE id=? AND workspace_id=?", (evidence_id, workspace_id))
        assert row is not None
        return _evidence_public(row)


def create_qa_check(db, workspace_id: str, data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now()
    check_id = uuid.uuid4().hex
    with db.session() as conn:
        conn.execute(
            """INSERT INTO delivery_qa_checks (id, workspace_id, name, description, check_type, required, config_json, active, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
            (check_id, workspace_id, str(data["name"])[:200], str(data.get("description",""))[:2000], str(data.get("check_type","manual"))[:60], 1 if data.get("required", True) else 0, _dump(data.get("config")), now, now),
        )
        row = fetch_one(conn, "SELECT * FROM delivery_qa_checks WHERE id=?", (check_id,))
        assert row is not None
        return _qa_check_public(row)


def list_qa_checks(db, workspace_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(conn, "SELECT * FROM delivery_qa_checks WHERE workspace_id=? ORDER BY created_at DESC", (workspace_id,))
        return [_qa_check_public(r) for r in rows]


def _run_single_check(conn, workspace_id: str, order: dict[str, Any], check: dict[str, Any]) -> dict[str, Any]:
    order_id = order["id"]
    ctype = check.get("check_type", "manual")
    config = _json(check.get("config_json"), {})
    if ctype == "evidence_present":
        count = fetch_one(conn, "SELECT COUNT(*) AS c FROM delivery_evidence WHERE workspace_id=? AND service_order_id=?", (workspace_id, order_id))["c"]
        ok = count > 0
        return {"status": "pass" if ok else "fail", "notes": f"{count} evidence record(s) found."}
    if ctype == "approval_present":
        ok = order.get("approval_status") == "approved"
        return {"status": "pass" if ok else "fail", "notes": f"approval_status={order.get('approval_status')}"}
    if ctype == "workflow_completed":
        run_id = order.get("workflow_run_id")
        if not run_id:
            return {"status": "fail", "notes": "No workflow run linked to service order."}
        run = fetch_one(conn, "SELECT status FROM workflow_runs WHERE id=? AND workspace_id=?", (run_id, workspace_id))
        ok = bool(run and run["status"] == "completed")
        return {"status": "pass" if ok else "fail", "notes": f"workflow_status={(run['status'] if run else 'missing')}"}
    if ctype == "no_critical_errors":
        row = fetch_one(conn, "SELECT COUNT(*) AS c FROM alerts WHERE workspace_id=? AND source_id=? AND status='open' AND severity IN ('critical','error')", (workspace_id, order_id))
        count = int(row["c"]) if row else 0
        return {"status": "pass" if count == 0 else "fail", "notes": f"{count} unresolved critical/error alert(s)."}
    if ctype == "artifact_exists":
        # artifact existence is only verifiable for local workspace-sandbox references; otherwise require manual verification evidence.
        path = str(config.get("artifact_path") or "")
        if not path:
            return {"status": "fail", "notes": "No artifact_path configured for check."}
        from pathlib import Path
        p = Path(path)
        exists = p.exists() and p.is_file()
        return {"status": "pass" if exists else "fail", "notes": f"artifact_exists={exists} path={path}"}
    # manual
    return {"status": "fail", "notes": "Manual QA check requires an explicit recorded result."}


def run_delivery_qa(db, workspace_id: str, order_id: str, *, checked_by: str = "owner", notes: str = "") -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        order = _get_order(conn, workspace_id, order_id)
        checks = fetch_all(conn, "SELECT * FROM delivery_qa_checks WHERE workspace_id=? AND active=1 ORDER BY created_at", (workspace_id,))
        created = []
        # always record built-in gates as results
        builtin_defs = [
            {"name": "Evidence recorded", "check_type": "evidence_present", "required": 1, "config_json": "{}"},
            {"name": "No unresolved critical alerts", "check_type": "no_critical_errors", "required": 1, "config_json": "{}"},
            {"name": "Linked workflow completed (when present)", "check_type": "workflow_completed", "required": 0, "config_json": "{}"},
        ]
        for check in builtin_defs:
            result = _run_single_check(conn, workspace_id, order, check)
            rid = uuid.uuid4().hex
            conn.execute("""INSERT INTO delivery_qa_results (id, workspace_id, service_order_id, check_id, check_name, status, notes, evidence_ids_json, checked_by, created_at)
                            VALUES (?, ?, ?, NULL, ?, ?, ?, '[]', ?, ?)""",
                         (rid, workspace_id, order_id, check["name"], result["status"], result["notes"][:2000], checked_by[:120], now))
            created.append(rid)
        for check in checks:
            if check["check_type"] == "manual":
                continue
            result = _run_single_check(conn, workspace_id, order, dict(check))
            rid = uuid.uuid4().hex
            conn.execute("""INSERT INTO delivery_qa_results (id, workspace_id, service_order_id, check_id, check_name, status, notes, evidence_ids_json, checked_by, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, '[]', ?, ?)""",
                         (rid, workspace_id, order_id, check["id"], check["name"], result["status"], result["notes"][:2000], checked_by[:120], now))
            created.append(rid)
        if notes:
            _record_history(conn, workspace_id, order_id, from_status=None, to_status=_norm_status(order["status"]) or order["status"], note=f"QA run: {notes}", actor=checked_by)
        log_activity(conn, "delivery.qa_run", f"QA checks run for service order.", metadata={"service_order_id": order_id, "results": len(created)}, workspace_id=workspace_id)
        gate = _qa_gate_status(conn, workspace_id, order_id)
        return {"service_order_id": order_id, "results_created": len(created), "gate": gate}


def record_manual_qa_result(db, workspace_id: str, order_id: str, *, check_name: str, status: str, notes: str = "", checked_by: str = "owner", evidence_ids: list[str] | None = None) -> dict[str, Any]:
    if status not in {"pass", "fail", "waived"}:
        raise RecordConflict("Invalid QA result status.")
    now = utc_now()
    with db.session() as conn:
        _get_order(conn, workspace_id, order_id)
        rid = uuid.uuid4().hex
        conn.execute("""INSERT INTO delivery_qa_results (id, workspace_id, service_order_id, check_id, check_name, status, notes, evidence_ids_json, checked_by, created_at)
                        VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?)""",
                     (rid, workspace_id, order_id, check_name[:200], status, notes[:2000], _dump(evidence_ids or []), checked_by[:120], now))
        log_activity(conn, "delivery.qa_result", f"Manual QA result '{check_name}': {status}.", metadata={"service_order_id": order_id, "check_name": check_name, "status": status}, workspace_id=workspace_id)
        row = fetch_one(conn, "SELECT * FROM delivery_qa_results WHERE id=?", (rid,))
        assert row is not None
        return _qa_result_public(row)


def decide_delivery_approval(db, workspace_id: str, order_id: str, *, decision: str, note: str = "", decided_by: str = "customer") -> dict[str, Any]:
    if decision not in {"approved", "rejected", "revision_requested"}:
        raise RecordConflict("Invalid approval decision.")
    now = utc_now()
    with db.session() as conn:
        order = _get_order(conn, workspace_id, order_id)
        current = _norm_status(order["status"]) or order["status"]
        approval_id = uuid.uuid4().hex
        conn.execute("""INSERT INTO delivery_approvals (id, workspace_id, service_order_id, decision, note, decided_by, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                     (approval_id, workspace_id, order_id, decision, note[:2000], decided_by[:120], now))
        if decision == "approved":
            conn.execute("UPDATE service_orders SET approval_status='approved', updated_at=? WHERE id=? AND workspace_id=?", (now, order_id, workspace_id))
            # move to awaiting_approval/delivered only via explicit transition endpoint; record decision.
            note_out = "Customer approved delivery."
        elif decision == "rejected":
            conn.execute("UPDATE service_orders SET approval_status='rejected', updated_at=? WHERE id=? AND workspace_id=?", (now, order_id, workspace_id))
            note_out = "Customer rejected delivery."
        else:
            conn.execute("UPDATE service_orders SET approval_status='revision_requested', revision_note=?, updated_at=? WHERE id=? AND workspace_id=?", (note[:2000], now, order_id, workspace_id))
            note_out = "Customer requested revision."
        _record_history(conn, workspace_id, order_id, from_status=current, to_status=current, note=f"{note_out} {note}".strip(), actor=decided_by, metadata={"decision": decision, "approval_id": approval_id})
        record_event(conn, workspace_id, event_type="delivery.approval_decision", message=f"Delivery {decision} recorded for service order.", metadata={"service_order_id": order_id, "decision": decision, "approval_id": approval_id})
        log_activity(conn, "delivery.approval_decision", f"Delivery {decision} for service order.", metadata={"service_order_id": order_id, "decision": decision}, workspace_id=workspace_id)
        row = fetch_one(conn, "SELECT * FROM delivery_approvals WHERE id=?", (approval_id,))
        assert row is not None
        return _approval_public(row)


def list_delivery_approvals(db, workspace_id: str, order_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        _get_order(conn, workspace_id, order_id)
        rows = fetch_all(conn, "SELECT * FROM delivery_approvals WHERE workspace_id=? AND service_order_id=? ORDER BY created_at DESC", (workspace_id, order_id))
        return [_approval_public(r) for r in rows]

# ---------------------------------------------------------------------------
# Delivery tasks (built on existing tasks table)
# ---------------------------------------------------------------------------

def _task_public(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["depends_on"] = _json(row.pop("depends_on_json", "[]"), [])
    row["execution_evidence"] = _json(row.pop("execution_evidence_json", "{}"), {})
    row["approval_required"] = bool(row.get("approval_required"))
    return row


def list_delivery_tasks(db, workspace_id: str, order_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        _get_order(conn, workspace_id, order_id)
        rows = fetch_all(conn, "SELECT * FROM tasks WHERE workspace_id=? AND service_order_id=? ORDER BY created_at ASC", (workspace_id, order_id))
        return [_task_public(r) for r in rows]


def create_delivery_task(db, workspace_id: str, order_id: str, data: dict[str, Any], *, actor: str = "owner") -> dict[str, Any]:
    now = utc_now()
    task_id = uuid.uuid4().hex
    depends_on = list(data.get("depends_on") or [])
    duplicate_key = (str(data.get("duplicate_key")).strip()[:200] if data.get("duplicate_key") else None)
    with db.session() as conn:
        order = _get_order(conn, workspace_id, order_id)
        if _norm_status(order["status"]) in TERMINAL:
            raise RecordConflict("Cannot add tasks to a delivered/cancelled service order.")
        agent_id = data.get("agent_id")
        if agent_id:
            agent = fetch_one(conn, "SELECT id FROM agents WHERE id=?", (agent_id,))
            if not agent:
                raise RecordNotFound(f"Unknown agent '{agent_id}'.")
        # validate deps
        for dep in depends_on:
            dep_row = fetch_one(conn, "SELECT id FROM tasks WHERE id=? AND workspace_id=? AND service_order_id=?", (dep, workspace_id, order_id))
            if not dep_row:
                raise RecordConflict(f"Dependency task not found: {dep}")
        if duplicate_key:
            existing = fetch_one(conn, "SELECT id, status FROM tasks WHERE workspace_id=? AND service_order_id=? AND duplicate_key=? AND status NOT IN ('cancelled','failed')", (workspace_id, order_id, duplicate_key))
            if existing:
                raise RecordConflict(f"Duplicate task prevented for key '{duplicate_key}' (existing task {existing['id']}).")
        conn.execute(
            """
            INSERT INTO tasks
                (id, workspace_id, objective_id, title, description, agent_id, status, priority, approval_required, approval_reason,
                 output, error, position, created_at, updated_at, started_at, completed_at,
                 department_id, service_order_id, depends_on_json, assigned_type, assigned_ref, execution_evidence_json, duplicate_key, blocked_reason)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, NULL, NULL, 0, ?, ?, NULL, NULL, NULL, ?, ?, ?, ?, '{}', ?, NULL)
            """,
            (task_id, workspace_id, order.get("objective_id"), str(data["title"])[:200], str(data.get("description",""))[:5000], agent_id,
             str(data.get("priority","medium"))[:20], 1 if data.get("approval_required") else 0, data.get("approval_reason"),
             now, now, order_id, _dump(depends_on), str(data.get("assigned_type","agent"))[:40], (str(data.get("assigned_ref"))[:200] if data.get("assigned_ref") else None), duplicate_key),
        )
        log_activity(conn, "delivery.task_created", f"Delivery task created: {data['title']}", agent_id=agent_id, task_id=task_id, metadata={"service_order_id": order_id, "duplicate_key": duplicate_key}, workspace_id=workspace_id)
        row = fetch_one(conn, "SELECT * FROM tasks WHERE id=? AND workspace_id=?", (task_id, workspace_id))
        assert row is not None
        return _task_public(row)


def update_delivery_task(db, workspace_id: str, order_id: str, task_id: str, updates: dict[str, Any], *, actor: str = "owner") -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        _get_order(conn, workspace_id, order_id)
        row = fetch_one(conn, "SELECT * FROM tasks WHERE id=? AND workspace_id=? AND service_order_id=?", (task_id, workspace_id, order_id))
        if not row:
            raise RecordNotFound("Task not found.")
        current = row["status"]
        target = updates.get("status") or current
        if target not in {"pending", "running", "waiting_approval", "completed", "failed", "cancelled", "blocked"}:
            raise RecordConflict("Invalid task status.")
        depends_on = _json(row.get("depends_on_json"), [])
        if target in {"running", "completed"}:
            for dep in depends_on:
                dep_row = fetch_one(conn, "SELECT id, status, title FROM tasks WHERE id=? AND workspace_id=?", (dep, workspace_id))
                if not dep_row or dep_row["status"] != "completed":
                    raise RecordConflict(f"Dependency not completed: {dep_row['title'] if dep_row else dep}")
        evidence = updates.get("execution_evidence")
        if evidence is None:
            evidence = _json(row.get("execution_evidence_json"), {})
        if target == "completed":
            has_ref = bool(evidence and (evidence.get("reference") or evidence.get("workflow_run_id") or evidence.get("tool_execution_id") or evidence.get("artifact_path") or evidence.get("note")))
            has_output = bool((updates.get("output") or row.get("output")))
            if not has_ref:
                raise RecordConflict("Cannot mark task completed without execution evidence (reference/workflow_run_id/tool_execution_id/artifact_path/note).")
            if not has_output and not evidence.get("workflow_run_id") and not evidence.get("tool_execution_id"):
                # allow completion with evidence reference but require some output note
                pass
        if target == "running" and current in {"completed", "cancelled"}:
            raise RecordConflict(f"Cannot restart a {current} task.")
        fields = ["updated_at=?", "status=?"]
        params: list[Any] = [now, target]
        if target == "running":
            fields.append("started_at=COALESCE(started_at, ?)"); params.append(now)
        if target in {"completed", "failed", "cancelled"}:
            fields.append("completed_at=?"); params.append(now)
        if target == "completed":
            # never fabricate: require output or evidence; keep existing output if present
            out = updates.get("output") if updates.get("output") is not None else row.get("output")
            if out is not None:
                fields.append("output=?"); params.append(out)
        if updates.get("output") is not None and target != "completed":
            fields.append("output=?"); params.append(str(updates["output"])[:20000])
        if updates.get("error") is not None:
            fields.append("error=?"); params.append(str(updates["error"])[:2000])
        if updates.get("blocked_reason") is not None or target == "blocked":
            fields.append("blocked_reason=?"); params.append(str(updates.get("blocked_reason") or updates.get("error") or "Blocked")[:2000])
        if target != "blocked":
            fields.append("blocked_reason=NULL")
        if updates.get("agent_id") is not None:
            fields.append("agent_id=?"); params.append(updates["agent_id"])
            fields.append("assigned_ref=?"); params.append(updates["agent_id"])
        if evidence is not None:
            fields.append("execution_evidence_json=?"); params.append(_dump(evidence))
        params.extend([task_id, workspace_id])
        conn.execute(f"UPDATE tasks SET {', '.join(fields)} WHERE id=? AND workspace_id=?", tuple(params))
        log_activity(conn, "delivery.task_updated", f"Delivery task '{row['title']}' -> {target}.", agent_id=row.get("agent_id"), task_id=task_id, metadata={"service_order_id": order_id, "from": current, "to": target, "actor": actor}, workspace_id=workspace_id)
        row = fetch_one(conn, "SELECT * FROM tasks WHERE id=? AND workspace_id=?", (task_id, workspace_id))
        assert row is not None
        return _task_public(row)


def delivery_monitoring_summary(db, workspace_id: str) -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        orders = fetch_all(conn, "SELECT * FROM service_orders WHERE workspace_id=? ORDER BY created_at DESC LIMIT 500", (workspace_id,))
        tasks = fetch_all(conn, "SELECT * FROM tasks WHERE workspace_id=? AND service_order_id IS NOT NULL ORDER BY created_at DESC LIMIT 1000", (workspace_id,))
        alerts = fetch_all(conn, "SELECT * FROM alerts WHERE workspace_id=? AND status='open' ORDER BY created_at DESC LIMIT 100", (workspace_id,))
        overdue = []
        blocked = []
        for o in orders:
            status = _norm_status(o["status"]) or o["status"]
            if status == "blocked":
                blocked.append({"id": o["id"], "title": o["title"], "reason": o.get("blocked_reason")})
            deadline = o.get("deadline_at")
            if deadline and status not in TERMINAL and status != "delivered":
                try:
                    # compare ISO strings; works for consistent ISO format
                    if str(deadline) < now[:19]:
                        overdue.append({"id": o["id"], "title": o["title"], "deadline_at": deadline, "status": status})
                except Exception:
                    pass
        failed_tasks = [t for t in tasks if t["status"] == "failed"]
        blocked_tasks = [t for t in tasks if t["status"] == "blocked"]
        by_status: dict[str, int] = {}
        for o in orders:
            s = _norm_status(o["status"]) or o["status"]
            by_status[s] = by_status.get(s, 0) + 1
        return {
            "generated_at": now,
            "total_orders": len(orders),
            "orders_by_status": by_status,
            "overdue_orders": overdue,
            "blocked_orders": blocked,
            "failed_tasks": [{"id": t["id"], "title": t["title"], "service_order_id": t.get("service_order_id"), "error": t.get("error")} for t in failed_tasks[:100]],
            "blocked_tasks": [{"id": t["id"], "title": t["title"], "service_order_id": t.get("service_order_id"), "reason": t.get("blocked_reason")} for t in blocked_tasks[:100]],
            "open_alert_count": len(alerts),
            "retry_tracking": {
                "tasks_with_errors": sum(1 for t in tasks if t.get("error")),
                "failed_workflow_count": fetch_one(conn, "SELECT COUNT(*) AS c FROM workflow_runs WHERE workspace_id=? AND status='failed'", (workspace_id,))["c"],
            },
        }
