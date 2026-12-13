"""Execution tool registry.

Tools are explicit capabilities the execution layer can invoke. Every invocation
is validated, policy-checked, and audited. Handlers must return real results or
raise errors; no fake success states.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from ..config import get_config
from ..database import fetch_all, fetch_one, utc_now
from .activity import log_activity
from .autonomy import evaluate_tool, get_policy

class ToolDenied(RuntimeError):
    pass


class ToolExecutionError(RuntimeError):
    pass


ToolHandler = Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]


def _safe_exports_dir(workspace_id: str) -> Path:
    root = get_config().data_dir / "workspace_exports" / workspace_id
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _resolve_sandbox_path(workspace_id: str, relative_path: str) -> Path:
    if not relative_path or relative_path.strip() == "":
        raise ToolExecutionError("path is required.")
    root = _safe_exports_dir(workspace_id)
    candidate = (root / relative_path).resolve()
    if root not in candidate.parents and candidate != root:
        raise ToolDenied("File access outside the workspace sandbox is not allowed.")
    return candidate


def _tool(name, description, category, risk_level, reversible, impact, schema, handler, permission="task.execute"):
    return {
        "name": name,
        "description": description,
        "category": category,
        "risk_level": risk_level,
        "reversible": reversible,
        "impact": impact,
        "input_schema": schema,
        "handler": handler,
        "permission": permission,
    }


def _handle_memory_create(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    title = str(args.get("title") or "").strip()
    content = str(args.get("content") or "").strip()
    if not title or not content:
        raise ToolExecutionError("title and content are required.")
    memory_id = uuid.uuid4().hex
    now = utc_now()
    ctx["conn"].execute(
        """
        INSERT INTO memories (id, workspace_id, title, content, category, source, agent_id, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            memory_id,
            ctx["workspace_id"],
            title[:160],
            content[:20000],
            str(args.get("category") or "execution")[:40],
            str(args.get("source") or "tool:workspace.memory.create")[:300],
            args.get("agent_id"),
            now,
        ),
    )
    return {"memory_id": memory_id, "title": title[:160], "stored": True}


