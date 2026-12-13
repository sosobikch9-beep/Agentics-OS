"""JSON serialization helpers (SQLite rows -> API shapes)."""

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


def agent_public(row: dict[str, Any]) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "name": row["name"],
        "title": row["title"],
        "description": row["description"],
        "system_prompt": row["system_prompt"],
        "responsibilities": _json(row.get("responsibilities"), []),
        "status": row.get("status", "active"),
        "color": row.get("color", "#6C8CFF"),
        "sort_order": row.get("sort_order", 0),
    }
    for key in ("task_count", "completed_count", "active_count"):
        if key in row:
            data[key] = row.get(key) or 0
    return data


def task_public(row: dict[str, Any]) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "objective_id": row.get("objective_id"),
        "title": row["title"],
        "description": row.get("description", ""),
        "agent_id": row.get("agent_id"),
        "department_id": row.get("department_id"),
        "status": row["status"],
        "priority": row.get("priority", "medium"),
        "approval_required": bool(row.get("approval_required", 0)),
        "approval_reason": row.get("approval_reason"),
        "output": row.get("output"),
        "error": row.get("error"),
        "position": row.get("position", 0),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "started_at": row.get("started_at"),
        "completed_at": row.get("completed_at"),
    }
    for key in ("agent_name", "agent_title", "agent_color", "objective_title", "approval_status"):
        if key in row:
            data[key] = row.get(key)
    return data


def objective_public(row: dict[str, Any], tasks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "title": row["title"],
        "description": row.get("description", ""),
        "status": row["status"],
        "plan_mode": row.get("plan_mode"),
        "plan_summary": row.get("plan_summary"),
        "report": row.get("report"),
        "report_mode": row.get("report_mode"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "reviewed_at": row.get("reviewed_at"),
    }
    for key in ("task_count", "completed_count", "total_tasks", "done_tasks"):
        if key in row:
            data[key] = row.get(key) or 0
    if tasks is not None:
        data["tasks"] = [task_public(task) for task in tasks]
    return data


def approval_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "task_id": row["task_id"],
        "action_type": row.get("action_type", "external_action"),
        "summary": row["summary"],
        "status": row["status"],
        "requested_by": row.get("requested_by", "ceo"),
        "decided_by": row.get("decided_by"),
        "decision_note": row.get("decision_note"),
        "created_at": row.get("created_at"),
        "decided_at": row.get("decided_at"),
        "task_title": row.get("task_title"),
        "agent_id": row.get("agent_id"),
        "objective_id": row.get("objective_id"),
        "task_status": row.get("task_status"),
    }


def activity_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "type": row["type"],
        "message": row["message"],
        "agent_id": row.get("agent_id"),
        "task_id": row.get("task_id"),
        "objective_id": row.get("objective_id"),
        "metadata": _json(row.get("metadata"), {}),
        "created_at": row["created_at"],
        "agent_name": row.get("agent_name"),
        "agent_color": row.get("agent_color"),
    }


def memory_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "content": row["content"],
        "category": row.get("category", "general"),
        "source": row.get("source"),
        "agent_id": row.get("agent_id"),
        "created_at": row["created_at"],
        "agent_name": row.get("agent_name"),
    }


def _grade(score: int | None) -> str | None:
    if score is None:
        return None
    if score >= 70:
        return "high"
    if score >= 40:
        return "medium"
    return "low"


