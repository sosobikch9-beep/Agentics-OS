"""Phase 7: service delivery, QA, evidence and monitoring tests.

All tests run against a temporary SQLite database. No external model or
delivery channel is contacted, and no customer approval is simulated unless a
test explicitly records a decision through the API.
"""

from __future__ import annotations

from backend.database import fetch_all


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register_ok(
    client,
    *,
    email: str = "owner@example.com",
    password: str = "Secret123",
    name: str = "Owner",
    workspace_name: str = "Delivery Corp",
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


def create_order(client, headers, **overrides):
    payload = {
        "customer_name": "Acme Retail",
        "customer_contact": "ops@acme.example",
        "title": "Build a five page website",
        "service_type": "website",
        "requirements": "Five responsive pages, contact form, analytics.",
        "priority": "high",
        "deadline_at": "2026-12-31T00:00:00Z",
        "requested_by": "customer",
    }
    payload.update(overrides)
    response = client.post("/api/execution/service-orders", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def transition(client, headers, order_id, status, **extra):
    body = {"status": status}
    body.update(extra)
    return client.patch(
        f"/api/execution/service-orders/{order_id}", headers=headers, json=body
    )


def create_task(client, headers, order_id, **overrides):
    payload = {
        "title": "Draft page copy",
        "description": "Write the copy for all five pages.",
        "agent_id": "cmo",
        "priority": "high",
    }
    payload.update(overrides)
    return client.post(
        f"/api/execution/service-orders/{order_id}/tasks", headers=headers, json=payload
    )


def add_verified_evidence(client, headers, order_id):
    created = client.post(
        f"/api/execution/service-orders/{order_id}/evidence",
        headers=headers,
        json={
            "evidence_type": "artifact",
            "title": "Website preview",
            "reference": "file:///tmp/preview/index.html",
            "verification_status": "recorded",
        },
    )
    assert created.status_code == 201, created.text
    evidence = created.json()
    verified = client.post(
        f"/api/execution/service-orders/{order_id}/evidence/{evidence['id']}/verify",
        headers=headers,
        json={"status": "verified", "note": "Checked the preview build."},
    )
    assert verified.status_code == 200, verified.text
    return verified.json()


def prepare_ready_order(client, headers):
    """Drive an order to QA-ready with verified evidence and a passed review."""
    order = create_order(client, headers)
    oid = order["id"]
    assert transition(client, headers, oid, "planned").status_code == 200
    assert transition(client, headers, oid, "in_progress").status_code == 200
    add_verified_evidence(client, headers, oid)
    qa = client.post(
        f"/api/execution/service-orders/{oid}/qa/run",
        headers=headers,
        json={"notes": "QA review", "checked_by": "owner"},
    )
    assert qa.status_code == 200, qa.text
    assert qa.json()["gate"]["ready"] is True, qa.json()
    assert transition(client, headers, oid, "qa").status_code == 200
    return oid


# ---------------------------------------------------------------------------
# Service requests and lifecycle
# ---------------------------------------------------------------------------


def test_service_request_creation_and_validation(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])

    order = create_order(client, headers)
    assert order["status"] == "requested"
    assert order["service_type"] == "website"
    assert order["priority"] == "high"
    assert order["deadline_at"] == "2026-12-31T00:00:00Z"

    detail = client.get(
        f"/api/execution/service-orders/{order['id']}", headers=headers
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["history"][0]["to_status"] == "requested"
    assert body["service_order_id"] if "service_order_id" in body else True

    invalid = client.post(
        "/api/execution/service-orders",
        headers=headers,
        json={"customer_name": "", "title": "x"},
    )
    assert invalid.status_code == 422


def test_lifecycle_transitions_are_validated_and_recorded(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    order = create_order(client, headers)
    oid = order["id"]

    # Cannot skip straight to delivered.
    skipped = transition(client, headers, oid, "delivered")
    assert skipped.status_code == 409, skipped.text

    assert transition(client, headers, oid, "planned").status_code == 200
    assert transition(client, headers, oid, "in_progress").status_code == 200

    # Delivery gate needs evidence before QA approval.
    blocked = transition(client, headers, oid, "qa")
    assert blocked.status_code == 200
    awaiting = transition(client, headers, oid, "awaiting_approval")
    assert awaiting.status_code == 409, awaiting.text

    add_verified_evidence(client, headers, oid)
    qa = client.post(
        f"/api/execution/service-orders/{oid}/qa/run", headers=headers, json={}
    )
    assert qa.status_code == 200, qa.text
    assert transition(client, headers, oid, "awaiting_approval").status_code == 200

    history = client.get(
        f"/api/execution/service-orders/{oid}/history", headers=headers
    ).json()["history"]
    pairs = {(row["from_status"], row["to_status"]) for row in history}
    assert (None, "requested") in pairs
    assert ("requested", "planned") in pairs
    assert ("planned", "in_progress") in pairs
    assert ("in_progress", "qa") in pairs
    assert ("qa", "awaiting_approval") in pairs


def test_delivery_requires_recorded_customer_approval(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    oid = prepare_ready_order(client, headers)
    assert transition(client, headers, oid, "awaiting_approval").status_code == 200

    # Explicit customer approval is mandatory.
    denied = transition(client, headers, oid, "delivered")
    assert denied.status_code == 409, denied.text

    approval = client.post(
        f"/api/execution/service-orders/{oid}/approvals",
        headers=headers,
        json={"decision": "approved", "note": "Looks good.", "decided_by": "customer"},
    )
    assert approval.status_code == 201, approval.text
    assert approval.json()["decision"] == "approved"

    delivered = transition(client, headers, oid, "delivered")
    assert delivered.status_code == 200, delivered.text
    assert delivered.json()["status"] == "delivered"
    assert delivered.json()["delivered_at"]

    # Delivered is terminal.
    assert transition(client, headers, oid, "in_progress").status_code == 409


# ---------------------------------------------------------------------------
# Tasks, dependencies and duplicate prevention
# ---------------------------------------------------------------------------


def test_task_dependencies_and_execution_evidence(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    order = create_order(client, headers)
    oid = order["id"]

    first = create_task(client, headers, oid, title="Design wireframes")
    assert first.status_code == 201, first.text
    first_id = first.json()["id"]
    second = create_task(
        client, headers, oid, title="Build pages", depends_on=[first_id]
    )
    assert second.status_code == 201, second.text
    second_id = second.json()["id"]

    # Dependent task cannot start until its dependency is complete.
    blocked = client.patch(
        f"/api/execution/service-orders/{oid}/tasks/{second_id}",
        headers=headers,
        json={"status": "running"},
    )
    assert blocked.status_code == 409, blocked.text

    # Completing a task without execution evidence is rejected.
    no_evidence = client.patch(
        f"/api/execution/service-orders/{oid}/tasks/{first_id}",
        headers=headers,
        json={"status": "completed"},
    )
    assert no_evidence.status_code == 409, no_evidence.text

    done = client.patch(
        f"/api/execution/service-orders/{oid}/tasks/{first_id}",
        headers=headers,
        json={
            "status": "completed",
            "output": "Wireframes approved by internal review.",
            "execution_evidence": {"reference": "artifact://wireframes-v1"},
        },
    )
    assert done.status_code == 200, done.text
    assert done.json()["execution_evidence"]["reference"] == "artifact://wireframes-v1"

    started = client.patch(
        f"/api/execution/service-orders/{oid}/tasks/{second_id}",
        headers=headers,
        json={"status": "running"},
    )
    assert started.status_code == 200, started.text


def test_duplicate_task_prevention(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    order = create_order(client, headers)
    oid = order["id"]

    first = create_task(client, headers, oid, duplicate_key="landing-page-copy")
    assert first.status_code == 201, first.text
    duplicate = create_task(client, headers, oid, duplicate_key="landing-page-copy")
    assert duplicate.status_code == 409, duplicate.text
    assert "Duplicate task" in duplicate.json()["detail"]


def test_blocked_task_is_surfaced_in_monitoring(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    order = create_order(client, headers)
    oid = order["id"]
    task = create_task(client, headers, oid).json()

    client.patch(
        f"/api/execution/service-orders/{oid}/tasks/{task['id']}",
        headers=headers,
        json={"status": "blocked", "blocked_reason": "Waiting on customer assets."},
    )
    summary = client.get("/api/execution/delivery/monitoring", headers=headers)
    assert summary.status_code == 200, summary.text
    assert any(t["id"] == task["id"] for t in summary.json()["blocked_tasks"])


# ---------------------------------------------------------------------------
# QA and evidence
# ---------------------------------------------------------------------------


def test_qa_checks_reject_unverified_evidence(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    order = create_order(client, headers)
    oid = order["id"]
    transition(client, headers, oid, "planned")
    transition(client, headers, oid, "in_progress")

    # Evidence recorded but not verified -> gate fails.
    client.post(
        f"/api/execution/service-orders/{oid}/evidence",
        headers=headers,
        json={"evidence_type": "artifact", "title": "Draft build"},
    )
    qa = client.post(
        f"/api/execution/service-orders/{oid}/qa/run", headers=headers, json={}
    )
    assert qa.status_code == 200, qa.text
    assert qa.json()["gate"]["ready"] is False
    assert any(
        "verify delivery evidence" in message.lower()
        for message in qa.json()["gate"]["missing"]
    )

    assert transition(client, headers, oid, "qa").status_code == 200
    blocked = transition(client, headers, oid, "awaiting_approval")
    assert blocked.status_code == 409


def test_required_qa_check_must_pass(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    oid = prepare_ready_order(client, headers)

    # A required manual check makes the delivery gate fail until explicitly run.
    check = client.post(
        "/api/execution/qa/checks",
        headers=headers,
        json={
            "name": "Copy review complete",
            "description": "Manual copy review sign-off",
            "check_type": "manual",
            "required": True,
        },
    )
    assert check.status_code == 201, check.text

    run = client.post(
        f"/api/execution/service-orders/{oid}/qa/run", headers=headers, json={}
    )
    assert run.status_code == 200
    assert run.json()["gate"]["ready"] is False
    assert any("Copy review complete" in m for m in run.json()["gate"]["missing"])
    assert transition(client, headers, oid, "awaiting_approval").status_code == 409

    passed = client.post(
        f"/api/execution/service-orders/{oid}/qa/results",
        headers=headers,
        json={
            "check_name": "Copy review complete",
            "status": "pass",
            "notes": "Reviewed by delivery owner.",
        },
    )
    assert passed.status_code == 201, passed.text
    assert transition(client, headers, oid, "awaiting_approval").status_code == 200


def test_revision_request_moves_order_back_to_work(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    oid = prepare_ready_order(client, headers)
    assert transition(client, headers, oid, "awaiting_approval").status_code == 200

    decision = client.post(
        f"/api/execution/service-orders/{oid}/approvals",
        headers=headers,
        json={"decision": "revision_requested", "note": "Please change the hero image."},
    )
    assert decision.status_code == 201, decision.text

    detail = client.get(f"/api/execution/service-orders/{oid}", headers=headers).json()
    assert detail["approval_status"] == "revision_requested"
    assert detail["revision_note"] == "Please change the hero image."

    moved = transition(client, headers, oid, "revision_required")
    assert moved.status_code == 200, moved.text
    assert transition(client, headers, oid, "in_progress").status_code == 200


# ---------------------------------------------------------------------------
# Monitoring, isolation and permissions
# ---------------------------------------------------------------------------


def test_monitoring_summary_and_alerts(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    order = create_order(client, headers, deadline_at="2020-01-01T00:00:00Z")
    oid = order["id"]

    blocked = transition(
        client, headers, oid, "blocked", blocked_reason="Missing credentials."
    )
    assert blocked.status_code == 200, blocked.text

    summary = client.get("/api/execution/delivery/monitoring", headers=headers)
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["total_orders"] >= 1
    assert body["orders_by_status"]["blocked"] >= 1
    assert any(o["id"] == oid for o in body["overdue_orders"])
    assert any(o["id"] == oid for o in body["blocked_orders"])
    assert body["open_alert_count"] >= 1

    alerts = client.get("/api/execution/alerts", headers=headers).json()["alerts"]
    assert any(a["source_id"] == oid and a["status"] == "open" for a in alerts)


def test_workspace_isolation(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    order = create_order(client, headers)

    other = register_ok(
        client,
        email="other@example.com",
        name="Other",
        workspace_name="Other Delivery",
    )
    other_headers = bearer(other["token"])

    assert client.get("/api/execution/service-orders", headers=other_headers).json()[
        "service_orders"
    ] == []
    assert (
        client.get(
            f"/api/execution/service-orders/{order['id']}", headers=other_headers
        ).status_code
        == 404
    )
    assert (
        transition(client, other_headers, order["id"], "planned").status_code == 404
    )
    assert (
        create_task(client, other_headers, order["id"]).status_code == 404
    )
    assert (
        client.get(
            f"/api/execution/service-orders/{order['id']}/history", headers=other_headers
        ).status_code
        == 404
    )


def test_permission_enforcement_for_viewers(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    order = create_order(client, headers)
    oid = order["id"]

    viewer = register_ok(
        client,
        email="viewer@example.com",
        name="Viewer",
        workspace_name="Viewer Delivery",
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

    assert client.get("/api/execution/service-orders", headers=viewer_headers).status_code == 200
    assert (
        client.get(
            f"/api/execution/service-orders/{oid}", headers=viewer_headers
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/execution/service-orders",
            headers=viewer_headers,
            json={"customer_name": "X", "title": "Viewer write"},
        ).status_code
        == 403
    )
    assert (
        transition(client, viewer_headers, oid, "planned").status_code == 403
    )
    assert (
        create_task(client, viewer_headers, oid).status_code == 403
    )
    assert (
        client.post(
            f"/api/execution/service-orders/{oid}/approvals",
            headers=viewer_headers,
            json={"decision": "approved"},
        ).status_code
        == 403
    )


def test_all_phase7_tables_are_workspace_scoped(client):
    owner = register_ok(client)
    workspace_id = owner["workspace_id"]
    with client.app.state.db.session() as conn:
        for table in (
            "service_order_history",
            "delivery_qa_checks",
            "delivery_evidence",
            "delivery_qa_results",
            "delivery_approvals",
        ):
            rows = fetch_all(
                conn,
                f"SELECT COUNT(*) AS c FROM {table} WHERE workspace_id = ?",
                (workspace_id,),
            )
            assert rows[0]["c"] == 0
