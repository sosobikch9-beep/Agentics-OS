"""AI LeadFlow onboarding API tests.

The suite uses the existing auth, tenancy and permission helpers. No external
service is contacted; every test uses a fresh SQLite database.
"""

from __future__ import annotations

from backend.database import fetch_one
from backend.leadflow.service import list_knowledge


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register_ok(
    client,
    *,
    email: str = "owner@example.com",
    password: str = "Secret123",
    name: str = "Owner",
    workspace_name: str = "Acme Corp",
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


BUSINESS = {
    "business_name": "Bright Smile Dental",
    "website": "https://brightsmile.example",
    "industry": "Dental",
    "country": "United States",
    "service_regions": ["Austin", "Texas"],
    "business_description": "Family dental clinic with appointment booking.",
    "services_offered": ["cleanings", "whitening"],
    "operating_hours": {
        "timezone": "America/Chicago",
        "monday": "09:00-17:00",
        "tuesday": "09:00-17:00",
    },
    "public_contact_channels": [
        {"kind": "email", "value": "hello@brightsmile.example", "label": "Front desk"},
        {"kind": "phone", "value": "+1-512-555-0100"},
    ],
}

COMMUNICATION = {
    "enabled_channels": ["email", "phone"],
    "preferred_channel": "email",
    "preferred_language": "en",
    "response_style": "friendly",
    "communication_preferences": {"no_calls_before": "09:00"},
    "crm_information": {"name": "Practice CRM", "type": "crm"},
    "follow_up_rules": ["ask permission before each channel change"],
}

QUALIFICATION = {
    "target_industries": ["Dental", "Healthcare"],
    "service_areas": ["Austin", "Texas"],
    "desired_customer_types": ["family clinics"],
    "qualification_criteria": ["has a public website", "accepts appointments"],
    "disqualification_criteria": ["outside Texas"],
    "min_score": 50,
}

FOLLOW_UP = {
    "follow_ups_enabled": True,
    "permitted_intervals_hours": [24, 72, 168],
    "max_attempts": 3,
    "consent_requirement": "explicit opt-in before any follow-up",
    "stop_conditions": ["reply received", "opt-out requested"],
    "channel": "email",
}

AUTONOMY = {
    "automation_level": "assisted",
    "auto_replies_enabled": False,
    "explicit_authorization": False,
    "human_review_required": True,
}


def _onboarding(client, headers=None):
    response = client.get("/api/leadflow/onboarding", headers=headers or {})
    assert response.status_code == 200, response.text
    return response.json()


def test_onboarding_defaults_are_safe(client):
    data = _onboarding(client)
    profile = data["profile"]

    assert profile["business_name"] == ""
    assert profile["follow_up"]["follow_ups_enabled"] is False
    assert profile["follow_up"]["external_sending_enabled"] is False
    assert profile["follow_up"]["max_attempts"] == 0
    assert profile["autonomy"]["auto_replies_enabled"] is False
    assert profile["autonomy"]["automation_level"] == "none"
    assert profile["autonomy"]["explicit_authorization"] is False
    assert profile["completion"]["complete"] is False
    assert "business" in profile["completion"]["missing"]
    assert data["knowledge"] == []


def test_create_and_update_business_profile(client):
    response = client.put("/api/leadflow/business-profile", json=BUSINESS)
    assert response.status_code == 200, response.text
    profile = response.json()["profile"]

    assert profile["business_name"] == BUSINESS["business_name"]
    assert profile["website"] == BUSINESS["website"]
    assert profile["service_regions"] == ["Austin", "Texas"]
    assert profile["services_offered"] == ["cleanings", "whitening"]
    assert profile["operating_hours"]["timezone"] == "America/Chicago"
    assert profile["public_contact_channels"][0]["value"] == "hello@brightsmile.example"

    # Partial update preserves other business fields.
    updated = client.put(
        "/api/leadflow/business-profile",
        json={"business_description": "Updated public description."},
    )
    assert updated.status_code == 200, updated.text
    changed = updated.json()["profile"]
    assert changed["business_description"] == "Updated public description."
    assert changed["business_name"] == BUSINESS["business_name"]
    assert changed["services_offered"] == ["cleanings", "whitening"]

    fetched = client.get("/api/leadflow/business-profile")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["business"]["business_name"] == BUSINESS["business_name"]


def test_communication_partial_update_preserves_existing_values(client):
    first = client.put("/api/leadflow/communication", json=COMMUNICATION)
    assert first.status_code == 200, first.text
    assert first.json()["profile"]["communication"]["enabled_channels"] == ["email", "phone"]

    second = client.put(
        "/api/leadflow/communication", json={"preferred_language": "es"}
    )
    assert second.status_code == 200, second.text
    communication = second.json()["profile"]["communication"]
    assert communication["preferred_language"] == "es"
    assert communication["enabled_channels"] == ["email", "phone"]
    assert communication["crm_information"]["name"] == "Practice CRM"


def test_qualification_configuration_integrates_with_existing_criteria(client):
    saved = client.put("/api/leadflow/qualification", json=QUALIFICATION)
    assert saved.status_code == 200, saved.text
    profile = saved.json()["profile"]
    assert profile["qualification"]["target_industries"] == ["Dental", "Healthcare"]

    criteria = client.get("/api/leadflow/qualification-criteria")
    assert criteria.status_code == 200, criteria.text
    payload = criteria.json()
    assert payload["industries"] == ["Dental", "Healthcare"]
    assert "has a public website" in payload["needs"]
    assert payload["min_score"] == 50

    # The returned shape is accepted by the existing qualification endpoint.
    lead = client.post("/api/leads", json={"name": "Integration Dental", "industry": "Dental"})
    assert lead.status_code == 201, lead.text
    qualified = client.post(
        f"/api/leads/{lead.json()['id']}/qualify",
        json={"criteria": {**payload, "countries": [], "regions": []}, "use_ai": False},
    )
    assert qualified.status_code == 200, qualified.text
    assert qualified.json()["qualification"]["mode"] == "heuristic"
    assert qualified.json()["qualification"]["factors"]


def test_follow_up_defaults_and_guardrails(client):
    default = client.get("/api/leadflow/follow-up")
    assert default.status_code == 200, default.text
    assert default.json()["follow_up"]["follow_ups_enabled"] is False
    assert default.json()["follow_up"]["external_sending_enabled"] is False

    invalid = client.put(
        "/api/leadflow/follow-up",
        json={"follow_ups_enabled": True, "max_attempts": 0},
    )
    assert invalid.status_code == 422, invalid.text

    saved = client.put("/api/leadflow/follow-up", json=FOLLOW_UP)
    assert saved.status_code == 200, saved.text
    policy = saved.json()["profile"]["follow_up"]
    assert policy["follow_ups_enabled"] is True
    assert policy["external_sending_enabled"] is False
    assert policy["permitted_intervals_hours"] == [24, 72, 168]
    assert policy["max_attempts"] == 3


def test_auto_reply_defaults_and_authorization(client):
    default = client.get("/api/leadflow/autonomy")
    assert default.status_code == 200, default.text
    assert default.json()["autonomy"]["auto_replies_enabled"] is False
    assert default.json()["autonomy"]["automation_level"] == "none"

    unauthorized = client.put(
        "/api/leadflow/autonomy",
        json={"auto_replies_enabled": True, "automation_level": "authorized_auto_reply"},
    )
    assert unauthorized.status_code == 422, unauthorized.text

    authorized = client.put(
        "/api/leadflow/autonomy",
        json={
            "automation_level": "authorized_auto_reply",
            "auto_replies_enabled": True,
            "explicit_authorization": True,
            "authorization_note": "Owner approved low-risk FAQ replies.",
            "permitted_auto_reply_channels": ["email"],
            "low_risk_only": True,
            "require_approved_knowledge_only": True,
            "human_review_required": True,
        },
    )
    assert authorized.status_code == 200, authorized.text
    autonomy = authorized.json()["profile"]["autonomy"]
    assert autonomy["auto_replies_enabled"] is True
    assert autonomy["explicit_authorization"] is True
    assert autonomy["low_risk_only"] is True

    # Authorization cannot be silently dropped by a partial unset update.
    still_on = client.put("/api/leadflow/autonomy", json={"human_review_required": False})
    assert still_on.status_code == 200, still_on.text
    assert still_on.json()["profile"]["autonomy"]["auto_replies_enabled"] is True


def test_knowledge_base_access_defaults_to_approved_only(client):
    approved = client.post(
        "/api/leadflow/knowledge",
        json={
            "kind": "faq",
            "title": "Do you accept walk-ins?",
            "content": "Walk-ins are welcome before 11:00.",
        },
    )
    assert approved.status_code == 201, approved.text
    pending = client.post(
        "/api/leadflow/knowledge",
        json={
            "kind": "approved_price",
            "title": "Cleaning price",
            "content": "A standard cleaning is $99.",
            "approved": False,
        },
    )
    assert pending.status_code == 201, pending.text

    approved_only = client.get("/api/leadflow/knowledge")
    assert approved_only.status_code == 200, approved_only.text
    items = approved_only.json()["items"]
    assert [item["title"] for item in items] == ["Do you accept walk-ins?"]

    all_items = client.get("/api/leadflow/knowledge?approved_only=false")
    assert all_items.status_code == 200, all_items.text
    assert len(all_items.json()["items"]) == 2

    db = client.app.state.db
    workspace_items = list_knowledge(db, "default", approved_only=True)
    assert [item["title"] for item in workspace_items] == ["Do you accept walk-ins?"]

    updated = client.patch(
        f"/api/leadflow/knowledge/{pending.json()['id']}",
        json={"approved": True, "content": "A standard cleaning is $95."},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["approved"] is True
    assert updated.json()["content"] == "A standard cleaning is $95."

    deleted = client.delete(f"/api/leadflow/knowledge/{pending.json()['id']}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True


def test_completion_requires_configured_sections(client):
    premature = client.post("/api/leadflow/onboarding/complete")
    assert premature.status_code == 422, premature.text

    for response in (
        client.put("/api/leadflow/business-profile", json=BUSINESS),
        client.put("/api/leadflow/communication", json=COMMUNICATION),
        client.put("/api/leadflow/qualification", json=QUALIFICATION),
        client.put("/api/leadflow/follow-up", json=FOLLOW_UP),
        client.put("/api/leadflow/autonomy", json=AUTONOMY),
        client.post(
            "/api/leadflow/knowledge",
            json={"kind": "service_description", "title": "Cleanings", "content": "Routine cleanings."},
        ),
    ):
        assert response.status_code in (200, 201), response.text

    completed = client.post("/api/leadflow/onboarding/complete")
    assert completed.status_code == 200, completed.text
    profile = completed.json()["profile"]
    assert profile["completion"]["complete"] is True
    assert profile["completion"]["missing"] == []
    assert profile["completed_at"]


def test_input_validation_and_sensitive_data_protection(client):
    short_name = client.put("/api/leadflow/business-profile", json={"business_name": "X"})
    assert short_name.status_code == 422, short_name.text

    bad_website = client.put(
        "/api/leadflow/business-profile",
        json={"business_name": "Valid Co", "website": "javascript:alert(1)"},
    )
    assert bad_website.status_code == 422, bad_website.text

    secret_communication = client.put(
        "/api/leadflow/communication",
        json={
            "enabled_channels": ["email"],
            "crm_information": {"name": "CRM", "nested": {"api_key": "super-secret"}},
        },
    )
    assert secret_communication.status_code == 422, secret_communication.text
    assert "super-secret" not in secret_communication.text

    secret_knowledge = client.post(
        "/api/leadflow/knowledge",
        json={
            "kind": "faq",
            "title": "Secret test",
            "content": "This should be rejected.",
            "metadata": {"token": "should-not-be-stored"},
        },
    )
    assert secret_knowledge.status_code == 422, secret_knowledge.text
    assert "should-not-be-stored" not in secret_knowledge.text

    safe = client.put(
        "/api/leadflow/communication",
        json={"enabled_channels": ["email"], "crm_information": {"name": "CRM", "type": "crm"}},
    )
    assert safe.status_code == 200, safe.text
    assert "api_key" not in safe.text.lower()
    assert "password" not in safe.text.lower()


def test_workspace_isolation(client):
    first = register_ok(client, email="first@example.com", workspace_name="First Co")
    second = register_ok(client, email="second@example.com", workspace_name="Second Co")
    first_headers = bearer(first["token"])
    second_headers = bearer(second["token"])

    saved = client.put(
        "/api/leadflow/business-profile", headers=first_headers, json=BUSINESS
    )
    assert saved.status_code == 200, saved.text
    created = client.post(
        "/api/leadflow/knowledge",
        headers=first_headers,
        json={"kind": "faq", "title": "First only", "content": "Private FAQ."},
    )
    assert created.status_code == 201, created.text

    foreign = client.get("/api/leadflow/onboarding", headers=second_headers)
    assert foreign.status_code == 200, foreign.text
    foreign_profile = foreign.json()["profile"]
    assert foreign_profile["business_name"] == ""
    assert foreign.json()["knowledge"] == []

    denied = client.patch(
        f"/api/leadflow/knowledge/{created.json()['id']}",
        headers=second_headers,
        json={"title": "Hijacked"},
    )
    assert denied.status_code == 404, denied.text

    db = client.app.state.db
    with db.session() as conn:
        first_row = fetch_one(
            conn,
            "SELECT business_name FROM leadflow_customer_profiles WHERE workspace_id = ?",
            (first["workspace_id"],),
        )
        second_row = fetch_one(
            conn,
            "SELECT business_name FROM leadflow_customer_profiles WHERE workspace_id = ?",
            (second["workspace_id"],),
        )
        second_knowledge = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM leadflow_knowledge_items WHERE workspace_id = ?",
            (second["workspace_id"],),
        )
    assert first_row["business_name"] == BUSINESS["business_name"]
    assert second_row is None
    assert second_knowledge["c"] == 0


def test_permission_enforcement_for_viewers(client):
    owner = register_ok(client, email="owner@example.com", workspace_name="Team Co")
    viewer = register_ok(
        client, email="viewer@example.com", name="Viewer", workspace_name="Viewer Co"
    )
    workspace_id = owner["workspace_id"]
    invite = client.post(
        f"/api/workspaces/{workspace_id}/members",
        headers=bearer(owner["token"]),
        json={"email": "viewer@example.com", "role": "viewer"},
    )
    assert invite.status_code == 201, invite.text
    switched = client.post(
        f"/api/workspaces/{workspace_id}/switch", headers=bearer(viewer["token"])
    )
    assert switched.status_code == 200, switched.text
    viewer_headers = bearer(switched.json()["token"])

    read = client.get("/api/leadflow/onboarding", headers=viewer_headers)
    assert read.status_code == 200, read.text

    write = client.put(
        "/api/leadflow/business-profile", headers=viewer_headers, json=BUSINESS
    )
    assert write.status_code == 403, write.text

    knowledge = client.post(
        "/api/leadflow/knowledge",
        headers=viewer_headers,
        json={"kind": "faq", "title": "Blocked", "content": "Nope."},
    )
    assert knowledge.status_code == 403, knowledge.text


def test_completion_requires_approved_knowledge_and_reverts_on_unapproval(client):
    for response in (
        client.put("/api/leadflow/business-profile", json=BUSINESS),
        client.put("/api/leadflow/communication", json=COMMUNICATION),
        client.put("/api/leadflow/qualification", json=QUALIFICATION),
        client.put("/api/leadflow/follow-up", json=FOLLOW_UP),
        client.put("/api/leadflow/autonomy", json=AUTONOMY),
    ):
        assert response.status_code == 200, response.text

    pending = client.post(
        "/api/leadflow/knowledge",
        json={
            "kind": "faq",
            "title": "Pending FAQ",
            "content": "Not approved for AI use yet.",
            "approved": False,
        },
    )
    assert pending.status_code == 201, pending.text

    blocked = client.post("/api/leadflow/onboarding/complete")
    assert blocked.status_code == 422, blocked.text

    approved = client.patch(
        f"/api/leadflow/knowledge/{pending.json()['id']}", json={"approved": True}
    )
    assert approved.status_code == 200, approved.text

    completed = client.post("/api/leadflow/onboarding/complete")
    assert completed.status_code == 200, completed.text
    assert completed.json()["profile"]["completion"]["complete"] is True
    assert completed.json()["profile"]["approved_knowledge_count"] == 1

    unapproved = client.patch(
        f"/api/leadflow/knowledge/{pending.json()['id']}", json={"approved": False}
    )
    assert unapproved.status_code == 200, unapproved.text

    after = client.get("/api/leadflow/onboarding")
    assert after.status_code == 200, after.text
    profile = after.json()["profile"]
    assert profile["completion"]["complete"] is False
    assert profile["completion"]["status"] == "in_progress"
    assert profile["completed_at"] is None
