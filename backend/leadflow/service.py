"""AI LeadFlow onboarding persistence and validation.

All records are workspace-scoped. The service reuses the existing activity log
and never exposes secrets or invents approved knowledge.
"""

from __future__ import annotations

import json
from typing import Any

from ..database import Database, fetch_all, fetch_one, utc_now
from ..services.activity import log_activity
from ..tenancy import new_id
from .models import (
    KNOWLEDGE_KIND_VALUES,
    AutonomyConfigUpdate,
    BusinessProfileUpdate,
    CommunicationConfigUpdate,
    FollowUpPolicyUpdate,
    KnowledgeItemCreate,
    KnowledgeItemUpdate,
    LeadQualificationConfigUpdate,
    OnboardingUpdate,
    OperatingHours,
)

DEFAULT_OPERATING_HOURS: dict[str, Any] = {
    "timezone": "UTC",
    "monday": "",
    "tuesday": "",
    "wednesday": "",
    "thursday": "",
    "friday": "",
    "saturday": "",
    "sunday": "",
    "notes": "",
}

DEFAULT_COMMUNICATION: dict[str, Any] = {
    "enabled_channels": [],
    "preferred_channel": None,
    "preferred_language": "en",
    "response_style": "professional",
    "communication_preferences": {},
    "crm_information": {},
    "follow_up_rules": [],
}

DEFAULT_QUALIFICATION: dict[str, Any] = {
    "target_industries": [],
    "service_areas": [],
    "desired_customer_types": [],
    "qualification_criteria": [],
    "disqualification_criteria": [],
    "min_score": None,
}

DEFAULT_FOLLOW_UP: dict[str, Any] = {
    "follow_ups_enabled": False,
    "external_sending_enabled": False,
    "permitted_intervals_hours": [],
    "max_attempts": 0,
    "consent_requirement": "explicit",
    "stop_conditions": [],
    "channel": "email",
}

DEFAULT_AUTONOMY: dict[str, Any] = {
    "automation_level": "none",
    "auto_replies_enabled": False,
    "explicit_authorization": False,
    "authorization_note": "",
    "permitted_auto_reply_channels": [],
    "low_risk_only": True,
    "require_approved_knowledge_only": True,
    "human_review_required": True,
}

REQUIRED_SECTIONS = (
    "business",
    "communication",
    "knowledge",
    "qualification",
    "follow_up",
    "autonomy",
)


class OnboardingNotFound(LookupError):
    pass


