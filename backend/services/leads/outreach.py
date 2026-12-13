"""Outreach draft generation and human approval.

There is deliberately no send function and no send endpoint. A draft can be
edited, submitted for approval, approved, or rejected. Approval changes the
lead to ``contact_ready`` only; a human must mark it ``contacted`` after they
send a message through their own email or contact form.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from ...database import Database, fetch_all, fetch_one, utc_now
from ...tenancy import DEFAULT_WORKSPACE_ID
from ..activity import log_activity
from ..llm import LLMError, LLMProvider

DRAFT_TYPES = ("email", "contact_form", "introduction", "follow_up")
DRAFT_STATUSES = ("draft", "pending_approval", "approved", "rejected", "archived")

DRAFT_SELECT = """
    SELECT d.*, l.company_name AS lead_company_name, l.pipeline_stage AS lead_pipeline_stage,
           c.name AS campaign_name
    FROM outreach_drafts d
    JOIN leads l ON l.id = d.lead_id AND l.workspace_id = d.workspace_id
    LEFT JOIN campaigns c ON c.id = d.campaign_id AND c.workspace_id = d.workspace_id
"""


def _present_fields(lead: dict[str, Any]) -> list[str]:
    fields = ("company_name", "website", "country", "city", "industry", "description", "email", "phone", "contact_page")
    return [field for field in fields if lead.get(field)]


def verified_fields_for(lead: dict[str, Any]) -> list[str]:
    if lead.get("is_simulated"):
        return []
    status = lead.get("verification_status")
    if status == "verified_public_source":
        return _present_fields(lead)
    if status == "partially_verified":
        # Only fields explicitly backed by public source URLs are treated as verified.
        if lead.get("source_urls"):
            return [field for field in ("company_name", "website", "contact_page") if lead.get(field)]
        return []
    return []


def _template_body(
    lead: dict[str, Any],
    *,
    sender: str,
    services: str,
    draft_type: str,
) -> tuple[str | None, str]:
    company = lead["company_name"]
    greeting = "Hello,"
    context = ""
    if lead.get("industry"):
        context = f"I'm reaching out from {sender} about businesses working in {lead['industry']}."
    elif lead.get("country"):
        context = f"I'm reaching out from {sender} about businesses based in {lead['country']}."
    else:
        context = f"I'm reaching out from {sender}."
    if services:
        service_line = f"We offer {services.strip().rstrip('.')}."
    else:
        service_line = "We provide practical support for growing businesses."
    close = (
        "If this is relevant, would a short conversation be useful? "
        "If not, a brief reply is enough and I will not follow up."
    )
    signature = f"\n\nBest regards,\n{sender}"

    if draft_type == "contact_form":
        subject = None
        body = (
            f"{greeting}\n\n{context} {service_line}\n\n"
            "I am using your public contact form to ask whether a short conversation would be useful. "
            "There is no obligation to reply.\n\nThank you for your time."
        )
    elif draft_type == "introduction":
        subject = f"Introduction from {sender}"
        body = (
            f"{greeting}\n\n{context} {service_line}\n\n"
            "This is a short introduction rather than a sales claim. "
            f"If it is useful, I can share more detail about how {sender} works. {close}"
        )
    elif draft_type == "follow_up":
        subject = f"A brief follow-up note for {company}"
        body = (
            f"{greeting}\n\nA brief additional note from {sender}.\n\n"
            f"{service_line}\n\n{close}"
        )
    else:
        subject = f"A note for {company} from {sender}"
        body = f"{greeting}\n\n{context} {service_line}\n\n{close}"
    return subject, body + signature


def _ai_prompt(lead: dict[str, Any], *, sender: str, services: str, draft_type: str, tone: str) -> list[dict[str, str]]:
    public = {
        key: lead.get(key)
        for key in ("company_name", "website", "country", "city", "industry", "description")
        if lead.get(key)
    }
    user = f"""Write a {draft_type.replace('_', ' ')} outreach draft for human review.

PUBLIC BUSINESS FIELDS:
{json.dumps(public, ensure_ascii=False, indent=2)}

SENDER:
{sender}

SERVICES OFFERED:
{services or '(not supplied)'}

TONE:
{tone}

