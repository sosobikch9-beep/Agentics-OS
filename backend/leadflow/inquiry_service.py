"""Workspace-scoped AI customer inquiry handling.

Phase 6 builds on existing LeadFlow knowledge, lead/CRM records, LLM provider
selection, autonomy settings, activity logs, and alerts. It never sends external
messages. Drafts are local artifacts only.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..database import Database, fetch_all, fetch_one, utc_now
from ..services.activity import log_activity
from ..services.execution_engine import create_alert
from ..services.llm import LLMError, MockLLMProvider, build_provider, config_from_settings
from ..tenancy import new_id
from .service import (
    DEFAULT_AUTONOMY,
    list_knowledge,
    profile_public,
)

class InquiryNotFound(LookupError):
    pass

class DraftNotFound(LookupError):
    pass

CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("complaint", ("complaint", "angry", "upset", "bad experience", "refund", "not happy", "terrible", "disappointed")),
    ("pricing", ("price", "pricing", "cost", "quote", "how much", "fee", "rates")),
    ("booking", ("book", "booking", "appointment", "schedule", "availability", "available", "slot")),
    ("policy", ("policy", "cancel", "cancellation", "reschedule", "warranty", "guarantee", "terms")),
    ("support", ("issue", "problem", "help", "support", "broken", "not working", "error")),
    ("service", ("service", "offer", "provide", "do you", "can you", "emergency")),
]

INTENT_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("request_human", ("human", "real person", "call me", "talk to someone", "agent")),
    ("complaint", ("complaint", "refund", "angry", "upset", "disappointed")),
    ("pricing_inquiry", ("price", "pricing", "cost", "quote", "how much", "fee")),
    ("booking_request", ("book", "appointment", "schedule", "availability", "slot")),
    ("policy_question", ("policy", "cancel", "cancellation", "reschedule", "warranty", "terms")),
    ("service_question", ("service", "offer", "provide", "emergency", "hours", "open")),
]

URGENCY_HIGH = ("urgent", "asap", "immediately", "today", "emergency", "right now", "soon as possible")
SENSITIVE_TERMS = ("lawsuit", "legal", "lawyer", "chargeback", "medical", "injury", "harassment", "breach", "contract")

def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())

def _json(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return fallback

def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)

def _classify(message: str, subject: str = "") -> dict[str, str]:
    text = _norm(f"{subject} {message}")
    category = "general"
    for name, terms in CATEGORY_RULES:
        if any(term in text for term in terms):
            category = name
            break
    intent = "general_question"
    for name, terms in INTENT_RULES:
        if any(term in text for term in terms):
            intent = name
            break
    urgency = "normal"
    if any(term in text for term in URGENCY_HIGH):
        urgency = "high"
    elif category == "complaint" or intent == "complaint":
        urgency = "high"
    return {"category": category, "intent": intent, "urgency": urgency}

def _is_sensitive(text: str) -> bool:
    lowered = _norm(text)
    return any(term in lowered for term in SENSITIVE_TERMS)

def _inquiry_public(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["metadata"] = _json(row.pop("metadata_json", "{}"), {})
    return row

def _draft_public(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["supporting_knowledge"] = _json(row.pop("supporting_knowledge_json", "[]"), [])
    row["missing_information"] = _json(row.pop("missing_information_json", "[]"), [])
    row["metadata"] = _json(row.pop("metadata_json", "{}"), {})
    row["simulated"] = bool(row.get("simulated"))
    row["auto_reply_enabled"] = bool(row.get("auto_reply_enabled"))
    row["external_send_allowed"] = bool(row.get("external_send_allowed"))
    row["sent"] = bool(row.get("sent"))
    row["confidence"] = float(row.get("confidence") or 0)
    return row

def _find_duplicate(conn, workspace_id: str, *, customer_email: str, normalized_message: str) -> dict[str, Any] | None:
    # Duplicate only when we have a meaningful message and at least one stable identity signal.
    if not normalized_message or len(normalized_message) < 12:
        return None
    params: list[Any] = [workspace_id, normalized_message]
    where = "workspace_id = ? AND normalized_message = ?"
    if customer_email:
        where += " AND lower(customer_email) = ?"
        params.append(customer_email.lower())
    else:
        # without email identity, avoid false-positive cross-customer duplicates
        return None
    row = fetch_one(conn, f"SELECT id, created_at FROM customer_inquiries WHERE {where} ORDER BY created_at DESC LIMIT 1", tuple(params))
    return dict(row) if row else None

def create_inquiry(db: Database, workspace_id: str, payload: dict[str, Any], *, created_by: str = "owner") -> dict[str, Any]:
    message = str(payload.get("message") or "").strip()
    if not message:
        raise ValueError("message is required")
    subject = str(payload.get("subject") or "").strip()
    customer_email = str(payload.get("customer_email") or "").strip()
    customer_name = str(payload.get("customer_name") or "").strip()
    customer_phone = str(payload.get("customer_phone") or "").strip()
    channel = str(payload.get("channel") or "email").strip() or "email"
    lead_id = str(payload.get("lead_id") or "").strip() or None
    meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    normalized = _norm(message)
    cls = _classify(message, subject)
    now = utc_now()
    inquiry_id = new_id()
    with db.session() as conn:
        if lead_id:
            lead = fetch_one(conn, "SELECT id FROM leads WHERE id = ? AND workspace_id = ?", (lead_id, workspace_id))
            if not lead:
                raise ValueError("lead_id does not belong to this workspace")
        dup = _find_duplicate(conn, workspace_id, customer_email=customer_email, normalized_message=normalized)
        dup_id = dup["id"] if dup else None
        conn.execute(
            """
            INSERT INTO customer_inquiries
                (id, workspace_id, lead_id, customer_name, customer_email, customer_phone,
                 channel, subject, message, normalized_message, category, intent, urgency,
                 status, duplicate_of_id, metadata_json, created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?, ?, ?, ?)
            """,
            (inquiry_id, workspace_id, lead_id, customer_name, customer_email, customer_phone,
             channel, subject, message, normalized, cls["category"], cls["intent"], cls["urgency"],
             dup_id, _dump(meta), created_by, now, now),
        )
        log_activity(conn, "inquiry.received", f"Customer inquiry received ({cls['category']}/{cls['intent']}).",
                     metadata={"inquiry_id": inquiry_id, "duplicate_of_id": dup_id, "urgency": cls["urgency"]},
                     workspace_id=workspace_id)
        row = fetch_one(conn, "SELECT * FROM customer_inquiries WHERE id = ? AND workspace_id = ?", (inquiry_id, workspace_id))
    result = _inquiry_public(row)
    result["duplicate_detected"] = bool(dup_id)
    return result

def list_inquiries(db: Database, workspace_id: str, *, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    where = ["workspace_id = ?"]
    params: list[Any] = [workspace_id]
    if status:
        where.append("status = ?")
        params.append(status)
    params.append(max(1, min(int(limit), 300)))
    with db.session() as conn:
        rows = fetch_all(conn, f"SELECT * FROM customer_inquiries WHERE {' AND '.join(where)} ORDER BY created_at DESC LIMIT ?", tuple(params))
    return [_inquiry_public(r) for r in rows]

def get_inquiry(db: Database, workspace_id: str, inquiry_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM customer_inquiries WHERE id = ? AND workspace_id = ?", (inquiry_id, workspace_id))
        if not row:
            raise InquiryNotFound("Inquiry not found.")
        drafts = fetch_all(conn, "SELECT * FROM inquiry_drafts WHERE workspace_id = ? AND inquiry_id = ? ORDER BY created_at DESC", (workspace_id, inquiry_id))
    result = _inquiry_public(row)
    result["drafts"] = [_draft_public(d) for d in drafts]
    return result

def _load_inquiry(conn, workspace_id: str, inquiry_id: str) -> dict[str, Any]:
    row = fetch_one(conn, "SELECT * FROM customer_inquiries WHERE id = ? AND workspace_id = ?", (inquiry_id, workspace_id))
    if not row:
        raise InquiryNotFound("Inquiry not found.")
    return dict(row)

def _collect_knowledge(db: Database, workspace_id: str, inquiry: dict[str, Any], *, max_items: int = 5) -> list[dict[str, Any]]:
    items = list_knowledge(db, workspace_id, approved_only=True)
    text = _norm(f"{inquiry.get('subject','')} {inquiry.get('message','')} {inquiry.get('intent','')} {inquiry.get('category','')}")
    words = {w for w in re.split(r"[^a-z0-9]+", text) if len(w) >= 4}
    scored: list[tuple[int, dict[str, Any]]] = []
    for item in items:
        hay = _norm(f"{item.get('title','')} {item.get('content','')} {item.get('kind','')}")
        score = sum(1 for w in words if w in hay)
        # boost exact kind relevance
        kind = str(item.get("kind") or "")
        if inquiry.get("category") == "pricing" and kind == "approved_price":
            score += 3
        if inquiry.get("category") == "policy" and kind == "business_policy":
            score += 3
        if inquiry.get("category") in ("booking", "service") and kind in ("availability", "service_description", "faq"):
            score += 2
        if score > 0:
            scored.append((score, item))
    scored.sort(key=lambda t: (-t[0], str(t[1].get("created_at") or "")))
    selected = [item for _, item in scored[:max_items]]
    refs = []
    for item in selected:
        refs.append({
            "id": item.get("id"),
            "kind": item.get("kind"),
            "title": item.get("title"),
            "content": item.get("content"),
            "approved": True,
        })
    return refs

def _missing_info(inquiry: dict[str, Any], knowledge_refs: list[dict[str, Any]], facts: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    category = inquiry.get("category")
    intent = inquiry.get("intent")
    kinds = {k.get("kind") for k in knowledge_refs}
    if category == "pricing" and "approved_price" not in kinds:
        missing.append("Approved pricing information for the requested service")
    if category == "policy" and "business_policy" not in kinds:
        missing.append("Approved policy information relevant to the question")
    if category in ("booking", "service") and not (kinds & {"availability", "service_description", "faq"}):
        missing.append("Approved service/availability information relevant to the question")
    if intent == "request_human":
        missing.append("Human follow-up requested by customer")
    if not knowledge_refs:
        missing.append("No approved knowledge matched this inquiry")
    if _is_sensitive(f"{inquiry.get('subject','')} {inquiry.get('message','')}"):
        missing.append("Sensitive or complaint-related issue requires human review")
    return list(dict.fromkeys(missing))

def _build_prompt(inquiry: dict[str, Any], refs: list[dict[str, Any]], facts: dict[str, Any], *, tone: str) -> list[dict[str, str]]:
    knowledge_block = "\n".join(
        [f"- [{r['kind']}] {r['title']}: {r['content']}" for r in refs]
    ) or "- (none)"
    system = (
        "You are a customer support drafting assistant for a small business. "
        "Use ONLY the approved knowledge and business facts provided. "
        "Never invent prices, policies, guarantees, availability, or commitments. "
        "If information is missing or uncertain, say so clearly and escalate to a human. "
        "Do not claim any message was sent. Return JSON only."
    )
    user = f"""Business facts (approved):
