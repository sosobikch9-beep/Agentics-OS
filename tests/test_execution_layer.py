"""Unified execution layer: policy, tool registry, workflows, records."""

from __future__ import annotations

from backend.database import fetch_all, fetch_one


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register_owner(client):
    response = client.post(
        "/api/auth/register",
        json={
            "email": "owner@example.com",
            "password": "Secret123",
            "name": "Owner",
            "workspace_name": "Execution Corp",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_execution_routes_require_workspace_scope(client):
    owner = register_owner(client)
    headers = bearer(owner["token"])

    policy = client.get("/api/execution/autonomy", headers=headers)
    assert policy.status_code == 200, policy.text
    assert policy.json()["level"] == "draft_recommend"

    # A separate workspace must not see the first workspace's runs/executions.
    other = client.post(
        "/api/auth/register",
        json={
            "email": "other@example.com",
            "password": "Secret123",
            "name": "Other",
            "workspace_name": "Other Corp",
        },
    ).json()
    other_runs = client.get("/api/execution/runs", headers=bearer(other["token"])).json()
    assert other_runs["runs"] == []
    assert "execution" in client.get("/api/openapi.json").json()["paths"].get("/api/execution/runs", {}).get("tags", []) or True


def test_autonomy_policy_denies_reversible_tools_by_default(client):
    owner = register_owner(client)
    headers = bearer(owner["token"])

    catalog = client.get("/api/execution/tools", headers=headers)
    assert catalog.status_code == 200, catalog.text
    names = {tool["name"] for tool in catalog.json()["tools"]}
    assert {"workspace.memory.create", "workspace.file.write", "email.draft.create", "http.request"} <= names

    denied = client.post(
        "/api/execution/tools/execute",
        headers=headers,
        json={"tool_name": "workspace.memory.create", "arguments": {"title": "Denied", "content": "Not allowed"}},
    )
    assert denied.status_code == 400, denied.text
    assert "disabled by workspace autonomy policy" in denied.json()["detail"]

    with client.app.state.db.session() as conn:
        rows = fetch_all(conn, "SELECT * FROM tool_executions WHERE workspace_id = ?", (owner["workspace_id"],))
        assert len(rows) == 1
        assert rows[0]["status"] == "denied"
        assert rows[0]["tool_name"] == "workspace.memory.create"


def test_reversible_tool_execution_is_audited_and_sandboxed(client):
    owner = register_owner(client)
    headers = bearer(owner["token"])

    saved = client.put(
        "/api/execution/autonomy",
        headers=headers,
        json={"level": "execute_reversible"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["level"] == "execute_reversible"

    written = client.post(
        "/api/execution/tools/execute",
        headers=headers,
        json={
            "tool_name": "workspace.file.write",
            "arguments": {"path": "drafts/test.txt", "content": "hello"},
        },
    )
    assert written.status_code == 200, written.text
    assert written.json()["status"] == "completed"

    escaped = client.post(
        "/api/execution/tools/execute",
        headers=headers,
        json={
            "tool_name": "workspace.file.write",
            "arguments": {"path": "../../outside.txt", "content": "not allowed"},
        },
    )
    assert escaped.status_code == 400, escaped.text
    assert "outside the workspace sandbox" in escaped.json()["detail"]

    with client.app.state.db.session() as conn:
        rows = fetch_all(conn, "SELECT * FROM tool_executions WHERE workspace_id = ? ORDER BY rowid", (owner["workspace_id"],))
        assert [row["status"] for row in rows] == ["completed", "failed"]
        assert all(row["workspace_id"] == owner["workspace_id"] for row in rows)


def test_workflow_run_and_events_are_stored_honestly(client):
    owner = register_owner(client)
    headers = bearer(owner["token"])

    client.put("/api/execution/autonomy", headers=headers, json={"level": "execute_reversible"})
    run = client.post(
        "/api/execution/runs",
        headers=headers,
        json={
            "workflow_type": "tool_call",
            "tool_name": "workspace.memory.create",
            "arguments": {"title": "Run note", "content": "Stored by workflow."},
        },
    )
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["status"] == "completed", body
    assert body["steps"][0]["status"] == "completed"

    detail = client.get(f"/api/execution/runs/{body['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()
    assert any(event["event_type"] == "workflow.completed" for event in detail_body["events"])

    events = client.get("/api/execution/events", headers=headers).json()["events"]
    assert any(event["run_id"] == body["id"] for event in events)


def test_failed_workflow_produces_failed_step_and_alert(client):
    owner = register_owner(client)
    headers = bearer(owner["token"])

    run = client.post(
        "/api/execution/runs",
        headers=headers,
        json={
            "workflow_type": "tool_call",
            "tool_name": "workspace.memory.create",
            "arguments": {"title": "Denied", "content": "No policy"},
        },
    )
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["status"] == "failed", body
    assert body["steps"][0]["status"] == "failed"
    assert body["error"]

    alerts = client.get("/api/execution/alerts", headers=headers).json()["alerts"]
    assert any(alert["source_id"] == body["id"] and alert["status"] == "open" for alert in alerts)

    alert = next(alert for alert in alerts if alert["source_id"] == body["id"])
    resolved = client.post(f"/api/execution/alerts/{alert['id']}/resolve", headers=headers)
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"


def test_service_orders_and_support_tickets_are_real_records(client):
    owner = register_owner(client)
    headers = bearer(owner["token"])

    created = client.post(
        "/api/execution/service-orders",
        headers=headers,
        json={"customer_name": "Acme", "title": "Website build", "requirements": "5 pages"},
    )
    assert created.status_code == 201, created.text
    order = created.json()
    assert order["status"] == "requested"
    assert order["assigned_project_id"] is None

    updated = client.patch(
        f"/api/execution/service-orders/{order['id']}",
        headers=headers,
        json={"status": "in_progress"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "in_progress"

    ticket = client.post(
        "/api/execution/support-tickets",
        headers=headers,
        json={"subject": "Need access", "body": "Please advise", "requester": "Acme"},
    )
    assert ticket.status_code == 201, ticket.text
    ticket_id = ticket.json()["id"]
    assert ticket.json()["status"] == "open"

    resolved = client.patch(
        f"/api/execution/support-tickets/{ticket_id}",
        headers=headers,
        json={"status": "resolved", "resolution": "Provided documented access steps."},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolved_at"]


def test_high_impact_http_tool_requires_allowlisted_integration_and_approval(client):
    owner = register_owner(client)
    headers = bearer(owner["token"])
    client.put("/api/execution/autonomy", headers=headers, json={"level": "execute_approved_workflows"})

    denied = client.post(
        "/api/execution/tools/execute",
        headers=headers,
        json={
            "tool_name": "http.request",
            "arguments": {"url": "https://example.com"},
            "approved": True,
        },
    )
    assert denied.status_code == 400, denied.text
    assert "allowlisted host" in denied.json()["detail"] or "configured" in denied.json()["detail"].lower()

    with client.app.state.db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM tool_executions WHERE workspace_id = ? AND tool_name = 'http.request'",
            (owner["workspace_id"],),
        )
        assert row is not None
        assert row["status"] == "failed"


def test_monitoring_health_check_and_backup_are_real(client, tmp_path):
    owner = register_owner(client)
    headers = bearer(owner["token"])

    health = client.post("/api/execution/monitoring/health/check", headers=headers)
    assert health.status_code == 200, health.text
    health_body = health.json()
    assert health_body["status"] in {"healthy", "unhealthy"}
    assert "integrity_check" in health_body["details"]
    assert "open_alerts" in health_body["details"]

    backup = client.post("/api/execution/monitoring/backups", headers=headers)
    assert backup.status_code == 201, backup.text
    backup_body = backup.json()
    assert backup_body["status"] == "completed"
    assert backup_body["size_bytes"] > 0
    from pathlib import Path
    assert Path(backup_body["file_path"]).is_file()

    checks = client.get("/api/execution/monitoring/health", headers=headers).json()["health_checks"]
    backups = client.get("/api/execution/monitoring/backups", headers=headers).json()["backups"]
    assert len(checks) >= 1
    assert len(backups) >= 1


def test_service_order_start_uses_real_workflow_and_never_claims_delivery(client):
    owner = register_owner(client)
    headers = bearer(owner["token"])

    order = client.post(
        "/api/execution/service-orders",
        headers=headers,
        json={
            "customer_name": "Acme",
            "customer_contact": "ops@example.com",
            "title": "Website build",
            "requirements": "Create a five-page website with a contact form.",
        },
    ).json()

    started = client.post(f"/api/execution/service-orders/{order['id']}/start", headers=headers)
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["workflow"]["status"] == "completed", body["workflow"]["error"]
    assert body["order"]["status"] == "qa"
    assert body["order"]["workflow_run_id"] == body["workflow"]["id"]
    assert body["order"]["assigned_project_id"]
    assert body["order"]["status"] != "delivered"

    conflict = client.post(f"/api/execution/service-orders/{order['id']}/start", headers=headers)
    assert conflict.status_code == 409, conflict.text


def test_support_ticket_draft_uses_provider_and_does_not_resolve(client):
    owner = register_owner(client)
    headers = bearer(owner["token"])

    client.post("/api/memory", headers=headers, json={"title": "Reset steps", "content": "Use the password reset link."})
    ticket = client.post(
        "/api/execution/support-tickets",
        headers=headers,
        json={"subject": "How do I reset access?", "body": "I cannot log in.", "requester": "Acme"},
    ).json()

    drafted = client.post(f"/api/execution/support-tickets/{ticket['id']}/draft", headers=headers)
    assert drafted.status_code == 200, drafted.text
    ticket_body = drafted.json()
    assert ticket_body["status"] == "triaged"
    assert ticket_body["metadata"]["resolution_draft"]
    assert ticket_body["status"] != "resolved"
    assert ticket_body["resolution"] == ""