def _handle_file_write(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    path = _resolve_sandbox_path(ctx["workspace_id"], str(args.get("path") or ""))
    content = args.get("content")
    if not isinstance(content, str):
        raise ToolExecutionError("content must be a string.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return {"path": str(path), "bytes": len(content.encode("utf-8")), "written": True}


def _handle_file_read(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    path = _resolve_sandbox_path(ctx["workspace_id"], str(args.get("path") or ""))
    if not path.exists() or not path.is_file():
        raise ToolExecutionError("File not found in workspace sandbox.")
    content = path.read_text(encoding="utf-8")
    max_chars = max(1, min(int(args.get("max_chars") or 20000), 200000))
    return {"path": str(path), "content": content[:max_chars], "truncated": len(content) > max_chars}


def _handle_lead_upsert(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    from ..leads.services import create_lead

    name = str(args.get("name") or "").strip()
    if not name:
        raise ToolExecutionError("name is required.")
    lead = create_lead(
        ctx["db"],
        ctx["workspace_id"],
        {
            "name": name,
            "domain": args.get("domain"),
            "website": args.get("website"),
            "industry": args.get("industry"),
            "country": args.get("country"),
            "region": args.get("region"),
            "city": args.get("city"),
            "description": args.get("description") or "",
            "contact_email": args.get("contact_email"),
            "contact_phone": args.get("contact_phone"),
            "contact_name": args.get("contact_name"),
            "contact_role": args.get("contact_role"),
            "source_type": "manual",
            "source_name": "tool_registry",
            "status": args.get("status") or "new",
            "stage": args.get("stage") or "discovered",
            "notes": args.get("notes") or "",
        },
        source_type="manual",
    )
    return {"lead": lead, "stored": True}


def _handle_outreach_draft(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    lead_id = str(args.get("lead_id") or "").strip()
    body = str(args.get("body") or "").strip()
    subject = str(args.get("subject") or "").strip()
    if not lead_id or not body:
        raise ToolExecutionError("lead_id and body are required.")
    lead = fetch_one(
        ctx["conn"],
        "SELECT id FROM leads WHERE id = ? AND workspace_id = ?",
        (lead_id, ctx["workspace_id"]),
    )
    if not lead:
        raise ToolExecutionError("Lead not found in this workspace.")
    draft_id = uuid.uuid4().hex
    now = utc_now()
    ctx["conn"].execute(
        """
        INSERT INTO outreach_drafts
            (id, workspace_id, campaign_id, lead_id, subject, body, status, created_by, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?)
        """,
        (
            draft_id,
            ctx["workspace_id"],
            args.get("campaign_id"),
            lead_id,
            subject[:200],
            body[:20000],
            str(args.get("created_by") or "system")[:60],
            now,
            now,
        ),
    )
    return {"draft_id": draft_id, "lead_id": lead_id, "status": "draft", "stored": True, "sent": False}


def _handle_http_request(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    # Real HTTP requests are policy/config gated. Default deny unless integration allowlist exists.
    import httpx
    from urllib.parse import urlparse

    url = str(args.get("url") or "").strip()
    method = str(args.get("method") or "GET").upper()
    if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        raise ToolExecutionError("Unsupported HTTP method.")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ToolExecutionError("A valid http/https URL is required.")
    integration = fetch_one(
        ctx["conn"],
        """
        SELECT * FROM tool_integrations
        WHERE workspace_id = ? AND tool_name = 'http.request' AND status = 'active'
        ORDER BY updated_at DESC LIMIT 1
        """,
        (ctx["workspace_id"],),
    )
    allowlist: list[str] = []
    if integration:
        try:
            cfg = json.loads(integration.get("config_json") or "{}")
            allowlist = [str(x).lower() for x in (cfg.get("allowed_hosts") or []) if str(x).strip()]
        except Exception:
            allowlist = []
    host = (parsed.hostname or "").lower()
    if not allowlist or host not in allowlist:
        raise ToolDenied(
            "HTTP tool is not configured for this host. Add an active tool integration with allowed_hosts."
        )
    timeout = max(1, min(int(args.get("timeout_seconds") or 15), 30))
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.request(method, url, headers=args.get("headers") or {}, content=args.get("body"))
    return {
        "url": url,
        "method": method,
        "status_code": resp.status_code,
        "headers": dict(list(resp.headers.items())[:20]),
        "body_preview": resp.text[:10000],
        "truncated": len(resp.text) > 10000,
    }


def _handle_email_draft(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    to = str(args.get("to") or "").strip()
    subject = str(args.get("subject") or "").strip()
    body = str(args.get("body") or "").strip()
    if not to or not subject or not body:
        raise ToolExecutionError("to, subject, and body are required.")
    # Draft-only: stored as a local artifact. No sending.
    draft = {
        "to": to,
        "subject": subject[:200],
        "body": body[:20000],
        "status": "draft",
        "sent": False,
        "mode": "draft_only",
    }
    path_dir = _safe_exports_dir(ctx["workspace_id"]) / "email_drafts"
    path_dir.mkdir(parents=True, exist_ok=True)
    draft_id = uuid.uuid4().hex
    path = path_dir / f"{draft_id}.json"
    path.write_text(json.dumps(draft, indent=2), encoding="utf-8")
    return {"draft_id": draft_id, "path": str(path), **draft}


# ---------------------------------------------------------------------------
# AI LeadFlow automation tools
#
# These handlers wrap existing lead/qualification/knowledge services. They are
# local-only: nothing sends email or messages. Response and follow-up tools
# always return sent=False.
# ---------------------------------------------------------------------------


def _handle_leadflow_validate(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    from ..leadflow.templates import TemplateNotFound, validate_payload

    template_id = str(args.get("template_id") or "").strip()
    if not template_id:
        raise ToolExecutionError("template_id is required.")
    try:
        result = validate_payload(
            template_id,
            args.get("input") if isinstance(args.get("input"), dict) else {},
            args.get("config") if isinstance(args.get("config"), dict) else {},
        )
    except TemplateNotFound as exc:
        raise ToolExecutionError(str(exc)) from exc
    if not result["valid"]:
        messages = "; ".join(str(item.get("msg")) for item in result["errors"]) or "Invalid payload."
        raise ToolExecutionError(f"Invalid template payload: {messages}")
    return {
        "valid": True,
        "template_id": result["template_id"],
        "template_version": result["template_version"],
        "input_keys": sorted((result.get("input") or {}).keys()),
    }


def _handle_lead_capture(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    from ..leads.serializers import lead_public
    from ..leads.services import create_lead, find_duplicates, get_lead, record_lead_activity
    from ..tenancy import new_id

    data = dict(args.get("lead") or {})
    name = str(data.get("name") or "").strip()
    if not name:
        raise ToolExecutionError("Lead name is required.")
    workspace_id = ctx["workspace_id"]
    source_type = str(data.get("source_type") or "api").strip() or "api"
    source_label = str(args.get("source_label") or "automation").strip() or "automation"
    reuse = bool(args.get("reuse_domain_duplicates", True))
    data["source_type"] = source_type

    with ctx["db"].session() as conn:
        matches = find_duplicates(
            workspace_id,
            conn,
            domain=data.get("domain") or data.get("website"),
            name=name,
            country=data.get("country"),
        )
    strong = next((m for m in matches if int(m.get("score") or 0) >= 100), None)

    # Record provenance for every capture attempt, including reused duplicates.
    provenance_id = new_id()
    now = utc_now()
    with ctx["db"].session() as conn:
        conn.execute(
            """
            INSERT INTO lead_sources
                (id, workspace_id, name, provider, query, external_id, url,
                 retrieved_at, raw_reference, verification_status, created_at)
            VALUES (?, ?, ?, ?, '', NULL, ?, ?, ?, 'unverified', ?)
            """,
            (
                provenance_id,
                workspace_id,
                source_label[:200],
                source_type[:60],
                data.get("source_url"),
                now,
                json.dumps({"input": data}, ensure_ascii=False, default=str)[:20000],
                now,
            ),
        )

    if strong and reuse:
        existing = get_lead(ctx["db"], workspace_id, strong["lead_id"])
        record_lead_activity(
            ctx["db"],
            workspace_id,
            strong["lead_id"],
            "lead.captured",
            f'Lead "{name}" captured again; reused existing record {strong["lead_id"]}.',
            metadata={
                "source_type": source_type,
                "provenance_id": provenance_id,
                "duplicate_of": strong["lead_id"],
            },
        )
        return {
            "lead": existing,
            "created": False,
            "duplicate_of": strong["lead_id"],
            "duplicates": matches,
            "provenance_id": provenance_id,
            "source_type": source_type,
            "sent": False,
        }

    lead = create_lead(
        ctx["db"],
        workspace_id,
        data,
        source_id=provenance_id,
        source_type=source_type,
    )
    return {
        "lead": lead,
        "created": True,
        "duplicate_of": None,
        "duplicates": matches,
        "provenance_id": provenance_id,
        "source_type": source_type,
        "sent": False,
    }


def _handle_lead_classify(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    from ..leadflow.service import qualification_criteria_for_workspace
    from ..leads.qualification import heuristic_qualification
    from ..leads.services import get_lead, persist_qualification

    lead_id = str(args.get("lead_id") or "").strip()
    if not lead_id:
        raise ToolExecutionError("lead_id is required.")
    workspace_id = ctx["workspace_id"]
    lead = get_lead(ctx["db"], workspace_id, lead_id)

    criteria = qualification_criteria_for_workspace(ctx["db"], workspace_id)
    overrides = args.get("overrides") if isinstance(args.get("overrides"), dict) else {}
    for key, value in overrides.items():
        if value not in (None, [], ""):
            criteria[key] = value

    result = heuristic_qualification(lead, criteria)
    persisted = persist_qualification(
        ctx["db"],
        workspace_id,
        lead_id,
        criteria,
        result,
        created_by="leadflow.automation",
    )
    min_score = criteria.get("min_score")
    meets_min = None if min_score is None else int(persisted["qualification"].get("score", 0)) >= int(min_score)
    return {
        **persisted,
        "criteria": criteria,
        "min_score": min_score,
        "meets_min_score": meets_min,
        "sent": False,
    }


def _handle_crm_upsert(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    from ..leads.services import create_lead, get_lead, update_lead

    workspace_id = ctx["workspace_id"]
    lead_id = str(args.get("lead_id") or "").strip()
    if lead_id:
        updates = {
            key: args.get(key)
            for key in ("stage", "status", "owner_agent_id", "notes")
            if args.get(key) not in (None, "")
        }
        if not updates:
            return {
                "lead": get_lead(ctx["db"], workspace_id, lead_id),
                "created": False,
                "updated_fields": [],
                "sent": False,
            }
        lead = update_lead(ctx["db"], workspace_id, lead_id, updates)
        return {
            "lead": lead,
            "created": False,
            "updated_fields": sorted(updates.keys()),
            "sent": False,
        }

    name = str(args.get("name") or "").strip()
    if not name:
        raise ToolExecutionError("Either lead_id or name is required.")
    lead = create_lead(
        ctx["db"],
        workspace_id,
        {
            "name": name,
            "stage": args.get("stage") or "discovered",
            "status": args.get("status") or "new",
            "owner_agent_id": args.get("owner_agent_id"),
            "notes": args.get("notes") or "",
            "source_type": "manual",
            "source_name": "automation.crm",
        },
        source_type="manual",
    )
    return {"lead": lead, "created": True, "updated_fields": [], "sent": False}


def _handle_crm_activity(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    from ..leads.services import record_lead_activity

    lead_id = str(args.get("lead_id") or "").strip()
    if not lead_id:
        raise ToolExecutionError("lead_id is required.")
    message = str(args.get("message") or "CRM activity recorded.").strip()[:1000]
    metadata = args.get("metadata") if isinstance(args.get("metadata"), dict) else {}
    result = record_lead_activity(
        ctx["db"],
        ctx["workspace_id"],
        lead_id,
        str(args.get("activity_type") or "crm.activity")[:80],
        message,
        metadata=metadata,
    )
    return {**result, "sent": False}


def _handle_knowledge_read(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    from ..leadflow.service import list_knowledge

    kinds = args.get("kinds") if isinstance(args.get("kinds"), list) else []
    max_items = max(1, min(int(args.get("max_items") or 5), 20))
    items = list_knowledge(ctx["db"], ctx["workspace_id"], approved_only=True)
    if kinds:
        wanted = {str(kind) for kind in kinds}
        items = [item for item in items if item.get("kind") in wanted]
    items = items[:max_items]
    return {
        "items": items,
        "count": len(items),
        "approved_only": True,
        "kinds": kinds,
        "sent": False,
    }


_RISKY_QUESTION_TERMS = (
    "price",
    "pricing",
    "cost",
    "fee",
    "discount",
    "refund",
    "return",
    "warranty",
    "guarantee",
    "policy",
    "contract",
    "terms",
    "payment",
)


def _handle_response_draft(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    from ..leadflow.service import list_knowledge
    from ..leads.services import get_lead, record_lead_activity

    lead_id = str(args.get("lead_id") or "").strip()
    if not lead_id:
        raise ToolExecutionError("lead_id is required.")
    workspace_id = ctx["workspace_id"]
    lead = get_lead(ctx["db"], workspace_id, lead_id)
    question = str(args.get("customer_question") or "").strip()
    channel = str(args.get("channel") or "email").strip() or "email"
    max_items = max(1, min(int(args.get("max_knowledge_items") or 5), 20))
    knowledge_ids = args.get("knowledge_ids") if isinstance(args.get("knowledge_ids"), list) else []

    items = list_knowledge(ctx["db"], workspace_id, approved_only=True)
    if knowledge_ids:
        wanted = {str(item_id) for item_id in knowledge_ids}
        items = [item for item in items if item.get("id") in wanted]
    items = items[:max_items]

    lowered = question.casefold()
    risky = any(term in lowered for term in _RISKY_QUESTION_TERMS)
    matched: list[dict[str, Any]] = []
    if question:
        words = {w for w in re.split(r"[^a-z0-9]+", lowered) if len(w) >= 4}
        for item in items:
            haystack = f"{item.get('title', '')} {item.get('content', '')}".casefold()
            if any(word in haystack for word in words):
                matched.append(item)
        if risky:
            # A price/policy question must be answered by an approved price or
            # policy entry, not by a generic FAQ.
            matched = [
                item
                for item in matched
                if item.get("kind") in ("approved_price", "business_policy")
            ]
    else:
        matched = items

    if not matched:
        reason = (
            "No approved knowledge entry answers this question. "
            "A human must review it before any response."
        )
        record_lead_activity(
            ctx["db"],
            workspace_id,
            lead_id,
            "response.escalated",
            "Customer response preparation escalated; no draft was created or sent.",
            metadata={"reason": reason, "sent": False},
        )
        return {
            "draft_id": None,
            "lead_id": lead_id,
            "channel": channel,
            "subject": "",
            "body": "",
            "grounded_knowledge_ids": [],
            "escalated": True,
            "requires_human_review": True,
            "reason": reason,
            "sent": False,
            "mode": "draft_only",
        }

    lead_name = lead.get("contact_name") or lead.get("name") or "there"
    subject = f"Re: {question[:120]}" if question else "Your inquiry"
    lines = [
        f"Hello {lead_name},",
        "",
        "Thank you for reaching out.",
        "",
        "Here is the approved information we can share:",
    ]
    for item in matched:
        content = str(item.get("content") or "").strip()
        if content:
            lines.append(f"- {item.get('title')}: {content}")
    lines.extend(
        [
            "",
            "If you need anything else, please reply and a team member will follow up.",
        ]
    )
    body = "\n".join(lines)

    draft_id = uuid.uuid4().hex
    now = utc_now()
    with ctx["db"].session() as conn:
        conn.execute(
            """
            INSERT INTO outreach_drafts
                (id, workspace_id, campaign_id, lead_id, subject, body, status,
                 created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'draft', 'leadflow.automation', ?, ?)
            """,
            (
                draft_id,
                workspace_id,
                args.get("campaign_id"),
                lead_id,
                subject[:200],
                body[:20000],
                now,
                now,
            ),
        )
    record_lead_activity(
        ctx["db"],
        workspace_id,
        lead_id,
        "response.drafted",
        "Customer response draft prepared from approved knowledge (not sent).",
        metadata={"draft_id": draft_id, "sent": False, "knowledge_ids": [i.get("id") for i in matched]},
    )
    return {
        "draft_id": draft_id,
        "lead_id": lead_id,
        "channel": channel,
        "subject": subject[:200],
        "body": body[:20000],
        "grounded_knowledge_ids": [item.get("id") for item in matched],
        "escalated": False,
        "requires_human_review": True,
        "reason": None,
        "sent": False,
        "mode": "draft_only",
    }


def _handle_followup_prepare(ctx: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    from datetime import datetime, timedelta, timezone

    from ..leadflow.service import DEFAULT_FOLLOW_UP, DEFAULT_COMMUNICATION, _dict
    from ..leads.services import get_lead, record_lead_activity
    from ..tenancy import new_id

    lead_id = str(args.get("lead_id") or "").strip()
    if not lead_id:
        raise ToolExecutionError("lead_id is required.")
    workspace_id = ctx["workspace_id"]
    lead = get_lead(ctx["db"], workspace_id, lead_id)

    with ctx["db"].session() as conn:
        profile = fetch_one(
            conn,
            "SELECT * FROM leadflow_customer_profiles WHERE workspace_id = ?",
            (workspace_id,),
        )
    follow_up = _dict((profile or {}).get("follow_up_json"), DEFAULT_FOLLOW_UP)
    communication = _dict((profile or {}).get("communication_json"), DEFAULT_COMMUNICATION)
    channel = (
        str(args.get("channel") or "").strip()
        or str(follow_up.get("channel") or "").strip()
        or "email"
    )
    default_interval = max(1, min(int(args.get("default_interval_hours") or 24), 720))
    intervals = [int(x) for x in (follow_up.get("permitted_intervals_hours") or []) if int(x) > 0]
    interval_hours = intervals[0] if intervals else default_interval
    scheduled_for = str(args.get("scheduled_for") or "").strip()
    if not scheduled_for:
        scheduled_for = (
            datetime.now(timezone.utc) + timedelta(hours=interval_hours)
        ).isoformat(timespec="seconds")

    policy_snapshot = {
        "follow_up": follow_up,
        "communication": communication,
        "external_sending_enabled": bool(follow_up.get("external_sending_enabled")),
        "channel": channel,
    }
    stop_reasons: list[str] = []
    supplied_reason = str(args.get("stop_reason") or "").strip()
    if supplied_reason:
        stop_reasons.append(supplied_reason)
    stop_conditions = [str(item) for item in (follow_up.get("stop_conditions") or []) if str(item).strip()]
    haystack = " ".join(
        [
            supplied_reason,
            str(lead.get("status") or ""),
            str(lead.get("stage") or ""),
            str(lead.get("notes") or ""),
        ]
    ).casefold()
    for condition in stop_conditions:
        if condition.casefold() in haystack:
            stop_reasons.append(f"stop_condition:{condition}")
    if str(lead.get("stage") or "") in ("not_interested", "converted", "archived"):
        stop_reasons.append(f"lead_stage:{lead.get('stage')}")
    if str(lead.get("status") or "") in ("not_interested", "converted", "lost", "archived"):
        stop_reasons.append(f"lead_status:{lead.get('status')}")

    consent_confirmed = bool(args.get("consent_confirmed", False))
    consent_requirement = str(follow_up.get("consent_requirement") or "explicit")

    with ctx["db"].session() as conn:
        attempts_row = fetch_one(
            conn,
            """
            SELECT COUNT(*) AS c FROM leadflow_follow_up_records
            WHERE workspace_id = ? AND lead_id = ? AND status IN ('due', 'completed')
            """,
            (workspace_id, lead_id),
        )
    attempt_count = int((attempts_row or {}).get("c") or 0)
    max_attempts = args.get("max_attempts_override")
    if max_attempts is None:
        max_attempts = int(follow_up.get("max_attempts") or 0)
    max_attempts = max(0, min(int(max_attempts or 0), 20))

    status = "due"
    reason = "Follow-up prepared; no message was sent."
    if not follow_up.get("follow_ups_enabled"):
        status = "suppressed"
        reason = "Follow-ups are disabled by the customer policy."
    elif consent_requirement == "explicit" and not consent_confirmed:
        status = "suppressed"
        reason = "Explicit consent has not been confirmed."
    elif stop_reasons:
        status = "suppressed"
        reason = "Stop condition met: " + "; ".join(dict.fromkeys(stop_reasons))
    elif max_attempts and attempt_count >= max_attempts:
        status = "suppressed"
        reason = f"Maximum follow-up attempts reached ({attempt_count}/{max_attempts})."

    record_id = new_id()
    now = utc_now()
    message_draft = str(args.get("message_intent") or "").strip()[:2000]
    with ctx["db"].session() as conn:
        conn.execute(
            """
            INSERT INTO leadflow_follow_up_records
                (id, workspace_id, lead_id, workflow_run_id, channel, status,
                 scheduled_for, reason, consent_confirmed, policy_snapshot_json,
                 message_draft, metadata_json, created_at, updated_at)
            VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record_id,
                workspace_id,
                lead_id,
                channel[:40],
                status,
                scheduled_for,
                reason,
                consent_confirmed,
                json.dumps(policy_snapshot, ensure_ascii=False, default=str),
                message_draft,
                json.dumps({"template": "follow_up_preparation"}, ensure_ascii=False),
                now,
                now,
            ),
        )
    record_lead_activity(
        ctx["db"],
        workspace_id,
        lead_id,
        "follow_up.prepared",
        f"Follow-up preparation recorded with status '{status}' (not sent).",
        metadata={"record_id": record_id, "status": status, "channel": channel},
    )
    return {
        "record_id": record_id,
        "lead_id": lead_id,
        "channel": channel,
        "status": status,
        "scheduled_for": scheduled_for,
        "reason": reason,
        "consent_confirmed": consent_confirmed,
        "attempt_count": attempt_count,
        "max_attempts": max_attempts,
        "external_sending_enabled": bool(follow_up.get("external_sending_enabled")),
        "sent": False,
        "mode": "preparation_only",
    }


def builtin_tools() -> dict[str, dict[str, Any]]:
    tools = [
        _tool("workspace.memory.create", "Store a workspace memory record.", "reversible", "low", True, "none",
              {"type":"object","required":["title","content"],"properties":{"title":{"type":"string"},"content":{"type":"string"},"category":{"type":"string"},"source":{"type":"string"}}},
              _handle_memory_create, "memory.write"),
        _tool("workspace.file.write", "Write a file inside the workspace sandbox export directory.", "reversible", "low", True, "none",
              {"type":"object","required":["path","content"],"properties":{"path":{"type":"string"},"content":{"type":"string"}}},
              _handle_file_write, "project.write"),
        _tool("workspace.file.read", "Read a file from the workspace sandbox export directory.", "read", "low", True, "none",
              {"type":"object","required":["path"],"properties":{"path":{"type":"string"},"max_chars":{"type":"integer"}}},
              _handle_file_read, "project.read"),
        _tool("crm.lead.upsert", "Create/store a lead record in the workspace CRM.", "reversible", "low", True, "none",
              {"type":"object","required":["name"],"properties":{"name":{"type":"string"},"domain":{"type":"string"},"website":{"type":"string"},"industry":{"type":"string"},"country":{"type":"string"},"contact_email":{"type":"string"}}},
              _handle_lead_upsert, "lead.write"),
        _tool("outreach.draft.create", "Create an outreach draft record (never sends).", "draft", "medium", True, "external_send",
              {"type":"object","required":["lead_id","body"],"properties":{"lead_id":{"type":"string"},"subject":{"type":"string"},"body":{"type":"string"},"campaign_id":{"type":"string"}}},
              _handle_outreach_draft, "lead.write"),
        _tool("email.draft.create", "Create a local email draft artifact (never sends).", "draft", "medium", True, "external_send",
              {"type":"object","required":["to","subject","body"],"properties":{"to":{"type":"string"},"subject":{"type":"string"},"body":{"type":"string"}}},
              _handle_email_draft, "project.write"),
        _tool("leadflow.input.validate", "Validate an automation template input/config payload.", "read", "low", True, "none",
              {"type":"object","required":["template_id"],"properties":{"template_id":{"type":"string"},"input":{"type":"object"},"config":{"type":"object"}}},
              _handle_leadflow_validate, "task.read"),
        _tool("leadflow.lead.capture", "Normalize, deduplicate, store and record provenance for an inbound lead.", "reversible", "low", True, "none",
              {"type":"object","required":["lead"],"properties":{"lead":{"type":"object"},"source_label":{"type":"string"},"reuse_domain_duplicates":{"type":"boolean"}}},
              _handle_lead_capture, "lead.write"),
        _tool("leadflow.lead.classify", "Apply workspace qualification rules and persist score/evidence.", "reversible", "low", True, "none",
              {"type":"object","required":["lead_id"],"properties":{"lead_id":{"type":"string"},"overrides":{"type":"object"},"save_evidence":{"type":"boolean"}}},
              _handle_lead_classify, "lead.write"),
        _tool("leadflow.crm.upsert", "Create or update a workspace CRM record and pipeline stage.", "reversible", "low", True, "none",
              {"type":"object","properties":{"lead_id":{"type":"string"},"name":{"type":"string"},"stage":{"type":"string"},"status":{"type":"string"},"owner_agent_id":{"type":"string"},"notes":{"type":"string"}}},
              _handle_crm_upsert, "lead.write"),
        _tool("leadflow.crm.activity", "Record a workspace-scoped lead/CRM activity (never sends).", "reversible", "low", True, "none",
              {"type":"object","required":["lead_id","message"],"properties":{"lead_id":{"type":"string"},"activity_type":{"type":"string"},"message":{"type":"string"},"metadata":{"type":"object"}}},
              _handle_crm_activity, "lead.write"),
        _tool("leadflow.knowledge.read", "Read approved business knowledge only.", "read", "low", True, "none",
              {"type":"object","properties":{"kinds":{"type":"array"},"max_items":{"type":"integer"}}},
              _handle_knowledge_read, "lead.read"),
        _tool("leadflow.response.draft", "Prepare a grounded customer response draft (never sends).", "draft", "low", True, "none",
              {"type":"object","required":["lead_id"],"properties":{"lead_id":{"type":"string"},"customer_question":{"type":"string"},"channel":{"type":"string"},"campaign_id":{"type":"string"},"tone":{"type":"string"},"knowledge_ids":{"type":"array"},"max_knowledge_items":{"type":"integer"}}},
              _handle_response_draft, "lead.write"),
        _tool("leadflow.followup.prepare", "Evaluate follow-up policy and prepare a due/suppressed record (never sends).", "reversible", "low", True, "none",
              {"type":"object","required":["lead_id"],"properties":{"lead_id":{"type":"string"},"channel":{"type":"string"},"scheduled_for":{"type":"string"},"message_intent":{"type":"string"},"consent_confirmed":{"type":"boolean"},"stop_reason":{"type":"string"},"default_interval_hours":{"type":"integer"},"max_attempts_override":{"type":"integer"}}},
              _handle_followup_prepare, "lead.write"),
        _tool("http.request", "Make an HTTP request to an explicitly allowlisted host.", "external", "high", False, "external_send",
              {"type":"object","required":["url"],"properties":{"url":{"type":"string"},"method":{"type":"string"},"headers":{"type":"object"},"body":{"type":"string"},"timeout_seconds":{"type":"integer"}}},
              _handle_http_request, "settings.write"),
    ]
    return {tool["name"]: tool for tool in tools}


def list_tools() -> list[dict[str, Any]]:
    return [
        {k: v for k, v in tool.items() if k != "handler"}
        for tool in builtin_tools().values()
    ]


def get_tool(name: str) -> dict[str, Any]:
    tool = builtin_tools().get(name)
    if not tool:
        raise ToolExecutionError(f"Unknown tool: {name}")
    return tool


def execute_tool(
    db,
    workspace_id: str,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    initiated_by: str = "system",
    actor_agent_id: str | None = None,
    workflow_run_id: str | None = None,
    workflow_step_id: str | None = None,
    approved: bool = False,
) -> dict[str, Any]:
    args = arguments or {}
    tool = get_tool(tool_name)
    started = time.time()
    started_at = utc_now()
    denial_reason: str | None = None
    failure_reason: str | None = None
    result: dict[str, Any] | None = None

    with db.session() as conn:
        policy = get_policy(conn, workspace_id)
        decision = evaluate_tool(policy, tool, approved=approved)
        if not decision.get("allowed"):
            execution_id = uuid.uuid4().hex
            denial_reason = decision.get("reason") or "Tool execution denied by policy."
            conn.execute(
                """
                INSERT INTO tool_executions
                    (id, workspace_id, tool_name, action, status, risk_level, initiated_by, actor_agent_id,
                     workflow_run_id, workflow_step_id, input_json, output_json, error, started_at, completed_at, duration_ms)
                VALUES (?, ?, ?, 'execute', 'denied', ?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, ?)
                """,
                (
                    execution_id, workspace_id, tool_name, tool["risk_level"], initiated_by, actor_agent_id,
                    workflow_run_id, workflow_step_id, json.dumps(args)[:20000], denial_reason,
                    started_at, utc_now(), int((time.time() - started) * 1000),
                ),
            )
            log_activity(
                conn,
                "tool.denied",
                f"Tool “{tool_name}” was denied: {denial_reason}",
                agent_id=actor_agent_id,
                metadata={"tool": tool_name, "reason": denial_reason},
                workspace_id=workspace_id,
            )
        else:
            ctx = {"db": db, "conn": conn, "workspace_id": workspace_id}
            execution_id = uuid.uuid4().hex
            try:
                output = tool["handler"](ctx, args)
                status = "completed"
                error = None
            except (ToolDenied, ToolExecutionError) as exc:
                status = "failed"
                output = {}
                error = str(exc)
            except Exception as exc:
                status = "failed"
                output = {}
                error = f"Unexpected tool error: {type(exc).__name__}: {exc}"

            completed_at = utc_now()
            conn.execute(
                """
                INSERT INTO tool_executions
                    (id, workspace_id, tool_name, action, status, risk_level, initiated_by, actor_agent_id,
                     workflow_run_id, workflow_step_id, input_json, output_json, error, started_at, completed_at, duration_ms)
                VALUES (?, ?, ?, 'execute', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    execution_id, workspace_id, tool_name, status, tool["risk_level"], initiated_by, actor_agent_id,
                    workflow_run_id, workflow_step_id, json.dumps(args)[:20000], json.dumps(output)[:20000], error,
                    started_at, completed_at, int((time.time() - started) * 1000),
                ),
            )
            log_activity(
                conn,
                "tool.executed" if status == "completed" else "tool.failed",
                f"Tool “{tool_name}” {status}.",
                agent_id=actor_agent_id,
                metadata={"tool": tool_name, "status": status, "error": error},
                workspace_id=workspace_id,
            )
            if status == "completed":
                result = {
                    "id": execution_id,
                    "tool_name": tool_name,
                    "status": status,
                    "output": output,
                    "started_at": started_at,
                    "completed_at": completed_at,
                }
            else:
                failure_reason = error or "Tool execution failed."

    if denial_reason:
        raise ToolDenied(denial_reason)
    if failure_reason:
        raise ToolExecutionError(failure_reason)
    assert result is not None
    return result


def list_tool_executions(conn, workspace_id: str, limit: int = 100) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        "SELECT * FROM tool_executions WHERE workspace_id = ? ORDER BY started_at DESC LIMIT ?",
        (workspace_id, limit),
    )
    for row in rows:
        for key in ("input_json", "output_json"):
            try:
                row[key.replace("_json", "")] = json.loads(row.get(key) or "{}")
            except Exception:
                row[key.replace("_json", "")] = {}
    return rows