def _json(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return fallback


def _dict(value: Any, fallback: dict[str, Any]) -> dict[str, Any]:
    result = _json(value, {})
    return result if isinstance(result, dict) else dict(fallback)


def _list(value: Any) -> list[Any]:
    result = _json(value, [])
    return result if isinstance(result, list) else []


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _default_profile(workspace_id: str, now: str) -> dict[str, Any]:
    return {
        "workspace_id": workspace_id,
        "business_name": "",
        "website": "",
        "industry": "",
        "country": "",
        "service_regions_json": "[]",
        "business_description": "",
        "services_offered_json": "[]",
        "operating_hours_json": _dump(DEFAULT_OPERATING_HOURS),
        "public_contact_channels_json": "[]",
        "communication_json": _dump(DEFAULT_COMMUNICATION),
        "qualification_json": _dump(DEFAULT_QUALIFICATION),
        "follow_up_json": _dump(DEFAULT_FOLLOW_UP),
        "autonomy_json": _dump(DEFAULT_AUTONOMY),
        "onboarding_status": "draft",
        "completed_at": None,
        "created_at": now,
        "updated_at": now,
    }


def _row(conn, workspace_id: str) -> dict[str, Any]:
    return fetch_one(
        conn,
        "SELECT * FROM leadflow_customer_profiles WHERE workspace_id = ?",
        (workspace_id,),
    ) or _default_profile(workspace_id, utc_now())


def _completion(profile: dict[str, Any], knowledge_count: int) -> dict[str, Any]:
    services = _list(profile.get("services_offered_json"))
    regions = _list(profile.get("service_regions_json"))
    channels = _list(profile.get("public_contact_channels_json"))
    communication = _dict(profile.get("communication_json"), DEFAULT_COMMUNICATION)
    qualification = _dict(profile.get("qualification_json"), DEFAULT_QUALIFICATION)
    follow_up = _dict(profile.get("follow_up_json"), DEFAULT_FOLLOW_UP)
    autonomy = _dict(profile.get("autonomy_json"), DEFAULT_AUTONOMY)

    sections = {
        "business": bool(
            profile.get("business_name")
            and profile.get("website")
            and profile.get("industry")
            and profile.get("country")
            and services
            and regions
            and channels
        ),
        "communication": bool(communication.get("enabled_channels")),
        "knowledge": knowledge_count > 0,
        "qualification": bool(
            qualification.get("target_industries")
            or qualification.get("service_areas")
            or qualification.get("qualification_criteria")
        ),
        "follow_up": bool(
            follow_up.get("consent_requirement")
            and (not follow_up.get("follow_ups_enabled") or follow_up.get("permitted_intervals_hours"))
        ),
        "autonomy": bool(autonomy.get("automation_level")),
    }
    complete = all(sections.values()) and profile.get("onboarding_status") == "complete"
    return {
        "status": profile.get("onboarding_status", "draft"),
        "sections": sections,
        "complete": complete,
        "required_sections": list(REQUIRED_SECTIONS),
        "missing": [name for name, done in sections.items() if not done],
    }


def profile_public(conn, workspace_id: str) -> dict[str, Any]:
    profile = _row(conn, workspace_id)
    knowledge_count = _knowledge_count(conn, workspace_id)
    approved_knowledge_count = _knowledge_count(conn, workspace_id, approved_only=True)
    return {
        "business_name": profile.get("business_name", ""),
        "website": profile.get("website", ""),
        "industry": profile.get("industry", ""),
        "country": profile.get("country", ""),
        "service_regions": _list(profile.get("service_regions_json")),
        "business_description": profile.get("business_description", ""),
        "services_offered": _list(profile.get("services_offered_json")),
        "operating_hours": _dict(profile.get("operating_hours_json"), DEFAULT_OPERATING_HOURS),
        "public_contact_channels": _list(profile.get("public_contact_channels_json")),
        "communication": _dict(profile.get("communication_json"), DEFAULT_COMMUNICATION),
        "qualification": _dict(profile.get("qualification_json"), DEFAULT_QUALIFICATION),
        "follow_up": _dict(profile.get("follow_up_json"), DEFAULT_FOLLOW_UP),
        "autonomy": _dict(profile.get("autonomy_json"), DEFAULT_AUTONOMY),
        "knowledge_item_count": knowledge_count,
        "approved_knowledge_count": approved_knowledge_count,
        "completion": _completion(profile, approved_knowledge_count),
        "created_at": profile.get("created_at"),
        "updated_at": profile.get("updated_at"),
        "completed_at": profile.get("completed_at"),
    }


def get_onboarding(db: Database, workspace_id: str) -> dict[str, Any]:
    with db.session() as conn:
        profile = profile_public(conn, workspace_id)
        knowledge = [
            knowledge_public(row)
            for row in fetch_all(
                conn,
                """SELECT * FROM leadflow_knowledge_items
                   WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 100""",
                (workspace_id,),
            )
        ]
    return {"profile": profile, "knowledge": knowledge}


def _merge_section(
    existing_json: Any,
    defaults: dict[str, Any],
    supplied: dict[str, Any],
) -> dict[str, Any]:
    current = _dict(existing_json, defaults)
    return {**defaults, **current, **supplied}


def _knowledge_count(
    conn, workspace_id: str, *, approved_only: bool = False
) -> int:
    where = "workspace_id = ?"
    params: tuple[Any, ...] = (workspace_id,)
    if approved_only:
        where += " AND approved = 1"
    return int(
        (
            fetch_one(
                conn,
                f"SELECT COUNT(*) AS c FROM leadflow_knowledge_items WHERE {where}",
                params,
            )
            or {}
        ).get("c")
        or 0
    )


def _validate_completion(profile: dict[str, Any], knowledge_count: int) -> None:
    completion = _completion(profile, knowledge_count)
    if completion["missing"]:
        raise ValueError(
            "Onboarding cannot be completed until these sections have data: "
            + ", ".join(completion["missing"])
            + "."
        )


def _downgrade_if_incomplete(conn, workspace_id: str) -> bool:
    """Never keep a stale ``complete`` status after data is removed."""

    profile = _row(conn, workspace_id)
    if profile.get("onboarding_status") != "complete":
        return False
    approved = _knowledge_count(conn, workspace_id, approved_only=True)
    if not _completion(profile, approved)["missing"]:
        return False
    conn.execute(
        "UPDATE leadflow_customer_profiles "
        "SET onboarding_status = 'in_progress', completed_at = NULL, updated_at = ? "
        "WHERE workspace_id = ?",
        (utc_now(), workspace_id),
    )
    return True


def update_onboarding(
    db: Database,
    workspace_id: str,
    payload: OnboardingUpdate,
    *,
    actor: str = "customer",
) -> dict[str, Any]:
    if payload.model_dump(exclude_unset=True, exclude_none=True) == {}:
        raise ValueError("No onboarding fields were supplied.")
    with db.session() as conn:
        existing = _row(conn, workspace_id)
        now = utc_now()
        changed: list[str] = []

        if payload.business is not None:
            supplied = payload.business.model_dump(exclude_unset=True)
            for key in (
                "business_name",
                "website",
                "industry",
                "country",
                "business_description",
            ):
                if key in supplied:
                    existing[key] = supplied[key] or ""
            if "service_regions" in supplied:
                existing["service_regions_json"] = _dump(supplied["service_regions"] or [])
            if "services_offered" in supplied:
                existing["services_offered_json"] = _dump(supplied["services_offered"] or [])
            if "operating_hours" in supplied:
                hours = {**_dict(existing.get("operating_hours_json"), DEFAULT_OPERATING_HOURS)}
                hours.update(supplied["operating_hours"] or {})
                existing["operating_hours_json"] = _dump(hours)
            if "public_contact_channels" in supplied:
                existing["public_contact_channels_json"] = _dump(
                    supplied["public_contact_channels"] or []
                )
            changed.append("business")

        if payload.communication is not None:
            supplied = payload.communication.model_dump(exclude_unset=True)
            merged = _merge_section(
                existing.get("communication_json"), DEFAULT_COMMUNICATION, supplied
            )
            CommunicationConfigUpdate.model_validate(merged)
            existing["communication_json"] = _dump(merged)
            changed.append("communication")

        if payload.qualification is not None:
            supplied = payload.qualification.model_dump(exclude_unset=True)
            merged = _merge_section(
                existing.get("qualification_json"), DEFAULT_QUALIFICATION, supplied
            )
            LeadQualificationConfigUpdate.model_validate(merged)
            existing["qualification_json"] = _dump(merged)
            changed.append("qualification")

        if payload.follow_up is not None:
            supplied = payload.follow_up.model_dump(exclude_unset=True)
            merged = _merge_section(
                existing.get("follow_up_json"), DEFAULT_FOLLOW_UP, supplied
            )
            follow_up = FollowUpPolicyUpdate.model_validate(merged)
            # Guard rails are enforced twice: model defaults and service.
            if follow_up.follow_ups_enabled and not follow_up.permitted_intervals_hours:
                raise ValueError(
                    "Follow-ups cannot be enabled without at least one permitted interval."
                )
            if follow_up.follow_ups_enabled and follow_up.max_attempts <= 0:
                raise ValueError(
                    "Follow-ups cannot be enabled without a positive maximum attempt count."
                )
            existing["follow_up_json"] = _dump(follow_up.model_dump())
            changed.append("follow_up")

        if payload.autonomy is not None:
            supplied = payload.autonomy.model_dump(exclude_unset=True)
            merged = _merge_section(
                existing.get("autonomy_json"), DEFAULT_AUTONOMY, supplied
            )
            autonomy = AutonomyConfigUpdate.model_validate(merged)
            if autonomy.auto_replies_enabled:
                if not (
                    autonomy.explicit_authorization
                    and autonomy.low_risk_only
                    and autonomy.require_approved_knowledge_only
                ):
                    raise ValueError(
                        "Auto-replies require explicit authorization, low-risk-only mode, "
                        "and approved-knowledge-only responses."
                    )
                if autonomy.automation_level != "authorized_auto_reply":
                    raise ValueError(
                        "Auto-replies require the 'authorized_auto_reply' automation level."
                    )
            existing["autonomy_json"] = _dump(autonomy.model_dump())
            changed.append("autonomy")

        if payload.status is not None:
            if payload.status == "complete":
                _validate_completion(
                    existing, _knowledge_count(conn, workspace_id, approved_only=True)
                )
                existing["completed_at"] = utc_now()
            else:
                existing["completed_at"] = None
            existing["onboarding_status"] = payload.status
            changed.append("status")
        elif existing.get("onboarding_status") == "complete":
            # Editing configuration can invalidate a previous completion.
            # Never claim completion while a required section is missing.
            if _completion(
                existing, _knowledge_count(conn, workspace_id, approved_only=True)
            )["missing"]:
                existing["onboarding_status"] = "in_progress"
                existing["completed_at"] = None
                changed.append("status")

        existing["updated_at"] = now
        conn.execute(
            """
            INSERT INTO leadflow_customer_profiles (
                workspace_id, business_name, website, industry, country,
                service_regions_json, business_description, services_offered_json,
                operating_hours_json, public_contact_channels_json,
                communication_json, qualification_json, follow_up_json,
                autonomy_json, onboarding_status, completed_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(workspace_id) DO UPDATE SET
                business_name = excluded.business_name,
                website = excluded.website,
                industry = excluded.industry,
                country = excluded.country,
                service_regions_json = excluded.service_regions_json,
                business_description = excluded.business_description,
                services_offered_json = excluded.services_offered_json,
                operating_hours_json = excluded.operating_hours_json,
                public_contact_channels_json = excluded.public_contact_channels_json,
                communication_json = excluded.communication_json,
                qualification_json = excluded.qualification_json,
                follow_up_json = excluded.follow_up_json,
                autonomy_json = excluded.autonomy_json,
                onboarding_status = excluded.onboarding_status,
                completed_at = excluded.completed_at,
                updated_at = excluded.updated_at
            """,
            (
                workspace_id,
                existing.get("business_name", ""),
                existing.get("website", ""),
                existing.get("industry", ""),
                existing.get("country", ""),
                str(existing.get("service_regions_json", "[]")),
                existing.get("business_description", ""),
                str(existing.get("services_offered_json", "[]")),
                str(existing.get("operating_hours_json", "{}")),
                str(existing.get("public_contact_channels_json", "[]")),
                str(existing.get("communication_json", "{}")),
                str(existing.get("qualification_json", "{}")),
                str(existing.get("follow_up_json", "{}")),
                str(existing.get("autonomy_json", "{}")),
                existing.get("onboarding_status", "draft"),
                existing.get("completed_at"),
                existing.get("created_at", now),
                existing.get("updated_at", now),
            ),
        )
        log_activity(
            conn,
            "leadflow.onboarding_updated",
            "AI LeadFlow onboarding configuration was updated.",
            agent_id=actor,
            metadata={"sections": sorted(changed)},
            workspace_id=workspace_id,
        )
        profile = profile_public(conn, workspace_id)
    return {"profile": profile, "message": "Onboarding configuration saved."}


def knowledge_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "kind": row.get("kind", "faq"),
        "title": row.get("title", ""),
        "content": row.get("content", ""),
        "metadata": _dict(row.get("metadata_json"), {}),
        "approved": bool(row.get("approved", 1)),
        "created_by": row.get("created_by", ""),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def create_knowledge(
    db: Database,
    workspace_id: str,
    payload: KnowledgeItemCreate,
    *,
    actor: str = "customer",
) -> dict[str, Any]:
    item_id = new_id()
    now = utc_now()
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO leadflow_knowledge_items
                (id, workspace_id, kind, title, content, metadata_json, approved,
                 created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item_id,
                workspace_id,
                payload.kind,
                payload.title,
                payload.content,
                _dump(payload.metadata),
                int(payload.approved),
                actor,
                now,
                now,
            ),
        )
        log_activity(
            conn,
            "leadflow.knowledge_created",
            f"Approved knowledge entry added: {payload.title}",
            agent_id=actor,
            metadata={"knowledge_id": item_id, "kind": payload.kind},
            workspace_id=workspace_id,
        )
        row = fetch_one(
            conn,
            "SELECT * FROM leadflow_knowledge_items WHERE id = ? AND workspace_id = ?",
            (item_id, workspace_id),
        )
    return knowledge_public(row)  # type: ignore[arg-type]


