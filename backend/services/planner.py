"""CEO planning: turn an objective into agent-assigned tasks.

The CEO first tries the configured local model with a strict JSON schema. If
the model is unavailable, times out, or returns invalid JSON, a transparent
deterministic fallback produces a conservative plan and the objective records
that fallback mode. Planning never marks tasks as executed.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from ..database import Database, fetch_all, fetch_one, utc_now
from ..models import Plan
from ..serializers import objective_public, task_public
from ..tenancy import DEFAULT_WORKSPACE_ID
from .activity import log_activity
from .llm import LLMError, LLMProvider

CUSTOMER_FACING_AGENTS = {"cmo", "cro", "copywriter", "coo"}

EXTERNAL_PATTERNS = [
    r"\bpublish",
    r"\bpost(?:ing|ed)?\b",
    r"\bdeploy",
    r"\blaunch",
    r"\bsend(?:ing)?\b",
    r"\bemail(?:ing)?\b",
    r"\boutreach",
    r"\bcontact(?:ing)?\b",
    r"\bpurchas",
    r"\bbuy(?:ing)?\b",
    r"\bpay(?:ing|ment)?\b",
    r"\binvoice",
    r"\bsign(?:ing)?\b",
    r"\bcontract",
    r"\bdelete",
    r"\bsubscri",
    r"\badvertis",
    r"\bspend(?:ing)?\b",
    r"\breach out\b",
    r"\bapply\b",
]

AGENT_KEYWORDS: dict[str, list[str]] = {
    "cto": ["build", "app", "software", "api", "code", "technical", "platform", "engineer", "database", "website", "system", "architecture"],
    "cmo": ["marketing", "brand", "campaign", "social", "audience", "promotion", "growth channel"],
    "cro": ["sales", "customer", "lead", "revenue", "pipeline", "acquisition", "partnership"],
    "cfo": ["budget", "financ", "cost", "pricing", "profit", "cash", "forecast", "unit economics"],
    "coo": ["operat", "process", "workflow", "hiring", "coordinat", "logistics", "delivery", "sop"],
    "copywriter": ["copy", "write", "content", "blog", "landing page", "email sequence", "script", "newsletter"],
    "researcher": ["research", "market", "competitor", "analysis", "survey", "evidence", "study"],
}


class ObjectiveNotFound(LookupError):
    pass


class PlanConflict(RuntimeError):
    pass


def detect_external(text: str) -> tuple[bool, str | None]:
    lowered = text.lower()
    for pattern in EXTERNAL_PATTERNS:
        match = re.search(pattern, lowered)
        if match:
            return True, match.group(0)
    return False, None


def _task_approval(title: str, description: str, agent_id: str, objective_external: bool) -> tuple[bool, str | None]:
    external, term = detect_external(f"{title} {description}")
    if external:
        return True, f"Task text mentions an external action (“{term}”)."
    if objective_external and agent_id in CUSTOMER_FACING_AGENTS:
        return True, "The objective involves an external action; this customer-facing task is gated."
    return False, None


def _extract_json(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("The model did not return a JSON object.")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(f"The model returned invalid JSON: {exc.msg}.") from exc
    if not isinstance(data, dict):
        raise ValueError("The model's JSON root must be an object.")
    return data


def _ai_prompt(objective: dict, agents: list[dict], max_tasks: int, memories: list[dict]) -> list[dict[str, str]]:
    roster = "\n".join(
        f"- {a['id']} — {a['name']}, {a['title']}: {a['description']} Responsibilities: {a['responsibilities']}"
        for a in agents
    )
    memory_block = ""
    if memories:
        memory_block = "\nCompany memory (context only, may be incomplete):\n" + "\n".join(
            f"- {m['title']}: {m['content'][:500]}" for m in memories
        )
    user = f"""Create an execution plan for this objective.

OBJECTIVE TITLE:
{objective['title']}

OBJECTIVE DETAILS:
{objective['description'] or '(none provided)'}

AGENT ROSTER:
{roster}
{memory_block}

