"""JSON serializers for departments, projects, messages and reports."""

from __future__ import annotations

import json
from typing import Any


def _json(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return fallback


def agent_summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row.get("name"),
        "title": row.get("title"),
        "description": row.get("description", ""),
        "color": row.get("color", "#6C8CFF"),
        "status": row.get("status", "active"),
        "permissions": row.get("permissions", []),
    }


def department_public(
    row: dict[str, Any],
    *,
    agents: list[dict[str, Any]] | None = None,
    permissions: list[str] | None = None,
) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "name": row["name"],
        "description": row.get("description", ""),
        "instructions": row.get("instructions", ""),
        "head_agent_id": row.get("head_agent_id"),
        "agents": row.get("agents", []),
        "powers": row.get("powers", []),
        "color": row.get("color", "#6C8CFF"),
        "sort_order": row.get("sort_order", 0),
    }
    for key in ("task_count", "completed_count", "active_count", "report_count"):
        if key in row:
            data[key] = int(row.get(key) or 0)
    if agents is not None:
        data["agent_details"] = [agent_summary(agent) for agent in agents]
    if permissions is not None:
        data["permissions"] = sorted(permissions)
    return data


def project_public(
    row: dict[str, Any],
    *,
    tasks: list[dict[str, Any]] | None = None,
    reports: list[dict[str, Any]] | None = None,
    messages: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "objective_id": row.get("objective_id"),
        "title": row["title"],
        "description": row.get("description", ""),
        "status": row.get("status", "new"),
        "owner_agent_id": row.get("owner_agent_id", "ceo"),
        "plan_mode": row.get("plan_mode"),
        "final_report": row.get("final_report"),
        "report_mode": row.get("report_mode"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }
    for key in ("task_count", "completed_count", "report_count"):
        if key in row:
            data[key] = int(row.get(key) or 0)
    if tasks is not None:
        data["tasks"] = tasks
    if reports is not None:
        data["reports"] = [report_public(item) for item in reports]
    if messages is not None:
        data["messages"] = [message_public(item) for item in messages]
    return data


def message_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row.get("project_id"),
        "from_agent_id": row.get("from_agent_id", "ceo"),
        "to_department_id": row.get("to_department_id"),
        "to_agent_id": row.get("to_agent_id"),
        "subject": row["subject"],
        "body": row["body"],
        "created_at": row.get("created_at"),
        "read_at": row.get("read_at"),
    }


def report_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "department_id": row["department_id"],
        "report": row["report"],
        "report_mode": row.get("report_mode", "local"),
        "metrics": _json(row.get("metrics_json"), {}),
        "created_at": row.get("created_at"),
    }
