"""Consolidated objective reports.

Reports are built strictly from stored task rows. Pending and failed tasks are
reported as such; they are never described as completed. If the model is
unavailable, a deterministic local report is produced from the same rows.
"""

from __future__ import annotations

from typing import Any

from ..database import Database, fetch_all, fetch_one, utc_now
from ..serializers import objective_public
from ..tenancy import DEFAULT_WORKSPACE_ID
from .activity import log_activity
from .llm import LLMError, LLMProvider
from .planner import ObjectiveNotFound

TASK_SELECT = """
    SELECT t.*, a.name AS agent_name, a.title AS agent_title, a.color AS agent_color
    FROM tasks t LEFT JOIN agents a ON a.id = t.agent_id
    WHERE t.objective_id = ? ORDER BY t.position, t.created_at
"""


def _local_report(objective: dict[str, Any], tasks: list[dict[str, Any]], note: str | None = None) -> str:
    completed = [t for t in tasks if t["status"] == "completed" and (t.get("output") or "").strip()]
    failed = [t for t in tasks if t["status"] == "failed"]
    pending = [t for t in tasks if t["status"] in ("pending", "waiting_approval", "running")]
    cancelled = [t for t in tasks if t["status"] == "cancelled"]

    lines = [f"# Consolidated report — {objective['title']}", ""]
    lines.append(f"_Generated locally from stored task records at {utc_now()}._")
    if note:
        lines.append(f"_{note}_")
    lines.append("")
    lines.append("## Executive summary")
    lines.append("")
    lines.append(
        f"- **{len(completed)} of {len(tasks)}** tasks produced a verified deliverable."
    )
    if pending:
        lines.append(f"- **{len(pending)}** task(s) are pending, running, or waiting for approval.")
    if failed:
        lines.append(f"- **{len(failed)}** task(s) failed and produced no usable deliverable.")
    if cancelled:
        lines.append(f"- **{len(cancelled)}** task(s) were cancelled.")
    if not completed:
        lines.append("")
        lines.append("**No completed deliverables exist yet. This report does not claim that any work is complete.**")
    lines.append("")

    if completed:
        lines.append("## Completed work")
        for task in completed:
            agent = task.get("agent_name") or task.get("agent_id") or "Agent"
            lines.append("")
            lines.append(f"### {task['title']} — {agent}")
            lines.append("")
            lines.append((task.get("output") or "").strip()[:8000])
        lines.append("")

    incomplete = [t for t in tasks if t["status"] != "completed"]
    if incomplete:
        lines.append("## Not completed")
        for task in incomplete:
            agent = task.get("agent_name") or task.get("agent_id") or "Unassigned"
            detail = task.get("error") or ""
            lines.append(f"- **{task['title']}** ({agent}) — status: `{task['status']}`" + (f" — {detail}" if detail else ""))
        lines.append("")

    lines.append("## Recommended next steps")
    if pending:
        lines.append("- Execute or unblock the pending tasks listed above.")
    if failed:
        lines.append("- Review the failure messages, fix the model/provider issue, and retry failed tasks.")
    if completed:
        lines.append("- Review the completed deliverables and decide which outputs are ready for human approval or publishing.")
    if not tasks:
        lines.append("- Plan this objective first; there are no tasks to review.")
    lines.append("")
    return "\n".join(lines)


def _report_prompt(objective: dict[str, Any], tasks: list[dict[str, Any]]) -> list[dict[str, str]]:
    task_block = "\n\n".join(
        f"TASK: {t['title']}\nAGENT: {t.get('agent_name') or t.get('agent_id')}\nSTATUS: {t['status']}"
        + (f"\nERROR: {t.get('error')}" if t.get("error") else "")
        + (f"\nOUTPUT:\n{(t.get('output') or '')[:3500]}" if t.get("status") == "completed" else "")
        for t in tasks
    )
    user = f"""Review the execution of this objective and write a consolidated report.

OBJECTIVE: {objective['title']}
DETAILS: {objective['description'] or '(none)'}

TASK RECORDS:
{task_block}

Write a Markdown report with: Executive summary, Completed work, Not completed or failed work, Risks and gaps, Approval requirements, Recommended next steps.

Strict rules:
- Only completed tasks with stored outputs count as done.
- Never claim a pending, running, failed, or cancelled task was completed.
- Do not invent metrics, customers, or external actions.
- Be concise and decision-oriented.
"""
    return [
        {
            "role": "system",
            "content": (
                "You are Astra, CEO of Agentics OS, reviewing real task records. "
                "Be accurate about what was and was not completed. Never claim unperformed work."
            ),
        },
        {"role": "user", "content": user},
    ]


