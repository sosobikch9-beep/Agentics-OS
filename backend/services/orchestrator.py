"""CEO orchestration for the AI executive team.

The CEO plans an objective using the existing planner, assigns every task to a
department, records delegation messages, optionally executes the assigned work
through the existing approval-gated executor, and reviews stored results into
department and company-level reports.

No task is ever marked complete without a stored model output, and external
actions continue to require explicit human approval.
"""

from __future__ import annotations

from typing import Any

from ..agents.department_registry import department_for_agent, get_department, list_departments
from ..database import Database, fetch_all, fetch_one, utc_now
from ..executive_serializers import department_public, project_public
from ..serializers import objective_public, task_public
from ..tenancy import DEFAULT_WORKSPACE_ID
from .activity import log_activity
from .departments import (
    ProjectConflict,
    ProjectNotFound,
    create_project,
    insert_message,
    insert_report,
)
from .executor import TaskConflict, TaskNotFound, execute_task
from .llm import LLMError, LLMProvider
from .planner import ObjectiveNotFound, PlanConflict, plan_objective
from .reports import build_report

FALLBACK_DEPARTMENTS = {"ceo": "operations", "copywriter": "marketing"}
TASK_SELECT = """
    SELECT t.*, a.name AS agent_name, a.title AS agent_title, a.color AS agent_color
    FROM tasks t LEFT JOIN agents a ON a.id = t.agent_id
    WHERE t.workspace_id = ? AND t.objective_id = ?
    ORDER BY t.position, t.created_at
"""


def _fallback_department(conn, agent_id: str | None) -> dict[str, Any] | None:
    if not agent_id:
        return None
    department = department_for_agent(conn, agent_id)
    if department:
        return department
    fallback_id = FALLBACK_DEPARTMENTS.get(agent_id)
    return get_department(conn, fallback_id) if fallback_id else None


def _project_row(conn, workspace_id: str, project_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        "SELECT * FROM projects WHERE id = ? AND workspace_id = ?",
        (project_id, workspace_id),
    )
    if not row:
        raise ProjectNotFound("Project not found.")
    return row


def _task_counts(tasks: list[dict[str, Any]]) -> dict[str, int]:
    counts = {
        "total": len(tasks),
        "pending": 0,
        "running": 0,
        "waiting_approval": 0,
        "completed": 0,
        "failed": 0,
        "cancelled": 0,
    }
    for task in tasks:
        status = task.get("status", "pending")
        counts[status] = counts.get(status, 0) + 1
    return counts