- business_name: {facts.get('business_name') or ''}
- services_offered: {facts.get('services_offered') or []}
- operating_hours: {facts.get('operating_hours') or {}}
- service_regions: {facts.get('service_regions') or []}

Approved knowledge:
{knowledge_block}

Customer inquiry:
- channel: {inquiry.get('channel')}
- subject: {inquiry.get('subject') or ''}
- message: {inquiry.get('message')}
- detected_category: {inquiry.get('category')}
- detected_intent: {inquiry.get('intent')}
- urgency: {inquiry.get('urgency')}

Write in a {tone} tone. Return exactly this JSON shape:
{{
  "suggested_response": "string",
  "detected_intent": "string",
  "confidence": 0.0,
  "missing_information": ["string"],
  "escalation_reason": "string or null",
  "knowledge_ids_used": ["id"]
}}"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]

def _parse_model_json(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.DOTALL).strip()
    return json.loads(text)

def _fallback_draft(inquiry: dict[str, Any], refs: list[dict[str, Any]], facts: dict[str, Any], missing: list[str], *, reason: str, simulated: bool) -> dict[str, Any]:
    name = inquiry.get("customer_name") or "there"
    biz = facts.get("business_name") or "our team"
    lines = [f"Hello {name},", "", f"Thank you for contacting {biz}.", ""]
    if refs:
        lines.append("Based on the approved information we have on file:")
        for r in refs[:3]:
            lines.append(f"- {r['title']}: {r['content']}")
        lines.append("")
    if missing:
        lines.append("I can't confirm everything from approved information yet. A team member should review this for: " + "; ".join(missing) + ".")
    else:
        lines.append("If you need more detail, a team member can follow up with you.")
    lines.append("")
    lines.append("Best regards,")
    lines.append(biz)
    body = "\n".join(lines)
    if simulated:
        body = "[SIMULATED DRAFT - NO MODEL USED]\n\n" + body
    confidence = 0.35 if missing else 0.72
    return {
        "suggested_response": body,
        "detected_intent": inquiry.get("intent") or "general_question",
        "confidence": confidence,
        "missing_information": missing,
        "escalation_reason": reason or (", ".join(missing) if missing else None),
        "knowledge_ids_used": [r["id"] for r in refs if r.get("id")],
        "simulated": simulated,
    }