async def build_report(
    db: Database,
    objective_id: str,
    provider: LLMProvider | None,
    settings: dict[str, Any],
    *,
    use_ai: bool = True,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> dict[str, Any]:
    with db.session() as conn:
        objective = fetch_one(
            conn,
            "SELECT * FROM objectives WHERE id = ? AND workspace_id = ?",
            (objective_id, workspace_id),
        )
        if not objective:
            raise ObjectiveNotFound("Objective not found.")
        tasks = fetch_all(
            conn,
            TASK_SELECT.replace("WHERE t.objective_id = ?", "WHERE t.objective_id = ? AND t.workspace_id = ?"),
            (objective_id, workspace_id),
        )

    completed = [t for t in tasks if t["status"] == "completed" and (t.get("output") or "").strip()]
    failed = [t for t in tasks if t["status"] == "failed"]
    warning: str | None = None
    mode = "local"
    report: str

    if use_ai and provider is not None and completed:
        try:
            report = await provider.chat(
                _report_prompt(objective, tasks),
                max_tokens=max(1000, int(settings.get("max_tokens", 1400))),
            )
            mode = "ai"
        except LLMError as exc:
            report = _local_report(
                objective,
                tasks,
                note=f"AI consolidation was unavailable ({exc}). This report was compiled locally from stored records.",
            )
            warning = f"AI consolidation failed: {exc}"
    else:
        if use_ai and provider is None:
            warning = "The model provider is disabled; the report was compiled locally."
        elif use_ai and not completed:
            warning = "No completed task outputs exist yet; the report was compiled locally without AI."
        report = _local_report(objective, tasks)

    now = utc_now()
    all_done = bool(tasks) and all(t["status"] in ("completed", "cancelled") for t in tasks)
    execution_started = any(
        task["status"] in ("running", "completed", "failed", "cancelled")
        or (task.get("output") or "").strip()
        for task in tasks
    )
    if completed and all_done:
        new_status = "reviewed"
    elif execution_started:
        new_status = "active"
    else:
        # Reporting on a plan is not execution: pending tasks keep the objective planned.
        new_status = objective["status"]
    with db.session() as conn:
        conn.execute(
            """
            UPDATE objectives
            SET report = ?, report_mode = ?, status = ?, reviewed_at = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (report, mode, new_status, now, now, objective_id, workspace_id),
        )
        log_activity(
            conn,
            "objective.reported",
            f"CEO consolidated the current results for “{objective['title']}” ({mode} report; {len(completed)} completed task(s), {len(failed)} failed).",
            agent_id="ceo",
            objective_id=objective_id,
            metadata={
                "mode": mode,
                "completed": len(completed),
                "failed": len(failed),
                "total": len(tasks),
                "warning": warning,
            },
            workspace_id=workspace_id,
        )
        objective_row = fetch_one(
            conn,
            "SELECT * FROM objectives WHERE id = ? AND workspace_id = ?",
            (objective_id, workspace_id),
        )
        task_rows = fetch_all(
            conn,
            TASK_SELECT.replace("WHERE t.objective_id = ?", "WHERE t.objective_id = ? AND t.workspace_id = ?"),
            (objective_id, workspace_id),
        )

    return {
        "objective": objective_public(objective_row, task_rows),  # type: ignore[arg-type]
        "report_mode": mode,
        "warning": warning,
    }