def lead_public(row: dict[str, Any]) -> dict[str, Any]:
    tags = row.get("tags")
    if tags is None:
        joined = row.get("tags_joined") or ""
        tags = [item for item in str(joined).split("\x1f") if item]
    score = row.get("qualification_score")
    data = {
        "id": row["id"],
        "company_name": row["company_name"],
        "normalized_name": row.get("normalized_name"),
        "website": row.get("website"),
        "normalized_domain": row.get("normalized_domain"),
        "country": row.get("country"),
        "region": row.get("region"),
        "city": row.get("city"),
        "industry": row.get("industry"),
        "company_size": row.get("company_size", "unknown"),
        "description": row.get("description"),
        "email": row.get("email"),
        "phone": row.get("phone"),
        "contact_page": row.get("contact_page"),
        "social_links": _json(row.get("social_links"), []),
        "source_urls": _json(row.get("source_urls"), []),
        "discovery_source": row.get("discovery_source", "manual"),
        "provider_id": row.get("provider_id"),
        "discovered_at": row.get("discovered_at"),
        "verification_status": row.get("verification_status", "unverified"),
        "verification_note": row.get("verification_note"),
        "pipeline_stage": row.get("pipeline_stage", "discovered"),
        "qualification_score": score,
        "qualification_grade": _grade(score),
        "qualification_breakdown": _json(row.get("qualification_breakdown"), None),
        "qualification_mode": row.get("qualification_mode"),
        "qualification_at": row.get("qualification_at"),
        "campaign_id": row.get("campaign_id"),
        "campaign_name": row.get("campaign_name"),
        "tags": sorted(tags) if isinstance(tags, list) else [],
        "notes_count": int(row.get("notes_count") or 0),
        "is_simulated": bool(row.get("is_simulated", 0)),
        "simulated_label": "SIMULATED" if row.get("is_simulated") else None,
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }
    return data


def lead_note_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "lead_id": row["lead_id"],
        "content": row["content"],
        "author": row.get("author", "human"),
        "created_at": row["created_at"],
    }


def lead_event_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "lead_id": row["lead_id"],
        "campaign_id": row.get("campaign_id"),
        "type": row["type"],
        "message": row["message"],
        "metadata": _json(row.get("metadata"), {}),
        "created_at": row["created_at"],
    }


def campaign_step_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "campaign_id": row["campaign_id"],
        "stage": row["stage"],
        "status": row["status"],
        "message": row.get("message"),
        "metadata": _json(row.get("metadata"), {}),
        "started_at": row.get("started_at"),
        "completed_at": row.get("completed_at"),
    }


def campaign_public(row: dict[str, Any], steps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "name": row["name"],
        "description": row.get("description", ""),
        "target_country": row.get("target_country"),
        "target_region": row.get("target_region"),
        "target_industry": row.get("target_industry"),
        "company_size": row.get("company_size", "any"),
        "search_terms": _json(row.get("search_terms"), []),
        "sources": _json(row.get("sources"), []),
        "max_records": int(row.get("max_records") or 0),
        "services_offered": row.get("services_offered", ""),
        "qualification_mode": row.get("qualification_mode", "heuristic"),
        "status": row.get("status", "draft"),
        "progress_stage": row.get("progress_stage", "draft"),
        "progress_percent": int(row.get("progress_percent") or 0),
        "discovered_count": int(row.get("discovered_count") or 0),
        "duplicate_count": int(row.get("duplicate_count") or 0),
        "enriched_count": int(row.get("enriched_count") or 0),
        "qualified_count": int(row.get("qualified_count") or 0),
        "saved_count": int(row.get("saved_count") or 0),
        "error_count": int(row.get("error_count") or 0),
        "warnings": _json(row.get("warnings"), []),
        "last_error": row.get("last_error"),
        "report": _json(row.get("report"), None),
        "started_at": row.get("started_at"),
        "completed_at": row.get("completed_at"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }
    if steps is not None:
        data["steps"] = [campaign_step_public(step) for step in steps]
    return data


def outreach_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "lead_id": row["lead_id"],
        "campaign_id": row.get("campaign_id"),
        "draft_type": row.get("draft_type", "email"),
        "subject": row.get("subject"),
        "body": row.get("body", ""),
        "tone": row.get("tone", "professional"),
        "mode": row.get("mode", "template"),
        "status": row.get("status", "draft"),
        "warnings": _json(row.get("warnings"), []),
        "verified_fields": _json(row.get("verified_fields"), []),
        "is_simulated": bool(row.get("is_simulated", 0)),
        "simulated_label": "SIMULATED" if row.get("is_simulated") else None,
        "approval_note": row.get("approval_note"),
        "approved_at": row.get("approved_at"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "lead_company_name": row.get("lead_company_name"),
        "lead_pipeline_stage": row.get("lead_pipeline_stage"),
        "campaign_name": row.get("campaign_name"),
    }
