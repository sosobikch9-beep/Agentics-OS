"""JSON serialization helpers for lead-generation rows.

These helpers mirror the existing ``backend.serializers`` style: SQLite rows in,
plain JSON-safe dicts out. A workspace identifier is deliberately not exposed in
public shapes; callers already operate inside one workspace.
"""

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


def lead_public(
    row: dict[str, Any], *, is_duplicate: bool | None = None
) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "name": row["name"],
        "legal_name": row.get("legal_name"),
        "domain": row.get("domain"),
        "website": row.get("website"),
        "industry": row.get("industry"),
        "country": row.get("country"),
        "region": row.get("region"),
        "city": row.get("city"),
        "description": row.get("description", ""),
        "source_id": row.get("source_id"),
        "source_type": row.get("source_type", "manual"),
        "source_url": row.get("source_url"),
        "verification_status": row.get("verification_status", "unverified"),
        "verified_at": row.get("verified_at"),
        "contact_email": row.get("contact_email"),
        "contact_phone": row.get("contact_phone"),
        "contact_name": row.get("contact_name"),
        "contact_role": row.get("contact_role"),
        "contact_source": row.get("contact_source"),
        "contact_verified": bool(row.get("contact_verified", 0)),
        "status": row.get("status", "new"),
        "stage": row.get("stage", "discovered"),
        "owner_agent_id": row.get("owner_agent_id"),
        "score": row.get("score"),
        "score_mode": row.get("score_mode"),
        "notes": row.get("notes", ""),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }
    if is_duplicate is not None:
        data["is_duplicate"] = bool(is_duplicate)
    return data


def source_public(row: dict[str, Any]) -> dict[str, Any]:
    reference = _json(row.get("raw_reference"), None)
    data = {
        "id": row["id"],
        "name": row["name"],
        "provider": row.get("provider", ""),
        "query": row.get("query", ""),
        "external_id": row.get("external_id"),
        "url": row.get("url"),
        "retrieved_at": row.get("retrieved_at"),
        "verification_status": row.get("verification_status", "unverified"),
        "raw_reference": reference,
        "created_at": row.get("created_at"),
    }
    if isinstance(reference, dict) and isinstance(reference.get("urls"), list):
        data["urls"] = reference["urls"]
    return data


def campaign_public(row: dict[str, Any]) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "name": row["name"],
        "goal": row.get("goal", ""),
        "status": row.get("status", "draft"),
        "icp": _json(row.get("icp_json"), {}),
        "budget": _json(row.get("budget_json"), {}),
        "start_date": row.get("start_date"),
        "end_date": row.get("end_date"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }
    if "lead_count" in row:
        data["lead_count"] = row.get("lead_count") or 0
    return data


def qualification_public(row: dict[str, Any]) -> dict[str, Any]:
    confidence_blob = _json(row.get("confidence_json"), {})
    if not isinstance(confidence_blob, dict):
        confidence_blob = {}
    factors = confidence_blob.get("factors")
    if not isinstance(factors, list):
        factors = []
    confidence = confidence_blob.get("confidence")
    if not isinstance(confidence, dict):
        confidence = {}
    data_quality = confidence_blob.get("data_quality")
    if not isinstance(data_quality, dict):
        data_quality = {}
    return {
        "id": row["id"],
        "lead_id": row["lead_id"],
        "score": row.get("score", 0),
        "mode": row.get("mode", "heuristic"),
        "criteria": _json(row.get("criteria_json"), {}),
        "rationale": row.get("rationale", ""),
        "evidence": _json(row.get("evidence_json"), []),
        "factors": factors,
        "breakdown": _json(row.get("breakdown_json"), {}),
        "limitations": _json(row.get("limitations_json"), []),
        "confidence": confidence,
        "data_quality": data_quality,
        "disclaimer": str(confidence_blob.get("disclaimer") or ""),
        "created_by": row.get("created_by", "ceo"),
        "created_at": row.get("created_at"),
    }


def outreach_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "campaign_id": row.get("campaign_id"),
        "lead_id": row["lead_id"],
        "subject": row.get("subject", ""),
        "body": row.get("body", ""),
        "status": row.get("status", "draft"),
        "created_by": row.get("created_by", "copywriter"),
        "approved_by": row.get("approved_by"),
        "approved_at": row.get("approved_at"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        # Outreach decisions never trigger delivery in this version.
        "sent": False,
    }


def enrichment_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "lead_id": row["lead_id"],
        "provider": row.get("provider", ""),
        "status": row.get("status", ""),
        "fields": _json(row.get("fields_json"), {}),
        "evidence": _json(row.get("evidence_json"), []),
        "error": row.get("error"),
        "created_at": row.get("created_at"),
    }


def lead_activity_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "lead_id": row["lead_id"],
        "type": row["type"],
        "message": row["message"],
        "metadata": _json(row.get("metadata_json"), {}),
        "agent_id": row.get("agent_id"),
        "created_at": row.get("created_at"),
    }