RULES:
- Produce between 1 and {max_tasks} tasks.
- Every task needs exactly one agent_id from the roster above.
- Each task must be a small deliverable that one agent can complete in a single work session.
- Order tasks logically. Use titles under 120 characters.
- Set approval_required=true for anything that would publish, send, contact people, deploy, purchase, delete, or otherwise affect the outside world.
- Do not invent facts, metrics, or completed work.
- Return JSON only, with this exact shape:
{{"summary": "one-paragraph plan rationale", "tasks": [{{"title": "task title", "description": "specific deliverable and acceptance criteria", "agent_id": "cto", "priority": "high|medium|low", "approval_required": false}}]}}
"""
    return [
        {
            "role": "system",
            "content": (
                "You are Astra, CEO of Agentics OS. You decompose objectives into concrete, delegated work. "
                "You never claim work is complete; you only plan it. Return valid JSON only."
            ),
        },
        {"role": "user", "content": user},
    ]


def _heuristic_plan(objective: dict, agents: list[dict], max_tasks: int) -> tuple[Plan, str]:
    text = f"{objective['title']} {objective['description']}".lower()
    objective_external, external_term = detect_external(text)
    known = {a["id"] for a in agents}

    conceptual: list[tuple[str, str, str, str]] = [
        (
            "ceo",
            "Define success criteria and review gates",
            "State what success looks like, the constraints, and the review checklist that will be used to evaluate every deliverable.",
            "high",
        ),
        (
            "researcher",
            "Gather context and identify unknowns",
            "Summarize the known context, list assumptions, and identify the most important unknowns that the plan depends on. Do not invent sources or statistics.",
            "high",
        ),
    ]

    matches: list[str] = []
    for agent_id, keywords in AGENT_KEYWORDS.items():
        if agent_id not in known:
            continue
        if any(keyword in text for keyword in keywords):
            matches.append(agent_id)

    role_tasks = {
        "cto": (
            "Produce the technical approach and implementation plan",
            "Propose a simple architecture, required components, risks, and verification steps. Do not deploy or modify production systems.",
        ),
        "cmo": (
            "Draft the marketing approach and channel plan",
            "Define positioning, audience, message pillars, channels, and a measurement plan. Label unverified metrics as assumptions.",
        ),
        "cro": (
            "Design the customer acquisition approach",
            "Define the ideal customer profile, qualification criteria, pipeline steps, and a draft outreach approach for human review.",
        ),
        "cfo": (
            "Build the budget and cost estimate",
            "Provide a transparent estimate with explicit assumptions, formulas, and conservative/base/optimistic scenarios.",
        ),
        "coo": (
            "Map the execution workflow and dependencies",
            "Lay out ordered steps, owners, dependencies, checkpoints, and escalation rules for delivering the objective.",
        ),
        "copywriter": (
            "Draft the audience-facing copy",
            "Write a review-ready draft appropriate to the audience and channel, with a short list of facts a human must verify before publishing.",
        ),
    }

    for agent_id in matches:
        if agent_id not in {item[0] for item in conceptual} and agent_id in role_tasks:
            title, description = role_tasks[agent_id]
            conceptual.append((agent_id, title, description, "medium"))

    if "coo" not in {item[0] for item in conceptual}:
        title, description = role_tasks["coo"]
        conceptual.append(("coo", title, description, "medium"))

    conceptual = conceptual[:max_tasks]
    tasks = []
    for agent_id, title, description, priority in conceptual:
        requires_approval, reason = _task_approval(title, description, agent_id, objective_external)
        full_description = (
            f"Objective: {objective['title']}. {description} "
            "Return the deliverable itself, not a claim that it has been executed."
        )
        tasks.append(
            {
                "title": title,
                "description": full_description,
                "agent_id": agent_id,
                "priority": priority,
                "approval_required": requires_approval,
                "approval_reason": reason,
            }
        )

    summary = (
        "Deterministic fallback plan generated locally from agent responsibility keywords. "
        "No AI model was used and no task has been executed."
    )
    plan = Plan(
        summary=summary,
        tasks=[
            {
                "title": task["title"],
                "description": task["description"],
                "agent_id": task["agent_id"],
                "priority": task["priority"],
                "approval_required": task["approval_required"],
            }
            for task in tasks
        ],
    )
    return plan, summary


async def plan_objective(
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
        if fetch_one(
            conn,
            "SELECT id FROM tasks WHERE objective_id = ? AND workspace_id = ? LIMIT 1",
            (objective_id, workspace_id),
        ):
            raise PlanConflict("This objective already has tasks. Create a new objective to plan again.")
        agents = fetch_all(conn, "SELECT * FROM agents WHERE status = 'active' ORDER BY sort_order")
        memories = fetch_all(
            conn,
            "SELECT title, content FROM memories WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 3",
            (workspace_id,),
        )

    if not agents:
        raise PlanConflict("No active agents are registered.")

    valid_ids = {agent["id"] for agent in agents}
    max_tasks = max(1, min(int(settings.get("planner_max_tasks", 6)), 8))
    objective_external, external_term = detect_external(f"{objective['title']} {objective['description']}")

    mode = "heuristic"
    warning: str | None = None
    plan: Plan | None = None

    if use_ai and provider is not None:
        try:
            raw = await provider.chat(
                _ai_prompt(objective, agents, max_tasks, memories),
                json_mode=True,
                max_tokens=max(900, int(settings.get("max_tokens", 1400))),
            )
            plan = Plan.model_validate(_extract_json(raw))
            invalid = [task.agent_id for task in plan.tasks if task.agent_id not in valid_ids]
            if invalid:
                raise ValueError(f"Unknown agent id(s): {', '.join(sorted(set(invalid)))}.")
            plan.tasks = plan.tasks[:max_tasks]
            if not plan.tasks:
                raise ValueError("The model returned an empty task list.")
            mode = "ai"
        except (LLMError, ValueError) as exc:
            plan = None
            warning = f"AI planning was unavailable or invalid ({exc}). A deterministic fallback plan was used instead. No tasks were executed."
    elif use_ai and provider is None:
        warning = "The model provider is disabled, so a deterministic fallback plan was used. No tasks were executed."
    else:
        warning = "AI planning was skipped by request; a deterministic fallback plan was used. No tasks were executed."

    if plan is None:
        plan, summary = _heuristic_plan(objective, agents, max_tasks)
    else:
        summary = plan.summary or "The CEO produced an agent-assigned execution plan."

    tasks_payload: list[dict[str, Any]] = []
    for task in plan.tasks:
        requires_approval, reason = _task_approval(task.title, task.description, task.agent_id, objective_external)
        requires_approval = requires_approval or task.approval_required
        if task.approval_required and not reason:
            reason = "The agent flagged this task as an external action requiring human approval."
        tasks_payload.append(
            {
                "title": task.title[:200],
                "description": task.description[:5000],
                "agent_id": task.agent_id,
                "priority": task.priority,
                "approval_required": requires_approval,
                "approval_reason": reason,
            }
        )

    now = utc_now()
    created_task_ids: list[str] = []
    with db.session() as conn:
        if fetch_one(
            conn,
            "SELECT id FROM tasks WHERE objective_id = ? AND workspace_id = ? LIMIT 1",
            (objective_id, workspace_id),
        ):
            raise PlanConflict("This objective was planned by another request. Reload and try again.")
        for position, task in enumerate(tasks_payload):
            task_id = uuid.uuid4().hex
            created_task_ids.append(task_id)
            conn.execute(
                """
                INSERT INTO tasks
                    (id, workspace_id, objective_id, title, description, agent_id, status, priority,
                     approval_required, approval_reason, position, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    workspace_id,
                    objective_id,
                    task["title"],
                    task["description"],
                    task["agent_id"],
                    task["priority"],
                    1 if task["approval_required"] else 0,
                    task["approval_reason"],
                    position,
                    now,
                    now,
                ),
            )
        conn.execute(
            """
            UPDATE objectives
            SET status = 'planned', plan_mode = ?, plan_summary = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (mode, summary[:2000], now, objective_id, workspace_id),
        )
        log_activity(
            conn,
            "objective.planned",
            f"CEO planned “{objective['title']}” with {len(created_task_ids)} tasks ({'AI' if mode == 'ai' else 'deterministic fallback'}). No tasks have been executed.",
            agent_id="ceo",
            objective_id=objective_id,
            metadata={
                "mode": mode,
                "task_count": len(created_task_ids),
                "warning": warning,
                "external_action_detected": objective_external,
                "external_term": external_term,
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
            """
            SELECT t.*, a.name AS agent_name, a.title AS agent_title, a.color AS agent_color
            FROM tasks t LEFT JOIN agents a ON a.id = t.agent_id
            WHERE t.objective_id = ? AND t.workspace_id = ? ORDER BY t.position, t.created_at
            """,
            (objective_id, workspace_id),
        )

    return {
        "objective": objective_public(objective_row, task_rows),  # type: ignore[arg-type]
        "plan_mode": mode,
        "warning": warning,
        "tasks": [task_public(row) for row in task_rows],
    }