def _normalize_result(raw: dict[str, Any], inquiry: dict[str, Any], refs: list[dict[str, Any]], missing: list[str], *, simulated: bool) -> dict[str, Any]:
    allowed_ids = {r["id"] for r in refs}
    used = [kid for kid in (raw.get("knowledge_ids_used") or []) if kid in allowed_ids]
    if not used and refs:
        # if model didn't report but we grounded prompt with refs, keep refs only when answer used them? be conservative: keep none.
        used = []
    confidence = raw.get("confidence")
    try:
        confidence = float(confidence)
    except Exception:
        confidence = 0.45 if not simulated else 0.35
    confidence = max(0.0, min(1.0, confidence))
    suggested = str(raw.get("suggested_response") or "").strip()
    if not suggested:
        raise ValueError("missing suggested_response")
    mi = raw.get("missing_information")
    if not isinstance(mi, list):
        mi = missing
    mi = [str(x).strip() for x in mi if str(x).strip()]
    for m in missing:
        if m not in mi:
            mi.append(m)
    escalation = raw.get("escalation_reason")
    escalation = str(escalation).strip() if escalation else None
    if missing and not escalation:
        escalation = "; ".join(missing)
    intent = str(raw.get("detected_intent") or inquiry.get("intent") or "general_question").strip()
    # Never allow fabricated certainty when no refs support it
    if not used and refs:
        confidence = min(confidence, 0.5)
    if not refs:
        confidence = min(confidence, 0.4)
    return {
        "suggested_response": suggested,
        "detected_intent": intent,
        "confidence": confidence,
        "missing_information": mi,
        "escalation_reason": escalation,
        "knowledge_ids_used": used,
        "simulated": simulated,
    }