async def delegate_objective(
    db: Database,
    workspace_id: str,
    objective_id: str,
    provider: LLMProvider | None,
    settings: dict[str, Any],
    *,
    use_ai: bool = True,
) -> dict[str, Any]:
    """Plan an objective and assign every task to a department."""

    with db.session() as conn:
        objective = fetch_one(
            conn,
            "SELECT * FROM objectives WHERE id = ? AND workspace_id = ?",
            (objective_id, workspace_id),
        )
        if not objective:
            raise ObjectiveNotFound("Objective not found.")
        existing_project = fetch_one(
            conn,
            "SELECT * FROM projects WHERE objective_id = ? AND workspace_id = ? ORDER BY created_at DESC LIMIT 1",
            (objective_id, workspace_id),
        )

    if existing_project:
        project_id = existing_project["id"]
    else:
        project = create_project(
            db,
            workspace_id,
            objective["title"],
            objective.get("description") or "",
            objective_id,
        )
        project_id = project["id"]

    plan_mode: str | None = objective.get("plan_mode")
    warning: str | None = None
    try:
        plan = await plan_objective(
            db,
            objective_id,
            provider,
            settings,
            use_ai=use_ai,
            workspace_id=workspace_id,
        )
        plan_mode = plan.get("plan_mode")
        warning = plan.get("warning")
    except PlanConflict:
        warning = "The objective already had tasks; those stored tasks were delegated without re-planning."

    now = utc_now()
    with db.session() as conn:
        project_row = _project_row(conn, workspace_id, project_id)
        tasks = fetch_all(conn, TASK_SELECT, (workspace_id, objective_id))
        departments = {row["id"]: row for row in list_departments(conn)}
        grouped: dict[str, list[dict[str, Any]]] = {}
        for task in tasks:
            department = _fallback_department(conn, task.get("agent_id"))
            if not department:
                continue
            if task.get("department_id") != department["id"]:
                conn.execute(
                    "UPDATE tasks SET department_id = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
                    (department["id"], now, task["id"], workspace_id),
                )
                task["department_id"] = department["id"]
            grouped.setdefault(department["id"], []).append(task)

        messages: list[dict[str, Any]] = []
        for department_id, assigned in grouped.items():
            department = departments[department_id]
            lines = [
                f"CEO delegation for project “{project_row['title']}”.",
                "",
                f"Department: {department['name']}",
                "Assigned tasks (stored records; none are claimed as executed):",
            ]
            for task in assigned:
                lines.append(
                    f"- [{task['status']}] {task['title']} — agent `{task.get('agent_id')}`"
                )
            lines.append("")
            lines.append(
                "Execute only through the normal task/executor path. Any external action remains "
                "blocked until a human approves it."
            )
            messages.append(
                insert_message(
                    conn,
                    workspace_id,
                    from_agent_id="ceo",
                    to_department_id=department_id,
                    project_id=project_id,
                    subject=f"Delegation: {project_row['title'][:160]}",
                    body="\n".join(lines),
                )
            )

        conn.execute(
            """
            UPDATE projects
            SET status = 'delegated', plan_mode = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (plan_mode, now, project_id, workspace_id),
        )
        log_activity(
            conn,
            "project.delegated",
            f"CEO delegated “{project_row['title']}” to {len(grouped)} department(s) across {len(tasks)} task(s). No task was executed.",
            agent_id="ceo",
            objective_id=objective_id,
            metadata={
                "project_id": project_id,
                "departments": sorted(grouped),
                "task_count": len(tasks),
                "plan_mode": plan_mode,
            },
            workspace_id=workspace_id,
        )
        project_row = _project_row(conn, workspace_id, project_id)
        refreshed = fetch_all(conn, TASK_SELECT, (workspace_id, objective_id))
        department_rows = list_departments(conn, workspace_id)

    return {
        "project": project_public(project_row),
        "objective": objective_public(
            fetch_objective(db, workspace_id, objective_id),
            refreshed,
        ),
        "tasks": [task_public(row) for row in refreshed],
        "messages": messages,
        "departments": [department_public(row) for row in department_rows],
        "plan_mode": plan_mode,
        "warning": warning,
    }


def fetch_objective(db: Database, workspace_id: str, objective_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM objectives WHERE id = ? AND workspace_id = ?",
            (objective_id, workspace_id),
        )
    if not row:
        raise ObjectiveNotFound("Objective not found.")
    return row


async def run_project(
    db: Database,
    workspace_id: str,
    project_id: str,
    provider: LLMProvider | None,
    settings: dict[str, Any],
) -> dict[str, Any]:
    """Execute pending tasks for a project through the approval-gated executor."""

    with db.session() as conn:
        project_row = _project_row(conn, workspace_id, project_id)
        if not project_row.get("objective_id"):
            raise ProjectConflict("This project is not linked to an objective and cannot be executed.")
        tasks = fetch_all(
            conn,
            """
            SELECT * FROM tasks
            WHERE workspace_id = ? AND objective_id = ?
              AND status IN ('pending', 'waiting_approval')
            ORDER BY position, created_at
            """,
            (workspace_id, project_row["objective_id"]),
        )

    results: list[dict[str, Any]] = []
    for task in tasks:
        try:
            results.append(
                await execute_task(
                    db,
                    task["id"],
                    provider,
                    settings,
                    workspace_id=workspace_id,
                )
            )
        except (TaskConflict, TaskNotFound) as exc:
            results.append(
                {
                    "task": task_public(task),
                    "approval": None,
                    "message": str(exc),
                }
            )

    with db.session() as conn:
        all_tasks = fetch_all(
            conn,
            "SELECT * FROM tasks WHERE workspace_id = ? AND objective_id = ? ORDER BY position",
            (workspace_id, project_row["objective_id"]),
        )
        counts = _task_counts(all_tasks)
        if counts["waiting_approval"]:
            status = "awaiting_approval"
        elif all_tasks and all(
            task["status"] in ("completed", "cancelled") for task in all_tasks
        ):
            status = "review"
        else:
            status = "active"
        now = utc_now()
        conn.execute(
            "UPDATE projects SET status = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
            (status, now, project_id, workspace_id),
        )
        log_activity(
            conn,
            "project.executed",
            f"CEO ran project “{project_row['title']}”: {counts['completed']} completed, "
            f"{counts['waiting_approval']} waiting for approval, {counts['failed']} failed.",
            agent_id="ceo",
            objective_id=project_row["objective_id"],
            metadata={"project_id": project_id, **counts},
            workspace_id=workspace_id,
        )
        refreshed_project = _project_row(conn, workspace_id, project_id)

    return {
        "project": project_public(
            refreshed_project,
            tasks=[task_public(task) for task in all_tasks],
        ),
        "results": results,
        "counts": counts,
    }


def _department_report_text(
    department: dict[str, Any],
    project: dict[str, Any],
    tasks: list[dict[str, Any]],
    *,
    note: str | None = None,
) -> str:
    counts = _task_counts(tasks)
    completed = [
        task for task in tasks if task["status"] == "completed" and (task.get("output") or "").strip()
    ]
    incomplete = [task for task in tasks if task["status"] != "completed"]
    lines = [
        f"# {department['name']} performance report — {project['title']}",
        "",
        f"_Generated locally from stored task records at {utc_now()}._",
    ]
    if note:
        lines.append(f"_{note}_")
    lines.extend(
        [
            "",
            "## Summary",
            f"- Assigned tasks: **{counts['total']}**",
            f"- Completed with stored output: **{counts['completed']}**",
            f"- Waiting for human approval: **{counts['waiting_approval']}**",
            f"- Failed: **{counts['failed']}**",
            f"- Pending/running: **{counts['pending'] + counts['running']}**",
            "",
        ]
    )
    if completed:
        lines.append("## Completed deliverables")
        for task in completed:
            lines.extend(
                [
                    "",
                    f"### {task['title']} — {task.get('agent_name') or task.get('agent_id')}",
                    "",
                    (task.get("output") or "").strip()[:6000],
                ]
            )
        lines.append("")
    if incomplete:
        lines.append("## Not completed")
        for task in incomplete:
            detail = task.get("error") or ""
            lines.append(
                f"- **{task['title']}** — status `{task['status']}`"
                + (f" — {detail}" if detail else "")
            )
        lines.append("")
    lines.append(
        "This report does not claim that any pending, running, failed, or cancelled work was completed."
    )
    return "\n".join(lines)


def _department_report_prompt(
    department: dict[str, Any],
    project: dict[str, Any],
    tasks: list[dict[str, Any]],
) -> list[dict[str, str]]:
    task_block = "\n\n".join(
        f"TASK: {task['title']}\nAGENT: {task.get('agent_name') or task.get('agent_id')}\n"
        f"STATUS: {task['status']}"
        + (f"\nERROR: {task.get('error')}" if task.get("error") else "")
        + (
            f"\nOUTPUT:\n{(task.get('output') or '')[:3500]}"
            if task["status"] == "completed"
            else ""
        )
        for task in tasks
    )
    return [
        {
            "role": "system",
            "content": (
                f"You are the head of the {department['name']} department in Agentics OS. "
                "Write an accurate performance report from stored task records. "
                "Never claim pending, running, failed, or cancelled work was completed. "
                "Never invent metrics, sources, customers, or external actions."
            ),
        },
        {
            "role": "user",
            "content": (
                f"PROJECT: {project['title']}\n"
                f"PROJECT DETAILS: {project.get('description') or '(none)'}\n\n"
                f"DEPARTMENT INSTRUCTIONS: {department.get('instructions') or department.get('description')}\n\n"
                f"STORED TASK RECORDS:\n{task_block}\n\n"
                "Write Markdown with: Summary, Completed work, Incomplete work and blockers, "
                "Risks, and Recommended next steps. Be concise and factual."
            ),
        },
    ]


async def _build_department_report(
    department: dict[str, Any],
    project: dict[str, Any],
    tasks: list[dict[str, Any]],
    provider: LLMProvider | None,
    settings: dict[str, Any],
    *,
    use_ai: bool,
) -> tuple[str, str, str | None, dict[str, Any]]:
    counts = _task_counts(tasks)
    completed = [
        task for task in tasks if task["status"] == "completed" and (task.get("output") or "").strip()
    ]
    mode = "local"
    warning: str | None = None
    report = _department_report_text(department, project, tasks)

    if use_ai and provider is not None and completed:
        try:
            candidate = await provider.chat(
                _department_report_prompt(department, project, tasks),
                max_tokens=max(1000, int(settings.get("max_tokens", 1400))),
            )
            if not candidate or not candidate.strip():
                raise ValueError("The model returned an empty department report.")
            report = candidate
            mode = "ai"
        except (LLMError, ValueError) as exc:
            warning = f"AI department reporting was unavailable ({exc}); a local report was used."
            report = _department_report_text(department, project, tasks, note=warning)
    elif use_ai and provider is None:
        warning = "The model provider is disabled; the department report was compiled locally."

    return report, mode, warning, counts


async def review_project(
    db: Database,
    workspace_id: str,
    project_id: str,
    provider: LLMProvider | None,
    settings: dict[str, Any],
    *,
    use_ai: bool = True,
) -> dict[str, Any]:
    """Build department reports, ask the CEO for a final report, and store both."""

    with db.session() as conn:
        project_row = _project_row(conn, workspace_id, project_id)
        if not project_row.get("objective_id"):
            raise ProjectConflict("This project is not linked to an objective and cannot be reviewed.")
        tasks = fetch_all(
            conn,
            TASK_SELECT,
            (workspace_id, project_row["objective_id"]),
        )
        departments = {row["id"]: row for row in list_departments(conn)}

    grouped: dict[str, list[dict[str, Any]]] = {}
    for task in tasks:
        if task.get("department_id"):
            grouped.setdefault(task["department_id"], []).append(task)

    reports: list[dict[str, Any]] = []
    warnings: list[str] = []
    for department_id, assigned in grouped.items():
        department = departments.get(department_id)
        if not department:
            continue
        report, mode, warning, metrics = await _build_department_report(
            department,
            project_row,
            assigned,
            provider,
            settings,
            use_ai=use_ai,
        )
        if warning:
            warnings.append(warning)
        with db.session() as conn:
            saved = insert_report(
                conn,
                workspace_id,
                project_id=project_id,
                department_id=department_id,
                report=report,
                report_mode=mode,
                metrics=metrics,
            )
            insert_message(
                conn,
                workspace_id,
                from_agent_id=department["head_agent_id"],
                to_agent_id="ceo",
                project_id=project_id,
                subject=f"Department report: {department['name']}",
                body=report[:20000],
            )
        reports.append(saved)

    final = await build_report(
        db,
        project_row["objective_id"],
        provider,
        settings,
        use_ai=use_ai,
        workspace_id=workspace_id,
    )
    if final.get("warning"):
        warnings.append(final["warning"])
    final_report = final["objective"].get("report") or ""

    with db.session() as conn:
        now = utc_now()
        conn.execute(
            """
            UPDATE projects
            SET final_report = ?, report_mode = ?, status = 'reviewed', updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (final_report, final["report_mode"], now, project_id, workspace_id),
        )
        log_activity(
            conn,
            "ceo.reviewed",
            f"CEO reviewed project “{project_row['title']}” and stored a {final['report_mode']} final report.",
            agent_id="ceo",
            objective_id=project_row["objective_id"],
            metadata={
                "project_id": project_id,
                "department_reports": len(reports),
                "final_report_mode": final["report_mode"],
            },
            workspace_id=workspace_id,
        )
        refreshed = _project_row(conn, workspace_id, project_id)

    return {
        "project": project_public(refreshed),
        "final_report": final_report,
        "report_mode": final["report_mode"],
        "department_reports": reports,
        "warnings": warnings,
    }
