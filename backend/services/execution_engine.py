"""Unified workflow execution layer.

This module coordinates real workflow runs on top of existing Agentics OS
primitives. It does not replace planner/executor/orchestrator; it wraps them so
execution is observable, policy-aware, and auditable.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from ..database import Database, fetch_all, fetch_one, utc_now
from ..tenancy import DEFAULT_WORKSPACE_ID
from .activity import log_activity
from .autonomy import ensure_policy, get_policy
from .tool_registry import ToolDenied, ToolExecutionError, execute_tool

TERMINAL_RUN_STATUSES = {"completed", "failed", "cancelled", "blocked"}
TERMINAL_STEP_STATUSES = {"completed", "failed", "cancelled", "blocked", "skipped"}


class WorkflowNotFound(LookupError):
    pass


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


def _run_public(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["input"] = _json(row.pop("input_json", "{}"), {})
    row["output"] = _json(row.pop("output_json", "{}"), {})
    row["config"] = _json(row.pop("config_json", "{}"), {})
    return row


def _step_public(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["depends_on"] = _json(row.pop("depends_on_json", "[]"), [])
    row["input"] = _json(row.pop("input_json", "{}"), {})
    row["output"] = _json(row.pop("output_json", "{}"), {})
    row["requires_approval"] = bool(row.get("requires_approval"))
    return row


def _event_public(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["metadata"] = _json(row.pop("metadata_json", "{}"), {})
    return row


def _alert_public(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["metadata"] = _json(row.pop("metadata_json", "{}"), {})
    return row


def record_event(
    conn,
    workspace_id: str,
    *,
    event_type: str,
    message: str,
    level: str = "info",
    run_id: str | None = None,
    step_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = utc_now()
    conn.execute(
        """
        INSERT INTO execution_events
            (workspace_id, run_id, step_id, level, event_type, message, metadata_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (workspace_id, run_id, step_id, level, event_type, message, _dump(metadata), now),
    )
    row = fetch_one(conn, "SELECT * FROM execution_events WHERE id = last_insert_rowid()")
    return _event_public(row) if row else {
        "workspace_id": workspace_id,
        "run_id": run_id,
        "step_id": step_id,
        "level": level,
        "event_type": event_type,
        "message": message,
        "metadata": metadata or {},
        "created_at": now,
    }