async def generate_inquiry_draft(
    db: Database,
    workspace_id: str,
    inquiry_id: str,
    *,
    use_ai: bool = True,
    tone: str = "professional",
    max_knowledge_items: int = 5,
    provider=None,
    settings: dict[str, Any] | None = None,
    actor: str = "owner",
) -> dict[str, Any]:
    settings = settings or {}
    with db.session() as conn:
        inquiry = _load_inquiry(conn, workspace_id, inquiry_id)
        profile = profile_public(conn, workspace_id)
    facts = {
        "business_name": profile.get("business_name"),
        "services_offered": profile.get("services_offered") or [],
        "operating_hours": profile.get("operating_hours") or {},
        "service_regions": profile.get("service_regions") or [],
        "public_contact_channels": profile.get("public_contact_channels") or [],
    }
    refs = _collect_knowledge(db, workspace_id, inquiry, max_items=max_knowledge_items)
    missing = _missing_info(inquiry, refs, facts)

    autonomy = (profile.get("autonomy") or DEFAULT_AUTONOMY)
    follow_up = (profile.get("follow_up") or {})
    auto_reply_enabled = bool(autonomy.get("auto_replies_enabled")) and bool(autonomy.get("explicit_authorization"))
    external_send_allowed = bool(follow_up.get("external_sending_enabled"))

    simulated = False
    provider_name = "none"
    model_name = ""
    result: dict[str, Any]
    used_fallback_reason = None

    active_provider = provider if (use_ai and provider is not None) else None
    if use_ai and active_provider is None:
        # no real provider available/configured -> deterministic mock provider
        mock = MockLLMProvider(config_from_settings(settings))
        active_provider = mock
        simulated = True
        provider_name = "mock"
        model_name = "mock-development"
    else:
        # identify provider
        if active_provider is None:
            provider_name = "disabled"
            simulated = True
        else:
            provider_name = getattr(getattr(active_provider, "config", None), "provider", active_provider.__class__.__name__)
            model_name = getattr(getattr(active_provider, "config", None), "model", "") or getattr(getattr(active_provider, "config", None), "cloud_model", "")
            simulated = provider_name == "mock" or active_provider.__class__.__name__ == "FakeLLM"

    if active_provider is None:
        result = _fallback_draft(inquiry, refs, facts, missing, reason="AI provider unavailable.", simulated=True)
        provider_name = "fallback"
        model_name = ""
        simulated = True
    else:
        try:
            messages = _build_prompt(inquiry, refs, facts, tone=tone)
            raw = await active_provider.chat(messages, json_mode=True, max_tokens=900)
            parsed = _parse_model_json(raw)
            result = _normalize_result(parsed, inquiry, refs, missing, simulated=simulated)
        except Exception as exc:
            used_fallback_reason = f"Model unavailable or invalid response: {exc}"
            result = _fallback_draft(inquiry, refs, facts, missing, reason=used_fallback_reason, simulated=True)
            # keep provider identity but mark simulated fallback
            if provider_name not in ("mock", "FakeLLM"):
                provider_name = f"{provider_name}+fallback"
            simulated = True
            model_name = model_name or "fallback"

    # Escalation rules
    escalation_reason = result.get("escalation_reason")
    low_conf = float(result.get("confidence") or 0) < 0.55
    needs_human = inquiry.get("intent") == "request_human" or inquiry.get("category") == "complaint" or _is_sensitive(f"{inquiry.get('subject','')} {inquiry.get('message','')}")
    missing_info = result.get("missing_information") or []
    should_escalate = bool(escalation_reason or missing_info or low_conf or needs_human)
    if should_escalate:
        reasons: list[str] = []
        if escalation_reason:
            reasons.append(escalation_reason)
        if needs_human:
            reasons.append("Human review required for this inquiry.")
        if low_conf:
            reasons.append("Model confidence is insufficient for an approved response.")
        if missing_info:
            reasons.append("Missing approved information: " + "; ".join(missing_info[:3]))
        escalation_reason = "; ".join(dict.fromkeys(reasons))
        result["escalation_reason"] = escalation_reason

    status = "escalated" if should_escalate else "draft"
    # Auto-reply is disabled by default and never sent here.
    draft_id = new_id()
    now = utc_now()
    supporting = [r for r in refs if r.get("id") in set(result.get("knowledge_ids_used") or [])]
    # if model used none but we have refs and it's a grounded fallback, expose matched refs as supporting candidates? No, be honest.
    if not supporting and refs and result.get("simulated"):
        # fallback may be grounded in refs; include them as supporting references.
        supporting = refs
        result["knowledge_ids_used"] = [r["id"] for r in refs]

    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO inquiry_drafts
                (id, workspace_id, inquiry_id, lead_id, suggested_response, detected_intent,
                 confidence, confidence_label, supporting_knowledge_json, missing_information_json,
                 escalation_reason, status, provider, model, simulated, auto_reply_enabled,
                 external_send_allowed, sent, metadata_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (
                draft_id, workspace_id, inquiry_id, inquiry.get("lead_id"),
                result["suggested_response"], result["detected_intent"],
                float(result["confidence"]),
                "high" if result["confidence"] >= 0.75 else "medium" if result["confidence"] >= 0.55 else "low",
                _dump(supporting), _dump(result.get("missing_information") or []),
                escalation_reason, status, provider_name, model_name, 1 if simulated else 0,
                1 if auto_reply_enabled else 0, 1 if external_send_allowed else 0,
                _dump({"tone": tone, "use_ai": use_ai, "fallback_reason": used_fallback_reason}),
                now, now,
            ),
        )
        conn.execute(
            "UPDATE customer_inquiries SET status = ?, intent = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
            ("escalated" if should_escalate else "drafted", result["detected_intent"], now, inquiry_id, workspace_id),
        )
        log_activity(conn, "inquiry.draft_generated",
                     f"Response draft generated for inquiry ({status}, {'simulated' if simulated else 'model'}).",
                     metadata={"inquiry_id": inquiry_id, "draft_id": draft_id, "status": status, "simulated": simulated, "confidence": result["confidence"]},
                     workspace_id=workspace_id)
        if should_escalate:
            create_alert(conn, workspace_id, title="Customer inquiry needs review",
                         message=escalation_reason or "Inquiry draft requires human review.",
                         severity="warning", source_type="customer_inquiry", source_id=inquiry_id,
                         metadata={"draft_id": draft_id, "confidence": result["confidence"]})
        row = fetch_one(conn, "SELECT * FROM inquiry_drafts WHERE id = ? AND workspace_id = ?", (draft_id, workspace_id))
    return _draft_public(row)

