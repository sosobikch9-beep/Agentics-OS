"""Automation template runner built on the existing execution layer.

This is a thin orchestration layer, not a second workflow engine:

* runs live in ``workflow_runs`` and steps in ``workflow_steps``;
* every step calls :func:`backend.services.tool_registry.execute_tool`, so
  permissions, autonomy policy and tool auditing are enforced in one place;
* events go to ``execution_events`` and failures create ``alerts``.

No template sends external messages. Draft/follow-up outputs always report
``sent: False``.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from ..database import Database, IntegrityError, fetch_all, fetch_one, utc_now
from ..services.activity import log_activity
from ..services.autonomy import get_policy
from ..services.execution_engine import (
    TERMINAL_RUN_STATUSES,
    WorkflowNotFound,
    _create_step,
    _run_public,
    _set_run_status,
    _set_step_status,
    create_alert,
    create_workflow_run,
    find_run_by_idempotency,
    get_workflow_run,
    record_event,
)
from ..services.tool_registry import ToolDenied, ToolExecutionError, execute_tool
from .templates import (
    AutomationTemplate,
    TemplateNotFound,
    get_template,
    parse_payload,
)

TERMINAL_STEP_STATUSES = {"completed", "failed", "cancelled", "blocked", "skipped"}


class WorkflowConflict(RuntimeError):
    pass


def _loads(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return fallback


def _cancel_pending_steps(conn, run_id: str, reason: str) -> None:
    now = utc_now()
    rows = fetch_all(
        conn,
        "SELECT id FROM workflow_steps WHERE run_id = ? AND status = 'pending'",
        (run_id,),
    )
    for row in rows:
        conn.execute(
            "UPDATE workflow_steps SET status = 'cancelled', error = ?, completed_at = ?, updated_at = ? "
            "WHERE id = ?",
            (reason, now, now, row["id"]),
        )


def _run_row(conn, workspace_id: str, run_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        "SELECT * FROM workflow_runs WHERE id = ? AND workspace_id = ?",
        (run_id, workspace_id),
    )
    if not row:
        raise WorkflowNotFound("Workflow run not found.")
    return row


def _require_template_run(row: dict[str, Any]) -> str:
    template_id = str(row.get("template_id") or "").strip()
    if not template_id:
        raise WorkflowConflict("This workflow run is not an automation template run.")
    return template_id


def create_automation_run(
    db: Database,
    workspace_id: str,
    template_id: str,
    *,
    input_data: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    initiated_by: str = "owner",
) -> dict[str, Any]:
    """Create a template workflow instance (does not execute it)."""

    template = get_template(template_id)
    parsed_input, parsed_config = parse_payload(template_id, input_data, config)
    key = str(idempotency_key or parsed_input.get("idempotency_key") or "").strip() or None

    if key:
        existing = find_run_by_idempotency(db, workspace_id, template_id, key)
        if existing:
            return {
                **get_workflow_run(db, workspace_id, existing["id"]),
                "duplicate": True,
                "duplicate_prevented": True,
            }

    try:
        run = create_workflow_run(
            db,
            workspace_id,
            workflow_type=f"automation.{template.template_id}",
            name=f"{template.name} v{template.version}",
            input_data=parsed_input,
            initiated_by=initiated_by,
            template_id=template.template_id,
            template_version=template.version,
            idempotency_key=key,
            config=parsed_config,
        )
    except (sqlite3.IntegrityError, IntegrityError):
        # Unique index is the final guard for concurrent duplicate requests.
        existing = find_run_by_idempotency(db, workspace_id, template_id, key) if key else None
        if existing:
            return {
                **get_workflow_run(db, workspace_id, existing["id"]),
                "duplicate": True,
                "duplicate_prevented": True,
            }
        raise

    with db.session() as conn:
        for position, step in enumerate(template.steps, start=1):
            _create_step(
                conn,
                workspace_id,
                run["id"],
                name=step.name,
                step_type="automation.tool",
                position=position,
                input_data={"step_key": step.key},
                tool_name=step.tool_name,
                max_attempts=max(1, int(step.max_attempts)),
                requires_approval=1 if step.requires_approval else 0,
            )
        record_event(
            conn,
            workspace_id,
            run_id=run["id"],
            event_type="workflow.configured",
            message=f"Automation template '{template.template_id}' v{template.version} configured with {len(template.steps)} steps.",
            metadata={"template_id": template.template_id, "template_version": template.version},
        )
    return {**get_workflow_run(db, workspace_id, run["id"]), "duplicate": False, "duplicate_prevented": False}


def execute_automation_run(
    db: Database,
    workspace_id: str,
    run_id: str,
    *,
    approved: bool = False,
) -> dict[str, Any]:
    """Execute a template run step by step through the existing tool registry."""

    with db.session() as conn:
        row = _run_row(conn, workspace_id, run_id)
        template_id = _require_template_run(row)
        if row["status"] in TERMINAL_RUN_STATUSES:
            raise WorkflowConflict(
                f"Workflow run is already {row['status']} and cannot be executed again."
            )
        try:
            template = get_template(template_id)
        except TemplateNotFound as exc:
            raise WorkflowConflict(str(exc)) from exc
        inputs = _loads(row.get("input_json"), {})
        config = _loads(row.get("config_json"), {})
        policy = get_policy(conn, workspace_id)
        steps = fetch_all(
            conn,
            "SELECT * FROM workflow_steps WHERE run_id = ? AND workspace_id = ? ORDER BY position, created_at",
            (run_id, workspace_id),
        )

    if not steps:
        raise WorkflowConflict("Workflow run has no steps; recreate the automation instance.")

    # Preload outputs of already-completed steps so a resumed run can continue.
    outputs: dict[str, Any] = {}
    for step in steps:
        if step["status"] == "completed":
            key = (_loads(step.get("input_json"), {}) or {}).get("step_key")
            if key:
                outputs[key] = _loads(step.get("output_json"), {})

    with db.session() as conn:
        was_paused = row["status"] == "paused"
        _set_run_status(conn, run_id, "running")
        conn.execute("UPDATE workflow_runs SET paused_at = NULL WHERE id = ?", (run_id,))
        record_event(
            conn,
            workspace_id,
            run_id=run_id,
            event_type="workflow.resumed" if was_paused else "workflow.started",
            message="Automation workflow resumed." if was_paused else "Automation workflow started.",
            metadata={"template_id": template.template_id},
        )
        log_activity(
            conn,
            "automation.started",
            f"Automation '{template.name}' started.",
            metadata={"workflow_run_id": run_id, "template_id": template.template_id},
            workspace_id=workspace_id,
        )

    max_retries = int(policy.get("max_auto_retries") or 0)
    global_attempt_cap = 1 + max(0, min(max_retries, 5))
    stopped: str | None = None

    for step in steps:
        if step["status"] in TERMINAL_STEP_STATUSES:
            continue

        # Stop between steps if the operator paused or cancelled the run.
        with db.session() as conn:
            current = _run_row(conn, workspace_id, run_id)
            if current.get("cancel_requested_at") or current["status"] == "cancelled":
                _cancel_pending_steps(conn, run_id, "Cancelled by operator.")
                _set_run_status(
                    conn,
                    run_id,
                    "cancelled",
                    error="Cancelled by operator.",
                    output={"template_id": template.template_id, "cancelled": True, "external_sent": False},
                )
                record_event(
                    conn,
                    workspace_id,
                    run_id=run_id,
                    level="warning",
                    event_type="workflow.cancelled",
                    message="Automation workflow cancelled by operator.",
                )
                return get_workflow_run(db, workspace_id, run_id)
            if current["status"] == "paused":
                record_event(
                    conn,
                    workspace_id,
                    run_id=run_id,
                    level="info",
                    event_type="workflow.paused",
                    message="Automation workflow paused between steps.",
                )
                return get_workflow_run(db, workspace_id, run_id)
            _set_run_status(conn, run_id, "running")

        step_key = (_loads(step.get("input_json"), {}) or {}).get("step_key")
        template_step = template.steps_by_key.get(str(step_key or ""))
        if not template_step:
            with db.session() as conn:
                _set_step_status(conn, step["id"], "failed", error="Step definition is missing from the template.")
                record_event(
                    conn,
                    workspace_id,
                    run_id=run_id,
                    step_id=step["id"],
                    level="error",
                    event_type="step.failed",
                    message=f"Unknown step '{step_key}'.",
                )
                create_alert(
                    conn,
                    workspace_id,
                    title="Automation step definition missing",
                    message=f"Step '{step_key}' is not defined in template '{template.template_id}'.",
                    severity="error",
                    source_type="automation_step",
                    source_id=run_id,
                )
            stopped = "failed"
            break

        context = {
            "template_id": template.template_id,
            "input": inputs,
            "config": config,
            "outputs": outputs,
        }
        try:
            arguments = template_step.build_args(context)
        except Exception as exc:  # defensive: a malformed build must not be silent
            arguments = {}
            with db.session() as conn:
                _set_step_status(conn, step["id"], "failed", error=f"Could not build step arguments: {exc}")
                record_event(
                    conn,
                    workspace_id,
                    run_id=run_id,
                    step_id=step["id"],
                    level="error",
                    event_type="step.failed",
                    message=f"Could not build arguments for step '{step_key}'.",
                )
            stopped = "failed"
            break

        with db.session() as conn:
            conn.execute(
                "UPDATE workflow_steps SET input_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps({"step_key": template_step.key, "arguments": arguments}, ensure_ascii=False), utc_now(), step["id"]),
            )

        allowed_attempts = max(1, min(int(template_step.max_attempts or 1), global_attempt_cap))
        outcome: str | None = None
        last_error = ""
        for attempt in range(1, allowed_attempts + 1):
            with db.session() as conn:
                _set_step_status(conn, step["id"], "running", increment_attempt=True)
                record_event(
                    conn,
                    workspace_id,
                    run_id=run_id,
                    step_id=step["id"],
                    event_type="step.attempt",
                    message=f"Executing '{template_step.name}' (attempt {attempt}/{allowed_attempts}).",
                    metadata={"tool": template_step.tool_name, "attempt": attempt, "max_attempts": allowed_attempts},
                )
            try:
                result = execute_tool(
                    db,
                    workspace_id,
                    template_step.tool_name,
                    arguments,
                    initiated_by=str(row.get("initiated_by") or "owner"),
                    workflow_run_id=run_id,
                    workflow_step_id=step["id"],
                    approved=approved,
                )
            except ToolDenied as exc:
                last_error = str(exc)
                with db.session() as conn:
                    _set_step_status(conn, step["id"], "blocked", error=last_error)
                    record_event(
                        conn,
                        workspace_id,
                        run_id=run_id,
                        step_id=step["id"],
                        level="error",
                        event_type="step.blocked",
                        message=f"'{template_step.name}' blocked by policy: {last_error}",
                    )
                    create_alert(
                        conn,
                        workspace_id,
                        title=f"Automation blocked: {template_step.name}",
                        message=last_error,
                        severity="warning",
                        source_type="automation_step",
                        source_id=run_id,
                        metadata={"step_key": template_step.key, "tool": template_step.tool_name},
                    )
                outcome = "blocked"
                break
            except ToolExecutionError as exc:
                last_error = str(exc)
                if attempt < allowed_attempts:
                    with db.session() as conn:
                        record_event(
                            conn,
                            workspace_id,
                            run_id=run_id,
                            step_id=step["id"],
                            level="warning",
                            event_type="step.retrying",
                            message=f"'{template_step.name}' failed and will retry: {last_error}",
                            metadata={"attempt": attempt, "max_attempts": allowed_attempts},
                        )
                    continue
                with db.session() as conn:
                    _set_step_status(conn, step["id"], "failed", error=last_error)
                    record_event(
                        conn,
                        workspace_id,
                        run_id=run_id,
                        step_id=step["id"],
                        level="error",
                        event_type="step.failed",
                        message=f"'{template_step.name}' failed after {allowed_attempts} attempt(s): {last_error}",
                    )
                    create_alert(
                        conn,
                        workspace_id,
                        title=f"Automation step failed: {template_step.name}",
                        message=last_error,
                        severity="error",
                        source_type="automation_step",
                        source_id=run_id,
                        metadata={"step_key": template_step.key, "tool": template_step.tool_name},
                    )
                outcome = "failed"
                break
            except Exception as exc:  # unexpected, but record honestly
                last_error = f"{type(exc).__name__}: {exc}"
                with db.session() as conn:
                    _set_step_status(conn, step["id"], "failed", error=last_error)
                    record_event(
                        conn,
                        workspace_id,
                        run_id=run_id,
                        step_id=step["id"],
                        level="error",
                        event_type="step.failed",
                        message=f"'{template_step.name}' raised an unexpected error: {last_error}",
                    )
                    create_alert(
                        conn,
                        workspace_id,
                        title=f"Automation step failed: {template_step.name}",
                        message=last_error,
                        severity="error",
                        source_type="automation_step",
                        source_id=run_id,
                        metadata={"step_key": template_step.key, "tool": template_step.tool_name},
                    )
                outcome = "failed"
                break

            output = result.get("output") if isinstance(result, dict) else {}
            outputs[template_step.key] = output or {}
            with db.session() as conn:
                _set_step_status(conn, step["id"], "completed", output=output or {})
                record_event(
                    conn,
                    workspace_id,
                    run_id=run_id,
                    step_id=step["id"],
                    event_type="step.completed",
                    message=f"'{template_step.name}' completed.",
                    metadata={"tool": template_step.tool_name},
                )
                if isinstance(output, dict) and output.get("escalated"):
                    create_alert(
                        conn,
                        workspace_id,
                        title=f"Automation escalated: {template_step.name}",
                        message=str(output.get("reason") or "A human review is required."),
                        severity="warning",
                        source_type="automation_step",
                        source_id=run_id,
                        metadata={"step_key": template_step.key, "escalated": True},
                    )
                    record_event(
                        conn,
                        workspace_id,
                        run_id=run_id,
                        step_id=step["id"],
                        level="warning",
                        event_type="step.escalated",
                        message=str(output.get("reason") or "Step escalated for human review."),
                    )
            outcome = "completed"
            break

        if outcome in ("blocked", "failed"):
            stopped = outcome
            break

    final_status = "completed"
    error: str | None = None
    if stopped == "blocked":
        final_status = "blocked"
        error = "One or more automation steps were blocked by workspace policy."
    elif stopped == "failed":
        final_status = "failed"
        error = "One or more automation steps failed."

    with db.session() as conn:
        current = _run_row(conn, workspace_id, run_id)
        if current.get("cancel_requested_at") or current["status"] == "cancelled":
            _cancel_pending_steps(conn, run_id, "Cancelled by operator.")
            final_status = "cancelled"
            error = "Cancelled by operator."
        else:
            _cancel_pending_steps(conn, run_id, "Cancelled because the workflow stopped early.")
        status_rows = fetch_all(conn, "SELECT id, position, name, status FROM workflow_steps WHERE run_id = ? ORDER BY position", (run_id,))
        summary = {
            "template_id": template.template_id,
            "template_version": template.version,
            "external_sent": False,
            "sends_messages": False,
            "steps": [
                {"position": s["position"], "name": s["name"], "status": s["status"]}
                for s in status_rows
            ],
        }
        _set_run_status(conn, run_id, final_status, error=error, output=summary)
        record_event(
            conn,
            workspace_id,
            run_id=run_id,
            level="info" if final_status == "completed" else "warning",
            event_type=f"workflow.{final_status}",
            message=f"Automation workflow {final_status}.",
            metadata={"template_id": template.template_id},
        )
        if final_status in ("failed", "blocked"):
            create_alert(
                conn,
                workspace_id,
                title="Automation workflow finished with issues",
                message=error or "The automation workflow did not complete.",
                severity="warning",
                source_type="automation_run",
                source_id=run_id,
                metadata={"template_id": template.template_id, "status": final_status},
            )
        log_activity(
            conn,
            f"automation.{final_status}",
            f"Automation '{template.name}' {final_status}.",
            metadata={"workflow_run_id": run_id, "template_id": template.template_id},
            workspace_id=workspace_id,
        )
    return get_workflow_run(db, workspace_id, run_id)


def get_automation_run(db: Database, workspace_id: str, run_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = _run_row(conn, workspace_id, run_id)
        _require_template_run(row)
    return get_workflow_run(db, workspace_id, run_id)


def list_automation_runs(
    db: Database,
    workspace_id: str,
    *,
    template_id: str | None = None,
    status: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    where = ["workspace_id = ?", "template_id IS NOT NULL"]
    params: list[Any] = [workspace_id]
    if template_id:
        where.append("template_id = ?")
        params.append(template_id)
    if status:
        where.append("status = ?")
        params.append(status)
    params.append(max(1, min(int(limit), 300)))
    with db.session() as conn:
        rows = fetch_all(
            conn,
            f"SELECT * FROM workflow_runs WHERE {' AND '.join(where)} ORDER BY created_at DESC LIMIT ?",
            tuple(params),
        )
        return [_run_public(row) for row in rows]


def list_automation_events(
    db: Database,
    workspace_id: str,
    run_id: str,
    limit: int = 200,
) -> list[dict[str, Any]]:
    with db.session() as conn:
        _run_row(conn, workspace_id, run_id)
        rows = fetch_all(
            conn,
            "SELECT * FROM execution_events WHERE workspace_id = ? AND run_id = ? ORDER BY id DESC LIMIT ?",
            (workspace_id, run_id, max(1, min(int(limit), 500))),
        )
        result = []
        for row in rows:
            item = dict(row)
            item["metadata"] = _loads(item.pop("metadata_json", "{}"), {})
            result.append(item)
        return result


def list_automation_alerts(
    db: Database,
    workspace_id: str,
    run_id: str,
    limit: int = 100,
) -> list[dict[str, Any]]:
    with db.session() as conn:
        _run_row(conn, workspace_id, run_id)
        rows = fetch_all(
            conn,
            "SELECT * FROM alerts WHERE workspace_id = ? AND source_id = ? ORDER BY created_at DESC LIMIT ?",
            (workspace_id, run_id, max(1, min(int(limit), 200))),
        )
        result = []
        for row in rows:
            item = dict(row)
            item["metadata"] = _loads(item.pop("metadata_json", "{}"), {})
            result.append(item)
        return result


def pause_automation_run(db: Database, workspace_id: str, run_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = _run_row(conn, workspace_id, run_id)
        _require_template_run(row)
        if row["status"] in TERMINAL_RUN_STATUSES:
            raise WorkflowConflict(f"Workflow run is already {row['status']}.")
        if row["status"] == "paused":
            return get_workflow_run(db, workspace_id, run_id)
        now = utc_now()
        conn.execute(
            "UPDATE workflow_runs SET status = 'paused', paused_at = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
            (now, now, run_id, workspace_id),
        )
        record_event(
            conn,
            workspace_id,
            run_id=run_id,
            event_type="workflow.pause_requested",
            message="Automation workflow paused by operator.",
        )
        log_activity(
            conn,
            "automation.paused",
            "Automation workflow paused.",
            metadata={"workflow_run_id": run_id},
            workspace_id=workspace_id,
        )
    return get_workflow_run(db, workspace_id, run_id)


def cancel_automation_run(db: Database, workspace_id: str, run_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = _run_row(conn, workspace_id, run_id)
        _require_template_run(row)
        if row["status"] in TERMINAL_RUN_STATUSES:
            if row["status"] == "cancelled":
                return get_workflow_run(db, workspace_id, run_id)
            raise WorkflowConflict(f"Workflow run is already {row['status']}.")
        now = utc_now()
        conn.execute(
            """
            UPDATE workflow_runs
            SET status = 'cancelled', cancel_requested_at = ?, completed_at = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (now, now, now, run_id, workspace_id),
        )
        _cancel_pending_steps(conn, run_id, "Cancelled by operator.")
        record_event(
            conn,
            workspace_id,
            run_id=run_id,
            level="warning",
            event_type="workflow.cancel_requested",
            message="Automation workflow cancelled by operator.",
        )
        log_activity(
            conn,
            "automation.cancelled",
            "Automation workflow cancelled.",
            metadata={"workflow_run_id": run_id},
            workspace_id=workspace_id,
        )
    return get_workflow_run(db, workspace_id, run_id)