def list_knowledge(
    db: Database,
    workspace_id: str,
    *,
    kind: str | None = None,
    approved_only: bool = True,
) -> list[dict[str, Any]]:
    where = ["workspace_id = ?"]
    params: list[Any] = [workspace_id]
    if kind:
        if kind not in KNOWLEDGE_KIND_VALUES:
            raise ValueError(f"Unknown knowledge kind '{kind}'.")
        where.append("kind = ?")
        params.append(kind)
    if approved_only:
        where.append("approved = 1")
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM leadflow_knowledge_items WHERE "
            + " AND ".join(where)
            + " ORDER BY created_at DESC LIMIT 300",
            tuple(params),
        )
    return [knowledge_public(row) for row in rows]


def update_knowledge(
    db: Database,
    workspace_id: str,
    item_id: str,
    payload: KnowledgeItemUpdate,
    *,
    actor: str = "customer",
) -> dict[str, Any]:
    updates = payload.model_dump(exclude_unset=True, exclude_none=True)
    if not updates:
        raise ValueError("No knowledge fields were supplied.")
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM leadflow_knowledge_items WHERE id = ? AND workspace_id = ?",
            (item_id, workspace_id),
        )
        if not row:
            raise OnboardingNotFound("Knowledge item not found.")
        kind = updates.get("kind", row["kind"])
        title = updates.get("title", row["title"])
        content = updates.get("content", row["content"])
        metadata = updates.get("metadata", _dict(row.get("metadata_json"), {}))
        approved = int(updates.get("approved", bool(row.get("approved", 1))))
        conn.execute(
            """
            UPDATE leadflow_knowledge_items
            SET kind = ?, title = ?, content = ?, metadata_json = ?, approved = ?,
                updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (kind, title, content, _dump(metadata), approved, utc_now(), item_id, workspace_id),
        )
        log_activity(
            conn,
            "leadflow.knowledge_updated",
            f"Approved knowledge entry updated: {title}",
            agent_id=actor,
            metadata={"knowledge_id": item_id},
            workspace_id=workspace_id,
        )
        _downgrade_if_incomplete(conn, workspace_id)
        updated = fetch_one(
            conn,
            "SELECT * FROM leadflow_knowledge_items WHERE id = ? AND workspace_id = ?",
            (item_id, workspace_id),
        )
    return knowledge_public(updated)  # type: ignore[arg-type]


def delete_knowledge(db: Database, workspace_id: str, item_id: str) -> bool:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT id FROM leadflow_knowledge_items WHERE id = ? AND workspace_id = ?",
            (item_id, workspace_id),
        )
        if not row:
            raise OnboardingNotFound("Knowledge item not found.")
        conn.execute(
            "DELETE FROM leadflow_knowledge_items WHERE id = ? AND workspace_id = ?",
            (item_id, workspace_id),
        )
        _downgrade_if_incomplete(conn, workspace_id)
        log_activity(
            conn,
            "leadflow.knowledge_deleted",
            "Approved knowledge entry was removed.",
            agent_id="customer",
            metadata={"knowledge_id": item_id},
            workspace_id=workspace_id,
        )
    return True


def qualification_criteria_for_workspace(
    db: Database, workspace_id: str
) -> dict[str, Any]:
    """Translate onboarding rules into the existing qualification engine shape.

    This does not create a second scorer: callers pass the returned object to
    ``backend.leads.qualification``/``QualifyRequest``.
    """

    with db.session() as conn:
        profile = _row(conn, workspace_id)
    config = _dict(profile.get("qualification_json"), DEFAULT_QUALIFICATION)
    target_industries = _list(config.get("target_industries"))
    criteria = _list(config.get("qualification_criteria"))
    customer_types = _list(config.get("desired_customer_types"))
    regions = _list(config.get("service_areas"))
    country = str(profile.get("country") or "").strip()
    return {
        "industries": target_industries,
        "countries": [country] if country else [],
        "regions": regions,
        "keywords": target_industries + criteria + customer_types,
        "services": _list(profile.get("services_offered_json")),
        "needs": criteria + customer_types,
        "min_score": config.get("min_score"),
    }


def external_sending_allowed(db: Database, workspace_id: str) -> bool:
    """Central guard: default false; never inferred from other settings."""

    with db.session() as conn:
        profile = _row(conn, workspace_id)
    follow_up = _dict(profile.get("follow_up_json"), DEFAULT_FOLLOW_UP)
    return bool(follow_up.get("external_sending_enabled"))