def list_drafts(db: Database, workspace_id: str, *, inquiry_id: str | None = None, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    where = ["workspace_id = ?"]
    params: list[Any] = [workspace_id]
    if inquiry_id:
        where.append("inquiry_id = ?")
        params.append(inquiry_id)
    if status:
        where.append("status = ?")
        params.append(status)
    params.append(max(1, min(int(limit), 300)))
    with db.session() as conn:
        rows = fetch_all(conn, f"SELECT * FROM inquiry_drafts WHERE {' AND '.join(where)} ORDER BY created_at DESC LIMIT ?", tuple(params))
    return [_draft_public(r) for r in rows]

def get_draft(db: Database, workspace_id: str, draft_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM inquiry_drafts WHERE id = ? AND workspace_id = ?", (draft_id, workspace_id))
        if not row:
            raise DraftNotFound("Response draft not found.")
    return _draft_public(row)

def decide_draft(db: Database, workspace_id: str, draft_id: str, decision: str, note: str = "", decided_by: str = "owner") -> dict[str, Any]:
    if decision not in ("approved", "rejected"):
        raise ValueError("decision must be approved or rejected")
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM inquiry_drafts WHERE id = ? AND workspace_id = ?", (draft_id, workspace_id))
        if not row:
            raise DraftNotFound("Response draft not found.")
        if row["status"] not in ("draft", "escalated"):
            raise ValueError(f"Draft is already {row['status']}.")
        conn.execute(
            """
            UPDATE inquiry_drafts
            SET status = ?, approved_by = ?, approved_at = ?, rejected_reason = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (decision, decided_by if decision == "approved" else None, now if decision == "approved" else None,
             note or None, now, draft_id, workspace_id),
        )
        # Never send. Approval only records a local decision.
        log_activity(conn, f"inquiry.draft_{decision}",
                     f"Response draft {decision} by {decided_by}. No message was sent.",
                     metadata={"draft_id": draft_id, "inquiry_id": row["inquiry_id"], "sent": False},
                     workspace_id=workspace_id)
        updated = fetch_one(conn, "SELECT * FROM inquiry_drafts WHERE id = ? AND workspace_id = ?", (draft_id, workspace_id))
    result = _draft_public(updated)
    result["sent"] = False
    return result

def escalation_queue(db: Database, workspace_id: str, limit: int = 100) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(conn, """
            SELECT d.*, i.subject AS inquiry_subject, i.customer_name, i.customer_email, i.urgency, i.created_at AS inquiry_created_at
            FROM inquiry_drafts d
            JOIN customer_inquiries i ON i.id = d.inquiry_id AND i.workspace_id = d.workspace_id
            WHERE d.workspace_id = ? AND (d.status = 'escalated' OR i.status = 'escalated')
            ORDER BY d.created_at DESC LIMIT ?
        """, (workspace_id, max(1, min(int(limit), 200))))
    result = []
    for row in rows:
        item = _draft_public(row)
        item["inquiry_subject"] = row.get("inquiry_subject")
        item["customer_name"] = row.get("customer_name")
        item["customer_email"] = row.get("customer_email")
        item["urgency"] = row.get("urgency")
        item["inquiry_created_at"] = row.get("inquiry_created_at")
        result.append(item)
    return result
