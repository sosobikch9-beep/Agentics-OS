"""Phase 5: AI LeadFlow automation template runner tests.

Everything runs against the existing execution layer with a temporary SQLite
database and the deterministic fake LLM. No external service is contacted and
no message is sent.
"""

from __future__ import annotations

from backend.database import fetch_all, fetch_one


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register_ok(
    client,
    *,
    email: str = "owner@example.com",
    password: str = "Secret123",
    name: str = "Owner",
    workspace_name: str = "Automation Corp",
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


def set_autonomy(client, headers, level="execute_reversible", **extra):
    response = client.put(
        "/api/execution/autonomy",
        headers=headers,
        json={"level": level, **extra},
    )
    assert response.status_code == 200, response.text
    return response.json()


def create_run(client, headers, template_id, payload):
    response = client.post(
        f"/api/automation/templates/{template_id}/runs",
        headers=headers,
        json=payload,
    )
    return response


def execute_run(client, headers, run_id):
    return client.post(
        f"/api/automation/runs/{run_id}/execute",
        headers=headers,
        json={},
    )


def capture_lead(client, headers, **overrides):
    payload = {
        "name": "Bright Smile Dental",
        "domain": "brightsmile.example",
        "country": "US",
        "industry": "dental",
        "contact_name": "Sam",
        "contact_email": "sam@brightsmile.example",
    }
    payload.update(overrides)
    created = create_run(client, headers, "lead_capture", {"input": payload})
    assert created.status_code == 201, created.text
    run = execute_run(client, headers, created.json()["id"])
    assert run.status_code == 200, run.text
    return run.json()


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


def lead_id_for(client, headers, name="Bright Smile Dental"):
    leads = client.get("/api/leads", headers=headers).json()["leads"]
    return next(lead["id"] for lead in leads if lead["name"] == name)


# ---------------------------------------------------------------------------
# Registration and validation
# ---------------------------------------------------------------------------


def test_templates_are_registered_with_versions_and_safety_metadata(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])

    response = client.get("/api/automation/templates", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    ids = {template["template_id"] for template in data["templates"]}
    assert ids == {
        "lead_capture",
        "lead_classification",
        "crm_management",
        "customer_response_preparation",
        "follow_up_preparation",
    }
    for template in data["templates"]:
        assert template["version"] == "1.0.0"
        assert template["steps"]
        assert template["external_actions"] is False
        assert template["sends_messages"] is False
        assert template["safety_notes"]

    detail = client.get("/api/automation/templates/lead_capture", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["template_id"] == "lead_capture"
    assert detail.json()["input_schema"]["required"] == ["name"]

    missing = client.get("/api/automation/templates/nope", headers=headers)
    assert missing.status_code == 404


def test_configuration_validation_rejects_bad_input_and_unknown_config(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])

    invalid = client.post(
        "/api/automation/templates/lead_capture/validate",
        headers=headers,
        json={"input": {}, "config": {}},
    )
    assert invalid.status_code == 200, invalid.text
    assert invalid.json()["valid"] is False
    assert invalid.json()["errors"]

    extra = client.post(
        "/api/automation/templates/lead_capture/validate",
        headers=headers,
        json={"input": {"name": "Acme", "unexpected": True}, "config": {}},
    )
    assert extra.status_code == 200
    assert extra.json()["valid"] is False

    valid = client.post(
        "/api/automation/templates/lead_capture/validate",
        headers=headers,
        json={"input": {"name": "Acme"}, "config": {"source_label": "website"}},
    )
    assert valid.status_code == 200
    assert valid.json()["valid"] is True

    rejected_create = create_run(client, headers, "lead_capture", {"input": {}})
    assert rejected_create.status_code == 422, rejected_create.text


# ---------------------------------------------------------------------------
# Successful execution of every template
# ---------------------------------------------------------------------------


def test_lead_capture_stores_lead_deduplicates_and_records_provenance(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    set_autonomy(client, headers)

    result = capture_lead(client, headers)
    assert result["status"] == "completed", result
    assert [step["status"] for step in result["steps"]] == ["completed", "completed"]
    assert result["template_id"] == "lead_capture"
    assert result["template_version"] == "1.0.0"

    capture_output = result["steps"][1]["output"]
    assert capture_output["created"] is True
    assert capture_output["sent"] is False
    assert capture_output["source_type"] == "api"

    leads = client.get("/api/leads", headers=headers).json()["leads"]
    assert [lead["name"] for lead in leads] == ["Bright Smile Dental"]

    with client.app.state.db.session() as conn:
        source = fetch_one(
            conn,
            "SELECT * FROM lead_sources WHERE workspace_id = ? ORDER BY created_at DESC",
            (owner["workspace_id"],),
        )
        assert source is not None
        assert source["provider"] == "api"

    # A second capture of the same domain reuses the existing lead.
    again = capture_lead(client, headers, name="Bright Smile Dental Inc")
    output = again["steps"][1]["output"]
    assert output["created"] is False
    assert output["duplicate_of"]
    assert client.get("/api/leads", headers=headers).json()["total"] == 1


def test_lead_classification_uses_workspace_criteria_and_saves_evidence(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    set_autonomy(client, headers)
    capture_lead(client, headers)
    lead_id = lead_id_for(client, headers)

    created = create_run(
        client,
        headers,
        "lead_classification",
        {"input": {"lead_id": lead_id}, "config": {"keywords": ["dental"]}},
    )
    assert created.status_code == 201, created.text
    executed = execute_run(client, headers, created.json()["id"])
    assert executed.status_code == 200, executed.text
    run = executed.json()
    assert run["status"] == "completed"
    assert [step["status"] for step in run["steps"]] == ["completed", "completed"]

    classification = run["steps"][1]["output"]
    assert classification["qualification"]["score"] is not None
    assert classification["criteria"]["keywords"] == ["dental"]
    assert classification["limitations"] is not None

    with client.app.state.db.session() as conn:
        record = fetch_one(
            conn,
            "SELECT * FROM qualifications WHERE workspace_id = ? AND lead_id = ?",
            (owner["workspace_id"], lead_id),
        )
        assert record is not None


def test_crm_management_updates_stage_and_records_activity(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    set_autonomy(client, headers)
    capture_lead(client, headers)
    lead_id = lead_id_for(client, headers)

    created = create_run(
        client,
        headers,
        "crm_management",
        {
            "input": {
                "lead_id": lead_id,
                "stage": "qualified",
                "activity_message": "Moved to qualified by automation.",
            }
        },
    )
    assert created.status_code == 201, created.text
    executed = execute_run(client, headers, created.json()["id"])
    assert executed.status_code == 200, executed.text
    run = executed.json()
    assert run["status"] == "completed"
    assert [step["status"] for step in run["steps"]] == ["completed", "completed", "completed"]

    lead = client.get(f"/api/leads/{lead_id}", headers=headers).json()
    assert lead["stage"] == "qualified"

    with client.app.state.db.session() as conn:
        activities = fetch_all(
            conn,
            "SELECT * FROM lead_activities WHERE workspace_id = ? AND lead_id = ?",
            (owner["workspace_id"], lead_id),
        )
    assert any(row["type"] == "crm.automation" for row in activities)


def test_response_preparation_uses_approved_knowledge_and_never_sends(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    # Lead setup needs reversible tools; the response template itself only
    # needs read/draft tools, so we drop to draft_recommend before running it.
    set_autonomy(client, headers, level="execute_reversible")
    capture_lead(client, headers)
    lead_id = lead_id_for(client, headers)
    set_autonomy(client, headers, level="draft_recommend")
    add_knowledge(
        client,
        headers,
        title="Emergency appointments",
        content="Emergency appointments are available during business hours.",
    )

    created = create_run(
        client,
        headers,
        "customer_response_preparation",
        {
            "input": {
                "lead_id": lead_id,
                "customer_question": "Do you offer emergency appointments?",
            }
        },
    )
    assert created.status_code == 201, created.text
    executed = execute_run(client, headers, created.json()["id"])
    assert executed.status_code == 200, executed.text
    run = executed.json()
    assert run["status"] == "completed"
    draft = run["steps"][2]["output"]
    assert draft["sent"] is False
    assert draft["escalated"] is False
    assert draft["draft_id"]
    assert draft["body"]

    with client.app.state.db.session() as conn:
        stored = fetch_all(
            conn,
            "SELECT * FROM outreach_drafts WHERE workspace_id = ?",
            (owner["workspace_id"],),
        )
    assert len(stored) == 1
    assert stored[0]["status"] == "draft"


def test_response_preparation_escalates_uncertain_and_unapproved_knowledge(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    set_autonomy(client, headers, level="execute_reversible")
    capture_lead(client, headers)
    lead_id = lead_id_for(client, headers)
    set_autonomy(client, headers, level="draft_recommend")
    add_knowledge(
        client,
        headers,
        title="Unapproved price list",
        content="A cleaning costs 100 dollars.",
        kind="approved_price",
        approved=False,
    )

    created = create_run(
        client,
        headers,
        "customer_response_preparation",
        {
            "input": {
                "lead_id": lead_id,
                "customer_question": "How much does a cleaning cost?",
            }
        },
    )
    executed = execute_run(client, headers, created.json()["id"])
    assert executed.status_code == 200, executed.text
    run = executed.json()
    draft = run["steps"][2]["output"]
    assert draft["escalated"] is True
    assert draft["draft_id"] is None
    assert draft["sent"] is False

    alerts = client.get(
        f"/api/automation/runs/{run['id']}/alerts", headers=headers
    ).json()["alerts"]
    assert any(alert["metadata"].get("escalated") for alert in alerts)

    # No unapproved content leaks into a stored draft.
    with client.app.state.db.session() as conn:
        drafts = fetch_all(
            conn,
            "SELECT * FROM outreach_drafts WHERE workspace_id = ?",
            (owner["workspace_id"],),
        )
    assert drafts == []


def test_follow_up_preparation_respects_policy_consent_and_stop_conditions(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    set_autonomy(client, headers)
    capture_lead(client, headers)
    lead_id = lead_id_for(client, headers)

    # Policy defaults to follow-ups disabled: the record must be suppressed.
    first = create_run(
        client,
        headers,
        "follow_up_preparation",
        {"input": {"lead_id": lead_id, "consent_confirmed": True}},
    )
    first_run = execute_run(client, headers, first.json()["id"]).json()
    assert first_run["status"] == "completed"
    assert first_run["steps"][1]["output"]["status"] == "suppressed"
    assert first_run["steps"][1]["output"]["sent"] is False

    policy = client.put(
        "/api/leadflow/follow-up",
        headers=headers,
        json={
            "follow_ups_enabled": True,
            "external_sending_enabled": False,
            "permitted_intervals_hours": [24],
            "max_attempts": 2,
            "consent_requirement": "explicit",
            "stop_conditions": ["asked to stop"],
            "channel": "email",
        },
    )
    assert policy.status_code == 200, policy.text

    no_consent = create_run(
        client,
        headers,
        "follow_up_preparation",
        {"input": {"lead_id": lead_id, "consent_confirmed": False}},
    )
    no_consent_run = execute_run(client, headers, no_consent.json()["id"]).json()
    assert no_consent_run["steps"][1]["output"]["status"] == "suppressed"

    due = create_run(
        client,
        headers,
        "follow_up_preparation",
        {"input": {"lead_id": lead_id, "consent_confirmed": True}},
    )
    due_run = execute_run(client, headers, due.json()["id"]).json()
    output = due_run["steps"][1]["output"]
    assert due_run["status"] == "completed"
    assert output["status"] == "due"
    assert output["sent"] is False
    assert output["scheduled_for"]

    stopped = create_run(
        client,
        headers,
        "follow_up_preparation",
        {
            "input": {
                "lead_id": lead_id,
                "consent_confirmed": True,
                "stop_reason": "Customer asked to stop",
            }
        },
    )
    stopped_run = execute_run(client, headers, stopped.json()["id"]).json()
    assert stopped_run["steps"][1]["output"]["status"] == "suppressed"

    with client.app.state.db.session() as conn:
        records = fetch_all(
            conn,
            "SELECT * FROM leadflow_follow_up_records WHERE workspace_id = ?",
            (owner["workspace_id"],),
        )
    assert records
    assert all(record["status"] in {"due", "suppressed"} for record in records)


# ---------------------------------------------------------------------------
# Failures, retries, autonomy and duplicate prevention
# ---------------------------------------------------------------------------


def test_failed_execution_records_retries_and_alert(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    set_autonomy(client, headers, max_auto_retries=1)

    created = create_run(
        client,
        headers,
        "lead_classification",
        {"input": {"lead_id": "does-not-exist"}},
    )
    assert created.status_code == 201, created.text
    executed = execute_run(client, headers, created.json()["id"])
    assert executed.status_code == 200, executed.text
    run = executed.json()
    assert run["status"] == "failed"
    assert run["steps"][1]["status"] == "failed"
    assert run["steps"][1]["attempts"] == 2

    events = client.get(
        f"/api/automation/runs/{run['id']}/events", headers=headers
    ).json()["events"]
    assert any(event["event_type"] == "step.retrying" for event in events)
    assert any(event["event_type"] == "workflow.failed" for event in events)

    alerts = client.get(
        f"/api/automation/runs/{run['id']}/alerts", headers=headers
    ).json()["alerts"]
    assert alerts


def test_retry_limit_is_bounded_by_policy(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    set_autonomy(client, headers, max_auto_retries=0)

    created = create_run(
        client,
        headers,
        "lead_classification",
        {"input": {"lead_id": "does-not-exist"}},
    )
    run = execute_run(client, headers, created.json()["id"]).json()
    assert run["status"] == "failed"
    assert run["steps"][1]["attempts"] == 1


def test_autonomy_policy_blocks_reversible_steps_and_creates_alert(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    set_autonomy(client, headers, level="draft_recommend")

    created = create_run(
        client,
        headers,
        "lead_capture",
        {"input": {"name": "Blocked Lead", "domain": "blocked.example"}},
    )
    run = execute_run(client, headers, created.json()["id"]).json()
    assert run["status"] == "blocked"
    assert run["steps"][0]["status"] == "completed"
    assert run["steps"][1]["status"] == "blocked"
    assert "autonomy policy" in (run["steps"][1]["error"] or "").lower()

    assert client.get("/api/leads", headers=headers).json()["total"] == 0
    alerts = client.get(
        f"/api/automation/runs/{run['id']}/alerts", headers=headers
    ).json()["alerts"]
    assert alerts


def test_idempotency_prevents_duplicate_runs_and_leads(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    set_autonomy(client, headers)

    payload = {
        "input": {"name": "Unique Co", "domain": "unique.example"},
        "idempotency_key": "capture-once",
    }
    first = create_run(client, headers, "lead_capture", payload)
    assert first.status_code == 201, first.text
    first_id = first.json()["id"]
    assert first.json()["duplicate_prevented"] is False

    second = create_run(client, headers, "lead_capture", payload)
    assert second.status_code == 201, second.text
    assert second.json()["duplicate_prevented"] is True
    assert second.json()["id"] == first_id

    executed = execute_run(client, headers, first_id)
    assert executed.status_code == 200
    assert executed.json()["status"] == "completed"

    # A completed run cannot be executed again.
    repeat = execute_run(client, headers, first_id)
    assert repeat.status_code == 409
    assert client.get("/api/leads", headers=headers).json()["total"] == 1


# ---------------------------------------------------------------------------
# Workspace isolation and permissions
# ---------------------------------------------------------------------------


def test_workspace_isolation_for_runs_events_and_alerts(client):
    owner = register_ok(client, email="owner@example.com", workspace_name="First Corp")
    headers = bearer(owner["token"])
    set_autonomy(client, headers)
    created = create_run(
        client, headers, "lead_capture", {"input": {"name": "Private Co"}}
    )
    run_id = created.json()["id"]

    other = register_ok(client, email="other@example.com", workspace_name="Second Corp")
    other_headers = bearer(other["token"])

    assert client.get(f"/api/automation/runs/{run_id}", headers=other_headers).status_code == 404
    assert client.get(f"/api/automation/runs/{run_id}/events", headers=other_headers).status_code == 404
    assert client.get(f"/api/automation/runs/{run_id}/alerts", headers=other_headers).status_code == 404
    assert client.post(f"/api/automation/runs/{run_id}/execute", headers=other_headers, json={}).status_code == 404
    assert client.get("/api/automation/runs", headers=other_headers).json()["total"] == 0


def test_permission_enforcement_for_viewers(client):
    owner = register_ok(client, email="owner@example.com", workspace_name="Team Corp")
    viewer = register_ok(
        client, email="viewer@example.com", name="Viewer", workspace_name="Viewer Corp"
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

    assert client.get("/api/automation/templates", headers=viewer_headers).status_code == 200

    create = create_run(
        client, viewer_headers, "lead_capture", {"input": {"name": "Nope"}}
    )
    assert create.status_code == 403, create.text

    # Even a run created by the owner cannot be executed by a viewer.
    owner_headers = bearer(owner["token"])
    set_autonomy(client, owner_headers)
    created = create_run(
        client, owner_headers, "lead_capture", {"input": {"name": "Owner Lead"}}
    )
    denied = execute_run(client, viewer_headers, created.json()["id"])
    assert denied.status_code == 403, denied.text


# ---------------------------------------------------------------------------
# Pause / cancel and the no-external-send guarantee
# ---------------------------------------------------------------------------


def test_pause_and_cancel_eligible_workflows(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    set_autonomy(client, headers)

    paused = create_run(
        client, headers, "lead_capture", {"input": {"name": "Paused Co"}}
    )
    pause = client.post(
        f"/api/automation/runs/{paused.json()['id']}/pause", headers=headers
    )
    assert pause.status_code == 200, pause.text
    assert pause.json()["status"] == "paused"

    resumed = execute_run(client, headers, paused.json()["id"])
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "completed"

    cancelled = create_run(
        client, headers, "lead_capture", {"input": {"name": "Cancelled Co"}}
    )
    cancel = client.post(
        f"/api/automation/runs/{cancelled.json()['id']}/cancel", headers=headers
    )
    assert cancel.status_code == 200, cancel.text
    assert cancel.json()["status"] == "cancelled"
    assert execute_run(client, headers, cancelled.json()["id"]).status_code == 409

    # Terminal workflows cannot be paused.
    refused = client.post(
        f"/api/automation/runs/{paused.json()['id']}/pause", headers=headers
    )
    assert refused.status_code == 409


def test_no_external_messages_or_external_tools_are_used(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    set_autonomy(client, headers)
    capture_lead(client, headers)
    lead_id = lead_id_for(client, headers)
    add_knowledge(
        client,
        headers,
        title="Opening hours",
        content="We are open Monday to Friday, 9am to 5pm.",
    )

    response_run = create_run(
        client,
        headers,
        "customer_response_preparation",
        {"input": {"lead_id": lead_id, "customer_question": "When are you open?"}},
    )
    executed = execute_run(client, headers, response_run.json()["id"]).json()
    assert executed["status"] == "completed"
    assert executed["steps"][2]["output"]["sent"] is False

    with client.app.state.db.session() as conn:
        forbidden = fetch_all(
            conn,
            """
            SELECT * FROM tool_executions
            WHERE workspace_id = ? AND tool_name IN
                ('http.request', 'email.draft.create', 'outreach.draft.create')
            """,
            (owner["workspace_id"],),
        )
        drafts = fetch_all(
            conn,
            "SELECT * FROM outreach_drafts WHERE workspace_id = ?",
            (owner["workspace_id"],),
        )
        follow_ups = fetch_all(
            conn,
            "SELECT * FROM leadflow_follow_up_records WHERE workspace_id = ?",
            (owner["workspace_id"],),
        )
    assert forbidden == []
    assert all(draft["status"] == "draft" for draft in drafts)
    assert all(record["status"] in {"due", "suppressed"} for record in follow_ups)