RULES:
- Use only the public fields above. Do not invent a contact name, a prior conversation, a customer relationship, metrics, or a need.
- Do not claim the business has a problem or intends to buy.
- Do not say a message has already been sent.
- Keep it concise and make a low-pressure request for a possible conversation.
- If services are not supplied, keep the offer generic and honest.
- Return JSON only: {{"subject": "subject line or null", "body": "plain-text draft"}}
"""
    return [
        {
            "role": "system",
            "content": (
                "You write honest, concise B2B outreach drafts. You never fabricate research, "
                "relationships, or purchase intent. Return JSON only."
            ),
        },
        {"role": "user", "content": user},
    ]


def _parse_ai_draft(raw: str) -> tuple[str | None, str] | None:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    body = str(data.get("body") or "").strip()
    if not body:
        return None
    subject = data.get("subject")
    subject = str(subject).strip() if subject else None
    return subject, body


async def create_draft(
    db: Database,
    lead_id: str,
    *,
    draft_type: str = "email",
    tone: str = "professional",
    services_offered: str | None = None,
    use_ai: bool = True,
    provider: LLMProvider | None,
    settings: dict[str, Any],
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> dict[str, Any]:
    if draft_type not in DRAFT_TYPES:
        raise ValueError(f"Unknown draft type '{draft_type}'.")
    with db.session() as conn:
        lead = fetch_one(
            conn, "SELECT * FROM leads WHERE id = ? AND workspace_id = ?", (lead_id, workspace_id)
        )
        if not lead:
            raise LookupError("Lead not found.")
        campaign = None
        if lead.get("campaign_id"):
            campaign = fetch_one(
                conn,
                "SELECT * FROM campaigns WHERE id = ? AND workspace_id = ?",
                (lead["campaign_id"], workspace_id),
            )
    services = (services_offered or (campaign or {}).get("services_offered") or "").strip()
    sender = str(settings.get("company_name") or "our team")
    warnings: list[str] = []
    mode = "template"
    subject, body = _template_body(lead, sender=sender, services=services, draft_type=draft_type)
    if use_ai and provider is not None:
        try:
            raw = await provider.chat(
                _ai_prompt(
                    lead,
                    sender=sender,
                    services=services,
                    draft_type=draft_type,
                    tone=tone,
                ),
                json_mode=True,
            )
            parsed = _parse_ai_draft(raw)
            if parsed:
                subject, body = parsed
                mode = "ai"
            else:
                warnings.append("The model's outreach JSON was invalid, so a template draft was used.")
        except LLMError as exc:
            warnings.append(f"AI drafting was unavailable ({exc}); a template draft was used.")
        except Exception as exc:  # defensive
            warnings.append(f"AI drafting failed ({type(exc).__name__}); a template draft was used.")
    elif use_ai and provider is None:
        warnings.append("The model provider is disabled, so a template draft was used.")
    else:
        warnings.append("AI drafting was skipped by request; a template draft was used.")

    if lead.get("is_simulated"):
        warnings.append("SIMULATED lead: this draft references no real business and must not be sent.")
    if lead.get("verification_status") == "unverified":
        warnings.append("This lead is unverified. Confirm the company and contact details before any use.")
    if draft_type == "email" and not lead.get("email"):
        warnings.append("No public email address is on file. Do not send until one is verified.")
    if draft_type == "contact_form" and not lead.get("contact_page"):
        warnings.append("No public contact page is on file. Verify a form URL before submitting anything.")
    if not lead.get("source_urls"):
        warnings.append("No source URL is stored for this lead's public fields.")
    if not services:
        warnings.append("No services offered were supplied, so the draft keeps its claims generic.")
    warnings.append("Drafts are never sent automatically. A human must review, approve, and send outside this app.")

    now = utc_now()
    draft_id = uuid.uuid4().hex
    is_simulated = bool(lead.get("is_simulated")) or str(settings.get("llm_provider")) == "mock" or "SIMULATED" in body.upper()
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO outreach_drafts
                (id, workspace_id, lead_id, campaign_id, draft_type, subject, body, tone, mode,
                 status, warnings, verified_fields, is_simulated, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                workspace_id,
                lead_id,
                lead.get("campaign_id"),
                draft_type,
                subject,
                body,
                tone,
                mode,
                json.dumps(warnings),
                json.dumps(verified_fields_for(lead)),
                1 if is_simulated else 0,
                now,
                now,
            ),
        )
        if lead.get("pipeline_stage") in (
            "discovered",
            "researching",
            "qualified",
            "unqualified",
            "contact_ready",
        ):
            conn.execute(
                "UPDATE leads SET pipeline_stage = 'outreach_drafted', updated_at = ? WHERE id = ? AND workspace_id = ?",
                (now, lead_id, workspace_id),
            )
        conn.execute(
            """
            INSERT INTO lead_events (workspace_id, lead_id, campaign_id, type, message, metadata, created_at)
            VALUES (?, ?, ?, 'outreach.drafted', ?, ?, ?)
            """,
            (
                workspace_id,
                lead_id,
                lead.get("campaign_id"),
                f"{draft_type.replace('_', ' ').title()} draft created in {mode} mode. Nothing was sent.",
                json.dumps({"draft_id": draft_id, "mode": mode, "simulated": is_simulated}),
                now,
            ),
        )
        log_activity(
            conn,
            "outreach.drafted",
            f"Outreach draft created for “{lead['company_name']}” in {mode} mode. No message was sent.",
            metadata={"lead_id": lead_id, "draft_id": draft_id, "mode": mode},
            workspace_id=workspace_id,
        )
        row = fetch_one(
            conn, DRAFT_SELECT + " WHERE d.id = ? AND d.workspace_id = ?", (draft_id, workspace_id)
        )
    return row  # type: ignore[return-value]


def list_drafts(
    db: Database,
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
    status: str | None = None,
    lead_id: str | None = None,
    campaign_id: str | None = None,
    q: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    where = ["d.workspace_id = ?"]
    params: list[Any] = [workspace_id]
    if status:
        where.append("d.status = ?")
        params.append(status)
    if lead_id:
        where.append("d.lead_id = ?")
        params.append(lead_id)
    if campaign_id:
        where.append("d.campaign_id = ?")
        params.append(campaign_id)
    if q:
        needle = f"%{q.strip().lower()}%"
        where.append(
            "(LOWER(l.company_name) LIKE ? OR LOWER(COALESCE(d.subject,'')) LIKE ? OR LOWER(d.body) LIKE ?)"
        )
        params.extend([needle, needle, needle])
    where_sql = " WHERE " + " AND ".join(where)
    with db.session() as conn:
        total = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM outreach_drafts d JOIN leads l ON l.id = d.lead_id" + where_sql,
            tuple(params),
        )
        rows = fetch_all(
            conn,
            DRAFT_SELECT + where_sql + " ORDER BY d.created_at DESC LIMIT ? OFFSET ?",
            tuple(params + [limit, offset]),
        )
    return rows, int(total["c"] if total else 0)


def get_draft(db: Database, draft_id: str, *, workspace_id: str = DEFAULT_WORKSPACE_ID) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn, DRAFT_SELECT + " WHERE d.id = ? AND d.workspace_id = ?", (draft_id, workspace_id)
        )
    if not row:
        raise LookupError("Outreach draft not found.")
    return row


def update_draft(
    db: Database,
    draft_id: str,
    updates: dict[str, Any],
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> dict[str, Any]:
    with db.session() as conn:
        current = fetch_one(
            conn, "SELECT * FROM outreach_drafts WHERE id = ? AND workspace_id = ?", (draft_id, workspace_id)
        )
        if not current:
            raise LookupError("Outreach draft not found.")
        if current["status"] not in ("draft", "rejected"):
            raise ValueError("Only draft or rejected outreach can be edited.")
        values: dict[str, Any] = {}
        for key in ("subject", "body", "tone"):
            if key in updates:
                values[key] = updates[key]
        if "body" in values and not str(values["body"]).strip():
            raise ValueError("body cannot be empty.")
        if not values:
            raise ValueError("No editable outreach fields were supplied.")
        values["status"] = "draft"
        values["approval_note"] = None
        values["approved_at"] = None
        values["updated_at"] = utc_now()
        assignments = ", ".join(f"{key} = ?" for key in values)
        conn.execute(
            f"UPDATE outreach_drafts SET {assignments} WHERE id = ? AND workspace_id = ?",
            (*values.values(), draft_id, workspace_id),
        )
        conn.execute(
            """
            INSERT INTO lead_events (workspace_id, lead_id, campaign_id, type, message, metadata, created_at)
            VALUES (?, ?, ?, 'outreach.edited', 'Outreach draft edited by a human. Nothing was sent.', ?, ?)
            """,
            (
                workspace_id,
                current["lead_id"],
                current.get("campaign_id"),
                json.dumps({"draft_id": draft_id}),
                utc_now(),
            ),
        )
        row = fetch_one(
            conn, DRAFT_SELECT + " WHERE d.id = ? AND d.workspace_id = ?", (draft_id, workspace_id)
        )
    return row  # type: ignore[return-value]


def submit_for_approval(
    db: Database, draft_id: str, *, workspace_id: str = DEFAULT_WORKSPACE_ID
) -> dict[str, Any]:
    now = utc_now()
    with db.session() as conn:
        current = fetch_one(
            conn, "SELECT * FROM outreach_drafts WHERE id = ? AND workspace_id = ?", (draft_id, workspace_id)
        )
        if not current:
            raise LookupError("Outreach draft not found.")
        if current["status"] != "draft":
            raise ValueError("Only a draft can be submitted for approval.")
        conn.execute(
            "UPDATE outreach_drafts SET status = 'pending_approval', updated_at = ? WHERE id = ? AND workspace_id = ?",
            (now, draft_id, workspace_id),
        )
        lead = fetch_one(
            conn, "SELECT * FROM leads WHERE id = ? AND workspace_id = ?", (current["lead_id"], workspace_id)
        )
        if lead and lead.get("pipeline_stage") in (
            "discovered",
            "researching",
            "qualified",
            "unqualified",
            "contact_ready",
            "outreach_drafted",
        ):
            conn.execute(
                "UPDATE leads SET pipeline_stage = 'awaiting_approval', updated_at = ? WHERE id = ? AND workspace_id = ?",
                (now, current["lead_id"], workspace_id),
            )
        conn.execute(
            """
            INSERT INTO lead_events (workspace_id, lead_id, campaign_id, type, message, metadata, created_at)
            VALUES (?, ?, ?, 'outreach.submitted', 'Outreach submitted for human approval. Nothing was sent.', ?, ?)
            """,
            (
                workspace_id,
                current["lead_id"],
                current.get("campaign_id"),
                json.dumps({"draft_id": draft_id}),
                now,
            ),
        )
        log_activity(
            conn,
            "outreach.submitted",
            "Outreach draft submitted for human approval. No message was sent.",
            metadata={"draft_id": draft_id, "lead_id": current["lead_id"]},
            workspace_id=workspace_id,
        )
        row = fetch_one(
            conn, DRAFT_SELECT + " WHERE d.id = ? AND d.workspace_id = ?", (draft_id, workspace_id)
        )
    return row  # type: ignore[return-value]


def decide(
    db: Database,
    draft_id: str,
    decision: str,
    note: str = "",
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> dict[str, Any]:
    if decision not in ("approved", "rejected"):
        raise ValueError("decision must be approved or rejected.")
    now = utc_now()
    with db.session() as conn:
        current = fetch_one(
            conn, "SELECT * FROM outreach_drafts WHERE id = ? AND workspace_id = ?", (draft_id, workspace_id)
        )
        if not current:
            raise LookupError("Outreach draft not found.")
        if current["status"] != "pending_approval":
            raise ValueError("Only a draft awaiting approval can be decided.")
        approved = decision == "approved"
        conn.execute(
            """
            UPDATE outreach_drafts
            SET status = ?, approval_note = ?, approved_at = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (
                "approved" if approved else "rejected",
                note or None,
                now if approved else None,
                now,
                draft_id,
                workspace_id,
            ),
        )
        lead = fetch_one(
            conn, "SELECT * FROM leads WHERE id = ? AND workspace_id = ?", (current["lead_id"], workspace_id)
        )
        if lead:
            target = "contact_ready" if approved else "qualified"
            if approved and lead.get("pipeline_stage") in (
                "awaiting_approval",
                "outreach_drafted",
                "qualified",
                "contact_ready",
            ):
                conn.execute(
                    "UPDATE leads SET pipeline_stage = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
                    (target, now, current["lead_id"], workspace_id),
                )
            elif not approved and lead.get("pipeline_stage") == "awaiting_approval":
                conn.execute(
                    "UPDATE leads SET pipeline_stage = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
                    (target, now, current["lead_id"], workspace_id),
                )
        message = (
            "Outreach draft approved for manual sending. No message was sent by this app."
            if approved
            else "Outreach draft rejected by a human. Nothing was sent."
        )
        conn.execute(
            """
            INSERT INTO lead_events (workspace_id, lead_id, campaign_id, type, message, metadata, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                workspace_id,
                current["lead_id"],
                current.get("campaign_id"),
                "outreach.approved" if approved else "outreach.rejected",
                message,
                json.dumps({"draft_id": draft_id, "note": note or None}),
                now,
            ),
        )
        log_activity(
            conn,
            "outreach.approved" if approved else "outreach.rejected",
            message,
            metadata={"draft_id": draft_id, "lead_id": current["lead_id"]},
            workspace_id=workspace_id,
        )
        row = fetch_one(
            conn, DRAFT_SELECT + " WHERE d.id = ? AND d.workspace_id = ?", (draft_id, workspace_id)
        )
    return row  # type: ignore[return-value]


def delete_draft(db: Database, draft_id: str, *, workspace_id: str = DEFAULT_WORKSPACE_ID) -> None:
    with db.session() as conn:
        current = fetch_one(
            conn, "SELECT * FROM outreach_drafts WHERE id = ? AND workspace_id = ?", (draft_id, workspace_id)
        )
        if not current:
            raise LookupError("Outreach draft not found.")
        if current["status"] == "approved":
            raise ValueError("Approved outreach is kept as an audit record and cannot be deleted.")
        conn.execute(
            "DELETE FROM outreach_drafts WHERE id = ? AND workspace_id = ?", (draft_id, workspace_id)
        )