def create_alert(
    conn,
    workspace_id: str,
    *,
    title: str,
    message: str,
    severity: str = "warning",
    source_type: str = "workflow",
    source_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = utc_now()
    alert_id = uuid.uuid4().hex
    conn.execute(
        """
        INSERT INTO alerts
            (id, workspace_id, severity, status, source_type, source_id, title, message, metadata_json, created_at, updated_at)
        VALUES (?, ?, ?, 'open', ?, ?, ?, ?, ?, ?, ?)
        """,
        (alert_id, workspace_id, severity, source_type, source_id, title, message, _dump(metadata), now, now),
    )
    row = fetch_one(conn, "SELECT * FROM alerts WHERE id = ?", (alert_id,))
    return _alert_public(row) if row else {"id": alert_id, "title": title}


def _set_run_status(conn, run_id: str, status: str, *, error: str | None = None, output: dict[str, Any] | None = None) -> None:
    now = utc_now()
    fields = ["status = ?", "updated_at = ?"]
    params: list[Any] = [status, now]
    if status == "running":
        fields.append("started_at = COALESCE(started_at, ?)")
        params.append(now)
    if status in TERMINAL_RUN_STATUSES:
        fields.append("completed_at = ?")
        params.append(now)
    if error is not None:
        fields.append("error = ?")
        params.append(error)
    if output is not None:
        fields.append("output_json = ?")
        params.append(_dump(output))
    params.append(run_id)
    conn.execute(f"UPDATE workflow_runs SET {', '.join(fields)} WHERE id = ?", tuple(params))


def _set_step_status(conn, step_id: str, status: str, *, error: str | None = None, output: dict[str, Any] | None = None, increment_attempt: bool = False) -> None:
    now = utc_now()
    fields = ["status = ?", "updated_at = ?"]
    params: list[Any] = [status, now]
    if increment_attempt:
        fields.append("attempts = attempts + 1")
    if status == "running":
        fields.append("started_at = COALESCE(started_at, ?)")
        params.append(now)
    if status in TERMINAL_STEP_STATUSES:
        fields.append("completed_at = ?")
        params.append(now)
    if error is not None:
        fields.append("error = ?")
        params.append(error)
    if output is not None:
        fields.append("output_json = ?")
        params.append(_dump(output))
    params.append(step_id)
    conn.execute(f"UPDATE workflow_steps SET {', '.join(fields)} WHERE id = ?", tuple(params))


def create_workflow_run(
    db: Database,
    workspace_id: str,
    *,
    workflow_type: str,
    name: str,
    input_data: dict[str, Any] | None = None,
    initiated_by: str = "owner",
    objective_id: str | None = None,
    project_id: str | None = None,
    template_id: str | None = None,
    template_version: str | None = None,
    idempotency_key: str | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = utc_now()
    run_id = uuid.uuid4().hex
    with db.session() as conn:
        policy = ensure_policy(conn, workspace_id)
        conn.execute(
            """
            INSERT INTO workflow_runs
                (id, workspace_id, workflow_type, name, objective_id, project_id, status, autonomy_level,
                 initiated_by, input_json, output_json, error, template_id, template_version,
                 idempotency_key, config_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, '{}', NULL, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                workspace_id,
                workflow_type,
                name[:200],
                objective_id,
                project_id,
                policy["level"],
                initiated_by,
                _dump(input_data),
                template_id,
                template_version,
                idempotency_key,
                _dump(config),
                now,
                now,
            ),
        )
        record_event(conn, workspace_id, run_id=run_id, event_type="workflow.created", message=f"Workflow run '{name}' created.")
        row = fetch_one(conn, "SELECT * FROM workflow_runs WHERE id = ?", (run_id,))
        assert row is not None
        log_activity(conn, "workflow.created", f"Workflow “{name}” created.", metadata={"workflow_run_id": run_id, "type": workflow_type}, workspace_id=workspace_id)
        return _run_public(row)


def _create_step(conn, workspace_id: str, run_id: str, *, name: str, step_type: str, position: int, input_data: dict[str, Any] | None = None, tool_name: str | None = None, agent_id: str | None = None, max_attempts: int = 1, requires_approval: int = 0) -> str:
    now = utc_now()
    step_id = uuid.uuid4().hex
    conn.execute(
        """
        INSERT INTO workflow_steps
            (id, workspace_id, run_id, position, name, step_type, tool_name, agent_id, status, depends_on_json,
             input_json, output_json, error, attempts, max_attempts, requires_approval, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', '[]', ?, '{}', NULL, 0, ?, ?, ?, ?)
        """,
        (step_id, workspace_id, run_id, position, name[:200], step_type, tool_name, agent_id, _dump(input_data), max_attempts, requires_approval, now, now),
    )
    return step_id


def get_workflow_run(db: Database, workspace_id: str, run_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM workflow_runs WHERE id = ? AND workspace_id = ?", (run_id, workspace_id))
        if not row:
            raise WorkflowNotFound("Workflow run not found.")
        steps = fetch_all(conn, "SELECT * FROM workflow_steps WHERE run_id = ? AND workspace_id = ? ORDER BY position, created_at", (run_id, workspace_id))
        events = fetch_all(conn, "SELECT * FROM execution_events WHERE run_id = ? AND workspace_id = ? ORDER BY id DESC LIMIT 200", (run_id, workspace_id))
        return {**_run_public(row), "steps": [_step_public(s) for s in steps], "events": [_event_public(e) for e in events]}


def list_workflow_runs(db: Database, workspace_id: str, limit: int = 100) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(conn, "SELECT * FROM workflow_runs WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?", (workspace_id, limit))
        return [_run_public(r) for r in rows]


def find_run_by_idempotency(
    db: Database,
    workspace_id: str,
    template_id: str,
    idempotency_key: str,
) -> dict[str, Any] | None:
    """Return an existing template run for the same workspace/template/key."""

    if not idempotency_key:
        return None
    with db.session() as conn:
        row = fetch_one(
            conn,
            """
            SELECT * FROM workflow_runs
            WHERE workspace_id = ? AND template_id = ? AND idempotency_key = ?
            ORDER BY created_at LIMIT 1
            """,
            (workspace_id, template_id, idempotency_key),
        )
        return _run_public(row) if row else None


def list_alerts(db: Database, workspace_id: str, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    with db.session() as conn:
        if status:
            rows = fetch_all(conn, "SELECT * FROM alerts WHERE workspace_id = ? AND status = ? ORDER BY created_at DESC LIMIT ?", (workspace_id, status, limit))
        else:
            rows = fetch_all(conn, "SELECT * FROM alerts WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?", (workspace_id, limit))
        return [_alert_public(r) for r in rows]


def resolve_alert(db: Database, workspace_id: str, alert_id: str) -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM alerts WHERE id = ? AND workspace_id = ?", (alert_id, workspace_id))
        if not row:
            raise WorkflowNotFound("Alert not found.")
        conn.execute("UPDATE alerts SET status = 'resolved', updated_at = ?, resolved_at = ? WHERE id = ?", (now, now, alert_id))
        row = fetch_one(conn, "SELECT * FROM alerts WHERE id = ?", (alert_id,))
        assert row is not None
        return _alert_public(row)


def list_execution_events(db: Database, workspace_id: str, limit: int = 200) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(conn, "SELECT * FROM execution_events WHERE workspace_id = ? ORDER BY id DESC LIMIT ?", (workspace_id, limit))
        return [_event_public(r) for r in rows]


async def run_objective_workflow(
    db: Database,
    workspace_id: str,
    objective_id: str,
    provider,
    settings: dict[str, Any],
    *,
    initiated_by: str = "owner",
    run_project_now: bool = True,
    use_ai: bool = True,
) -> dict[str, Any]:
    """Wrap existing CEO orchestration as a workflow run.

    Uses existing planner/orchestrator/executor. No duplicate task execution logic.
    """
    with db.session() as conn:
        objective = fetch_one(conn, "SELECT * FROM objectives WHERE id = ? AND workspace_id = ?", (objective_id, workspace_id))
        if not objective:
            raise WorkflowNotFound("Objective not found.")
        policy = ensure_policy(conn, workspace_id)
        run_id = uuid.uuid4().hex
        now = utc_now()
        name = f"Objective: {objective['title'][:120]}"
        conn.execute(
            """
            INSERT INTO workflow_runs
                (id, workspace_id, workflow_type, name, objective_id, status, autonomy_level, initiated_by,
                 input_json, output_json, error, created_at, updated_at, started_at)
            VALUES (?, ?, 'objective_delegation', ?, ?, 'running', ?, ?, ?, '{}', NULL, ?, ?, ?)
            """,
            (run_id, workspace_id, name, objective_id, policy["level"], initiated_by,
             _dump({"objective_id": objective_id, "run_project_now": run_project_now, "use_ai": use_ai}), now, now, now),
        )
        _create_step(conn, workspace_id, run_id, name="Delegate objective", step_type="orchestrate.delegate", position=1,
                     input_data={"objective_id": objective_id}, agent_id="ceo", max_attempts=1)
        if run_project_now:
            _create_step(conn, workspace_id, run_id, name="Run project tasks", step_type="orchestrate.run", position=2,
                         input_data={"objective_id": objective_id}, agent_id="ceo", max_attempts=max(1, int(policy.get("max_auto_retries", 1))))
            _create_step(conn, workspace_id, run_id, name="Review project", step_type="orchestrate.review", position=3,
                         input_data={"objective_id": objective_id}, agent_id="ceo", max_attempts=1)
        record_event(conn, workspace_id, run_id=run_id, event_type="workflow.started", message=f"Workflow started for objective '{objective['title']}'.")
        log_activity(conn, "workflow.started", f"Workflow started for objective “{objective['title']}”.", metadata={"workflow_run_id": run_id, "objective_id": objective_id}, workspace_id=workspace_id)

    # Execute outside the initial transaction using existing services.
    from .orchestrator import delegate_objective, review_project, run_project

    result: dict[str, Any] = {"objective_id": objective_id}
    try:
        # Step 1: delegate
        with db.session() as conn:
            step = fetch_one(conn, "SELECT id FROM workflow_steps WHERE run_id = ? AND position = 1", (run_id,))
            if step:
                _set_step_status(conn, step["id"], "running", increment_attempt=True)
                record_event(conn, workspace_id, run_id=run_id, step_id=step["id"], event_type="step.started", message="Delegating objective.")
        delegation = await delegate_objective(db, workspace_id, objective_id, provider, settings, use_ai=use_ai)
        result["delegation"] = delegation
        project_id = (delegation.get("project") or {}).get("id")
        with db.session() as conn:
            conn.execute("UPDATE workflow_runs SET project_id = ? WHERE id = ?", (project_id, run_id))
            step = fetch_one(conn, "SELECT id FROM workflow_steps WHERE run_id = ? AND position = 1", (run_id,))
            if step:
                _set_step_status(conn, step["id"], "completed", output={"project_id": project_id, "task_count": len((delegation.get("project") or {}).get("tasks", []))})
                record_event(conn, workspace_id, run_id=run_id, step_id=step["id"], event_type="step.completed", message="Objective delegated.")

        if run_project_now and project_id:
            # Step 2: run
            with db.session() as conn:
                step = fetch_one(conn, "SELECT id FROM workflow_steps WHERE run_id = ? AND position = 2", (run_id,))
                if step:
                    _set_step_status(conn, step["id"], "running", increment_attempt=True)
                    record_event(conn, workspace_id, run_id=run_id, step_id=step["id"], event_type="step.started", message="Running project tasks.")
            run_result = await run_project(db, workspace_id, project_id, provider, settings)
            result["run"] = run_result
            with db.session() as conn:
                step = fetch_one(conn, "SELECT id FROM workflow_steps WHERE run_id = ? AND position = 2", (run_id,))
                summary = (run_result.get("run") or {})
                step_status = "completed" if int(summary.get("failed", 0)) == 0 and int(summary.get("blocked", 0)) == 0 else "failed"
                if step:
                    _set_step_status(conn, step["id"], step_status, output=summary, error=None if step_status == "completed" else "Some tasks failed or were blocked.")
                    record_event(conn, workspace_id, run_id=run_id, step_id=step["id"], level="info" if step_status=="completed" else "warning",
                                 event_type="step.completed" if step_status=="completed" else "step.failed", message=f"Project run finished ({summary.get('completed',0)} completed, {summary.get('failed',0)} failed, {summary.get('blocked',0)} blocked).")

            # Step 3: review (best-effort, but honest)
            with db.session() as conn:
                step = fetch_one(conn, "SELECT id FROM workflow_steps WHERE run_id = ? AND position = 3", (run_id,))
                if step:
                    _set_step_status(conn, step["id"], "running", increment_attempt=True)
                    record_event(conn, workspace_id, run_id=run_id, step_id=step["id"], event_type="step.started", message="Reviewing project.")
            try:
                review = await review_project(db, workspace_id, project_id, provider, settings, use_ai=use_ai)
                result["review"] = {"project_report_id": (review.get("project_report") or {}).get("id")}
                with db.session() as conn:
                    step = fetch_one(conn, "SELECT id FROM workflow_steps WHERE run_id = ? AND position = 3", (run_id,))
                    if step:
                        _set_step_status(conn, step["id"], "completed", output=result["review"])
                        record_event(conn, workspace_id, run_id=run_id, step_id=step["id"], event_type="step.completed", message="Project review completed.")
            except Exception as exc:
                with db.session() as conn:
                    step = fetch_one(conn, "SELECT id FROM workflow_steps WHERE run_id = ? AND position = 3", (run_id,))
                    if step:
                        _set_step_status(conn, step["id"], "failed", error=str(exc))
                    record_event(conn, workspace_id, run_id=run_id, step_id=step["id"] if step else None, level="error", event_type="step.failed", message=f"Review failed: {exc}")
                    create_alert(conn, workspace_id, title="Workflow review failed", message=str(exc), severity="warning", source_type="workflow_run", source_id=run_id)
                # Review failure does not erase completed execution; mark run partial/failed honestly.
                result["review_error"] = str(exc)

        # Finalize run status from actual step outcomes.
        with db.session() as conn:
            steps = fetch_all(conn, "SELECT status FROM workflow_steps WHERE run_id = ?", (run_id,))
            statuses = {s["status"] for s in steps}
            if "failed" in statuses or "blocked" in statuses:
                final = "failed" if "failed" in statuses else "blocked"
                err = "One or more workflow steps failed or were blocked."
                _set_run_status(conn, run_id, final, error=err, output=result)
                create_alert(conn, workspace_id, title="Workflow finished with issues", message=err, severity="warning", source_type="workflow_run", source_id=run_id, metadata={"statuses": sorted(statuses)})
                record_event(conn, workspace_id, run_id=run_id, level="warning", event_type="workflow.failed", message=err)
            elif statuses and statuses <= {"completed", "skipped"}:
                _set_run_status(conn, run_id, "completed", output=result)
                record_event(conn, workspace_id, run_id=run_id, event_type="workflow.completed", message="Workflow completed.")
            else:
                _set_run_status(conn, run_id, "failed", error="Workflow ended in an unexpected state.", output=result)
                create_alert(conn, workspace_id, title="Workflow ended unexpectedly", message="Workflow ended in an unexpected state.", severity="error", source_type="workflow_run", source_id=run_id)
        return get_workflow_run(db, workspace_id, run_id)

    except Exception as exc:
        with db.session() as conn:
            # mark running/pending steps as failed/cancelled
            steps = fetch_all(conn, "SELECT id, status FROM workflow_steps WHERE run_id = ? ORDER BY position", (run_id,))
            for s in steps:
                if s["status"] == "running":
                    _set_step_status(conn, s["id"], "failed", error=str(exc))
                elif s["status"] == "pending":
                    _set_step_status(conn, s["id"], "cancelled", error="Cancelled because an earlier step failed.")
            _set_run_status(conn, run_id, "failed", error=str(exc), output=result)
            record_event(conn, workspace_id, run_id=run_id, level="error", event_type="workflow.failed", message=f"Workflow failed: {exc}")
            create_alert(conn, workspace_id, title="Workflow failed", message=str(exc), severity="error", source_type="workflow_run", source_id=run_id)
        return get_workflow_run(db, workspace_id, run_id)


def create_tool_workflow_run(db: Database, workspace_id: str, *, tool_name: str, arguments: dict[str, Any], initiated_by: str = "owner", approved: bool = False) -> dict[str, Any]:
    """Execute a single tool as an auditable workflow run."""
    run = create_workflow_run(db, workspace_id, workflow_type="tool_call", name=f"Tool: {tool_name}", input_data={"tool_name": tool_name, "arguments": arguments}, initiated_by=initiated_by)
    run_id = run["id"]
    with db.session() as conn:
        _set_run_status(conn, run_id, "running")
        step_id = _create_step(conn, workspace_id, run_id, name=f"Execute {tool_name}", step_type="tool.execute", position=1, input_data=arguments, tool_name=tool_name, max_attempts=1)
        _set_step_status(conn, step_id, "running", increment_attempt=True)
        record_event(conn, workspace_id, run_id=run_id, step_id=step_id, event_type="step.started", message=f"Executing tool {tool_name}.")
    try:
        result = execute_tool(db, workspace_id, tool_name, arguments, initiated_by=initiated_by, workflow_run_id=run_id, workflow_step_id=step_id, approved=approved)
        with db.session() as conn:
            _set_step_status(conn, step_id, "completed", output=result)
            _set_run_status(conn, run_id, "completed", output={"result": result})
            record_event(conn, workspace_id, run_id=run_id, step_id=step_id, event_type="step.completed", message=f"Tool {tool_name} completed.")
            record_event(conn, workspace_id, run_id=run_id, event_type="workflow.completed", message="Tool workflow completed.")
    except (ToolDenied, ToolExecutionError) as exc:
        with db.session() as conn:
            _set_step_status(conn, step_id, "failed", error=str(exc))
            _set_run_status(conn, run_id, "failed", error=str(exc), output={"error": str(exc)})
            record_event(conn, workspace_id, run_id=run_id, step_id=step_id, level="error", event_type="step.failed", message=str(exc))
            create_alert(conn, workspace_id, title=f"Tool failed: {tool_name}", message=str(exc), severity="warning", source_type="tool_execution", source_id=run_id)
    return get_workflow_run(db, workspace_id, run_id)
