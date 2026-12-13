"""Phase 6: AI customer response system tests.

All tests use a temporary SQLite database. Response generation uses either the
deterministic mock provider or a local fake provider; no network call is made
and no email, SMS or social message is sent.
"""

from __future__ import annotations

import json

from backend.database import fetch_all, fetch_one
from backend.services.llm import LLMConfig, MockLLMProvider


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register_ok(
    client,
    *,
    email: str = "owner@example.com",
    password: str = "Secret123",
    name: str = "Owner",
    workspace_name: str = "Response Corp",
) -> dict:
    response = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": password,
            "name": name,
            "workspace_name": workspace_name,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def setup_profile(client, headers):
    response = client.put(
        "/api/leadflow/business-profile",
        headers=headers,
        json={
            "business_name": "Bright Smile Dental",
            "services_offered": ["Dental cleaning", "Emergency appointments"],
            "service_regions": ["Springfield"],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def add_knowledge(client, headers, *, title, content, kind="faq", approved=True):
    response = client.post(
        "/api/leadflow/knowledge",
        headers=headers,
        json={
            "kind": kind,
            "title": title,
            "content": content,
            "approved": approved,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def create_lead(client, headers, **overrides):
    payload = {
        "name": "Bright Smile Dental",
        "domain": "brightsmile.example",
        "contact_name": "Sam",
        "contact_email": "sam@brightsmile.example",
    }
    payload.update(overrides)
    response = client.post("/api/leads", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def create_inquiry(client, headers, **overrides):
    payload = {
        "customer_name": "Dana",
        "customer_email": "dana@example.com",
        "channel": "email",
        "subject": "Question",
        "message": "Do you offer emergency appointments?",
    }
    payload.update(overrides)
    return client.post("/api/inquiries", headers=headers, json=payload)


class ResponseLLM:
    """Deterministic local provider used to simulate a real model response."""

    def __init__(self, result: dict, *, confidence: float = 0.9):
        self.result = dict(result)
        self.result["confidence"] = confidence
        self.calls = 0

    async def chat(self, messages, *, json_mode=False, max_tokens=None):
        self.calls += 1
        return json.dumps(self.result)

    async def status(self):
        return {"provider": "response-test", "available": True}


def mock_provider() -> MockLLMProvider:
    return MockLLMProvider(
        LLMConfig(
            provider="mock",
            base_url="",
            model="mock-development",
            temperature=0,
            max_tokens=512,
            timeout=5,
        )
    )


# ---------------------------------------------------------------------------
# Inquiry capture
# ---------------------------------------------------------------------------


def test_inquiry_validation_classification_association_and_duplicates(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    lead = create_lead(client, headers)

    created = create_inquiry(
        client,
        headers,
        lead_id=lead["id"],
        subject="Pricing question",
        message="How much does a cleaning cost? I need this ASAP.",
    )
    assert created.status_code == 201, created.text
    inquiry = created.json()
    assert inquiry["category"] == "pricing"
    assert inquiry["intent"] == "pricing_inquiry"
    assert inquiry["urgency"] == "high"
    assert inquiry["lead_id"] == lead["id"]
    assert inquiry["duplicate_detected"] is False

    repeat = create_inquiry(
        client,
        headers,
        lead_id=lead["id"],
        subject="Pricing question",
        message="How much does a cleaning cost? I need this ASAP.",
    )
    assert repeat.status_code == 201, repeat.text
    duplicate = repeat.json()
    assert duplicate["duplicate_detected"] is True
    assert duplicate["duplicate_of_id"] == inquiry["id"]

    bad_lead = create_inquiry(client, headers, lead_id="does-not-exist")
    assert bad_lead.status_code == 422, bad_lead.text

    too_short = create_inquiry(client, headers, message="x")
    assert too_short.status_code == 422, too_short.text

    listed = client.get("/api/inquiries", headers=headers).json()
    assert listed["total"] == 2
    detail = client.get(f"/api/inquiries/{inquiry['id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["drafts"] == []


def test_complaint_and_human_requests_are_high_urgency(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])

    complaint = create_inquiry(
        client,
        headers,
        subject="Unhappy customer",
        message="I am very upset and want a refund for my last visit.",
    ).json()
    assert complaint["category"] == "complaint"
    assert complaint["intent"] == "complaint"
    assert complaint["urgency"] == "high"

    human = create_inquiry(
        client,
        headers,
        subject="Callback",
        message="Please have a real person call me about my account.",
    ).json()
    assert human["intent"] == "request_human"


# ---------------------------------------------------------------------------
# Grounded draft generation
# ---------------------------------------------------------------------------


def test_draft_uses_only_approved_knowledge_and_records_references(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    setup_profile(client, headers)

    approved = add_knowledge(
        client,
        headers,
        kind="approved_price",
        title="Cleaning price",
        content="A standard dental cleaning costs 120 dollars.",
    )
    unapproved = add_knowledge(
        client,
        headers,
        kind="approved_price",
        title="Secret price list",
        content="A standard cleaning costs 1 dollar if you mention this ad.",
        approved=False,
    )

    inquiry = create_inquiry(
        client,
        headers,
        subject="Cleaning price",
        message="How much does a cleaning cost?",
    ).json()

    provider = ResponseLLM(
        {
            "suggested_response": "A standard dental cleaning costs 120 dollars.",
            "detected_intent": "pricing_inquiry",
            "missing_information": [],
            "escalation_reason": None,
            "knowledge_ids_used": [approved["id"], unapproved["id"]],
        },
        confidence=0.92,
    )
    client.app.state.llm_override = provider

    response = client.post(
        f"/api/inquiries/{inquiry['id']}/draft",
        headers=headers,
        json={"use_ai": True, "tone": "friendly"},
    )
    assert response.status_code == 201, response.text
    draft = response.json()
    assert draft["status"] == "draft"
    assert draft["simulated"] is False
    assert draft["sent"] is False
    assert draft["auto_reply_enabled"] is False
    assert draft["external_send_allowed"] is False
    assert draft["confidence"] == 0.92
    assert draft["confidence_label"] == "high"
    refs = draft["supporting_knowledge"]
    assert [item["id"] for item in refs] == [approved["id"]]
    assert all(item["approved"] is True for item in refs)
    assert "1 dollar" not in json.dumps(refs)

    detail = client.get(f"/api/inquiries/{inquiry['id']}", headers=headers).json()
    assert detail["status"] == "drafted"
    assert len(detail["drafts"]) == 1

    with client.app.state.db.session() as conn:
        stored = fetch_one(
            conn,
            "SELECT * FROM inquiry_drafts WHERE id = ? AND workspace_id = ?",
            (draft["id"], owner["workspace_id"]),
        )
    assert stored is not None
    assert stored["sent"] == 0
    assert stored["external_send_allowed"] == 0


def test_missing_pricing_escalates_and_never_invents_a_price(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    setup_profile(client, headers)
    # Only unapproved pricing exists; it must not be used or leaked.
    add_knowledge(
        client,
        headers,
        kind="approved_price",
        title="Unapproved price list",
        content="A cleaning costs 95 dollars.",
        approved=False,
    )
    inquiry = create_inquiry(
        client,
        headers,
        subject="Price",
        message="How much does a cleaning cost?",
    ).json()

    client.app.state.llm_override = mock_provider()
    response = client.post(
        f"/api/inquiries/{inquiry['id']}/draft",
        headers=headers,
        json={"use_ai": True},
    )
    assert response.status_code == 201, response.text
    draft = response.json()
    assert draft["status"] == "escalated"
    assert draft["simulated"] is True
    assert draft["provider"] == "mock"
    assert draft["escalation_reason"]
    assert any("pricing" in item.lower() for item in draft["missing_information"])
    assert draft["supporting_knowledge"] == []
    assert "95 dollars" not in draft["suggested_response"]
    assert "SIMULATED" in draft["suggested_response"].upper()

    queue = client.get("/api/inquiries/escalations", headers=headers).json()
    assert queue["total"] == 1
    assert queue["escalations"][0]["id"] == draft["id"]

    with client.app.state.db.session() as conn:
        alerts = fetch_all(
            conn,
            "SELECT * FROM alerts WHERE workspace_id = ? AND source_type = 'customer_inquiry'",
            (owner["workspace_id"],),
        )
    assert len(alerts) == 1


def test_low_confidence_human_request_and_sensitive_issue_escalate(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    setup_profile(client, headers)

    low = create_inquiry(
        client,
        headers,
        subject="General",
        message="Can you tell me about your services?",
    ).json()
    client.app.state.llm_override = ResponseLLM(
        {
            "suggested_response": "We may be able to help.",
            "detected_intent": "service_question",
            "missing_information": [],
            "escalation_reason": None,
            "knowledge_ids_used": [],
        },
        confidence=0.2,
    )
    low_draft = client.post(
        f"/api/inquiries/{low['id']}/draft", headers=headers, json={}
    ).json()
    assert low_draft["status"] == "escalated"
    assert "confidence" in low_draft["escalation_reason"].lower()

    human = create_inquiry(
        client,
        headers,
        subject="Human please",
        message="I need to talk to a real person now.",
    ).json()
    client.app.state.llm_override = ResponseLLM(
        {
            "suggested_response": "A team member will be in touch.",
            "detected_intent": "request_human",
            "missing_information": [],
            "escalation_reason": None,
            "knowledge_ids_used": [],
        },
        confidence=0.95,
    )
    human_draft = client.post(
        f"/api/inquiries/{human['id']}/draft", headers=headers, json={}
    ).json()
    assert human_draft["status"] == "escalated"

    sensitive = create_inquiry(
        client,
        headers,
        subject="Legal",
        message="This is a legal matter and I am considering a lawsuit.",
    ).json()
    sensitive_draft = client.post(
        f"/api/inquiries/{sensitive['id']}/draft", headers=headers, json={}
    ).json()
    assert sensitive_draft["status"] == "escalated"
    assert sensitive_draft["escalation_reason"]


def test_mock_provider_is_clearly_labelled_and_deterministic(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    setup_profile(client, headers)
    inquiry = create_inquiry(
        client,
        headers,
        subject="Services",
        message="Do you offer emergency appointments?",
    ).json()

    client.app.state.llm_override = mock_provider()
    first = client.post(
        f"/api/inquiries/{inquiry['id']}/draft", headers=headers, json={}
    )
    second = client.post(
        f"/api/inquiries/{inquiry['id']}/draft", headers=headers, json={}
    )
    assert first.status_code == 201 and second.status_code == 201
    one, two = first.json(), second.json()
    assert one["simulated"] is True
    assert one["provider"] == "mock"
    assert one["model"] == "mock-development"
    assert "SIMULATED" in one["suggested_response"].upper()
    assert one["suggested_response"] == two["suggested_response"]


# ---------------------------------------------------------------------------
# Human approval, history and no external sending
# ---------------------------------------------------------------------------


def test_approval_and_rejection_are_local_and_audited(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    setup_profile(client, headers)
    inquiry = create_inquiry(
        client,
        headers,
        subject="Hours",
        message="What are your opening hours?",
    ).json()
    client.app.state.llm_override = mock_provider()

    draft = client.post(
        f"/api/inquiries/{inquiry['id']}/draft", headers=headers, json={}
    ).json()

    approved = client.post(
        f"/api/inquiries/drafts/{draft['id']}/decision",
        headers=headers,
        json={"decision": "approved", "note": "Looks fine", "decided_by": "Owner"},
    )
    assert approved.status_code == 200, approved.text
    approved_body = approved.json()
    assert approved_body["status"] == "approved"
    assert approved_body["sent"] is False
    assert approved_body["approved_by"] == "Owner"

    # Already-decided drafts cannot be flipped.
    repeat = client.post(
        f"/api/inquiries/drafts/{draft['id']}/decision",
        headers=headers,
        json={"decision": "rejected"},
    )
    assert repeat.status_code == 422

    second_inquiry = create_inquiry(
        client,
        headers,
        subject="Services",
        message="Do you offer emergency appointments?",
        customer_email="other@example.com",
    ).json()
    second = client.post(
        f"/api/inquiries/{second_inquiry['id']}/draft", headers=headers, json={}
    ).json()
    rejected = client.post(
        f"/api/inquiries/drafts/{second['id']}/decision",
        headers=headers,
        json={"decision": "rejected", "note": "Needs a human rewrite"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["sent"] is False

    history = client.get("/api/inquiries/drafts", headers=headers).json()
    assert history["total"] == 2
    detail = client.get(
        f"/api/inquiries/drafts/{draft['id']}", headers=headers
    ).json()
    assert detail["status"] == "approved"

    with client.app.state.db.session() as conn:
        activities = fetch_all(
            conn,
            "SELECT * FROM activities WHERE workspace_id = ? ORDER BY id",
            (owner["workspace_id"],),
        )
        tool_executions = fetch_all(
            conn,
            "SELECT * FROM tool_executions WHERE workspace_id = ?",
            (owner["workspace_id"],),
        )
    types = {row["type"] for row in activities}
    assert "inquiry.received" in types
    assert "inquiry.draft_generated" in types
    assert "inquiry.draft_approved" in types
    assert "inquiry.draft_rejected" in types
    for row in activities:
        if row["type"] in {"inquiry.draft_approved", "inquiry.draft_rejected"}:
            payload = json.loads(row["metadata"])
            assert payload["sent"] is False
    assert tool_executions == []


# ---------------------------------------------------------------------------
# Workspace isolation and permissions
# ---------------------------------------------------------------------------


def test_workspace_isolation_for_inquiries_and_drafts(client):
    owner = register_ok(
        client, email="owner@example.com", workspace_name="First Response"
    )
    headers = bearer(owner["token"])
    setup_profile(client, headers)
    inquiry = create_inquiry(
        client,
        headers,
        subject="Private",
        message="This inquiry belongs to the first workspace.",
    ).json()
    client.app.state.llm_override = mock_provider()
    draft = client.post(
        f"/api/inquiries/{inquiry['id']}/draft", headers=headers, json={}
    ).json()

    other = register_ok(
        client, email="other@example.com", workspace_name="Second Response"
    )
    other_headers = bearer(other["token"])

    assert client.get("/api/inquiries", headers=other_headers).json()["total"] == 0
    assert client.get("/api/inquiries/drafts", headers=other_headers).json()["total"] == 0
    assert (
        client.get("/api/inquiries/escalations", headers=other_headers).json()["total"]
        == 0
    )
    assert (
        client.get(f"/api/inquiries/{inquiry['id']}", headers=other_headers).status_code
        == 404
    )
    assert (
        client.get(f"/api/inquiries/drafts/{draft['id']}", headers=other_headers).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/inquiries/{inquiry['id']}/draft", headers=other_headers, json={}
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/inquiries/drafts/{draft['id']}/decision",
            headers=other_headers,
            json={"decision": "approved"},
        ).status_code
        == 404
    )


def test_permission_enforcement_for_viewers(client):
    owner = register_ok(
        client, email="owner@example.com", workspace_name="Response Team"
    )
    headers = bearer(owner["token"])
    setup_profile(client, headers)
    inquiry = create_inquiry(
        client,
        headers,
        subject="Reader check",
        message="A viewer may read this inquiry but not act on it.",
    ).json()

    viewer = register_ok(
        client,
        email="viewer@example.com",
        name="Viewer",
        workspace_name="Viewer Response",
    )
    workspace_id = owner["workspace_id"]
    invite = client.post(
        f"/api/workspaces/{workspace_id}/members",
        headers=headers,
        json={"email": "viewer@example.com", "role": "viewer"},
    )
    assert invite.status_code == 201, invite.text
    switched = client.post(
        f"/api/workspaces/{workspace_id}/switch", headers=bearer(viewer["token"])
    )
    assert switched.status_code == 200, switched.text
    viewer_headers = bearer(switched.json()["token"])

    assert client.get("/api/inquiries", headers=viewer_headers).status_code == 200
    assert (
        client.get(f"/api/inquiries/{inquiry['id']}", headers=viewer_headers).status_code
        == 200
    )
    assert (
        create_inquiry(client, viewer_headers, message="Viewer tries to write.").status_code
        == 403
    )
    assert (
        client.post(
            f"/api/inquiries/{inquiry['id']}/draft", headers=viewer_headers, json={}
        ).status_code
        == 403
    )

    client.app.state.llm_override = mock_provider()
    draft = client.post(
        f"/api/inquiries/{inquiry['id']}/draft", headers=headers, json={}
    ).json()
    assert (
        client.post(
            f"/api/inquiries/drafts/{draft['id']}/decision",
            headers=viewer_headers,
            json={"decision": "approved"},
        ).status_code
        == 403
    )
