"""Phase 8: Command Center, derived CRM clients, search and notifications.

These tests only use stored records and the existing APIs. No model is
contacted and no value is fabricated: an empty workspace must return honest
zeros and empty lists.
"""

from __future__ import annotations

from datetime import datetime, timezone

from backend.database import fetch_one


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register_ok(
    client,
    *,
    email: str = "owner@example.com",
    password: str = "Secret123",
    name: str = "Owner",
    workspace_name: str = "Command Corp",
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


def create_lead(client, headers, **overrides):
    payload = {
        "name": "Acme Robotics",
        "domain": "acme.example",
        "industry": "Robotics",
        "contact_email": "ops@acme.example",
    }
    payload.update(overrides)
    response = client.post("/api/leads", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def create_project(client, headers, **overrides):
    payload = {"title": "Website redesign", "description": "Five page marketing site."}
    payload.update(overrides)
    response = client.post("/api/projects", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def create_order(client, headers, **overrides):
    payload = {
        "customer_name": "Acme Robotics",
        "customer_contact": "ops@acme.example",
        "title": "Build a five page website",
        "service_type": "website",
        "requirements": "Five responsive pages.",
        "priority": "high",
        "deadline_at": "2020-01-01T00:00:00Z",
    }
    payload.update(overrides)
    response = client.post("/api/execution/service-orders", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def create_inquiry(client, headers, **overrides):
    payload = {
        "customer_name": "Acme Robotics",
        "customer_email": "ops@acme.example",
        "channel": "email",
        "subject": "Question about the website",
        "message": "When can you start the project?",
    }
    payload.update(overrides)
    response = client.post("/api/inquiries", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def insert_failed_task(client, workspace_id: str, title: str = "Broken job") -> str:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    task_id = f"task-failed-{title.lower().replace(' ', '-')}"
    with client.app.state.db.session() as conn:
        conn.execute(
            """
            INSERT INTO tasks
                (id, workspace_id, title, description, agent_id, status, priority,
                 approval_required, position, created_at, updated_at)
            VALUES (?, ?, ?, '', 'cto', 'failed', 'high', 0, 0, ?, ?)
            """,
            (task_id, workspace_id, title, now, now),
        )
    return task_id


def insert_open_alert(client, workspace_id: str, title: str = "Disk pressure") -> str:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    alert_id = f"alert-{title.lower().replace(' ', '-')}"
    with client.app.state.db.session() as conn:
        conn.execute(
            """
            INSERT INTO alerts
                (id, workspace_id, severity, status, source_type, source_id, title,
                 message, metadata_json, created_at, updated_at)
            VALUES (?, ?, 'warning', 'open', 'monitoring', NULL, ?, ?, '{}', ?, ?)
            """,
            (alert_id, workspace_id, title, "Workspace needs attention.", now, now),
        )
    return alert_id


# ---------------------------------------------------------------------------
# Overview / command center aggregation
# ---------------------------------------------------------------------------


def test_empty_workspace_returns_honest_zeros_and_no_fake_trends(client):
    data = register_ok(client, workspace_name="Empty Command")
    headers = bearer(data["token"])
    workspace_id = data["workspace_id"]

    response = client.get("/api/overview?window=7", headers=headers)
    assert response.status_code == 200, response.text
    payload = response.json()
    cc = payload["command_center"]

    assert cc["window_days"] == 7
    assert set(cc["metrics"]["values"]) >= {
        "total_clients",
        "active_projects",
        "new_leads",
        "qualified_leads",
        "pending_inquiries",
        "pending_approvals",
        "active_workflows",
        "failed_tasks",
        "overdue_projects",
        "open_alerts",
    }
    assert all(value == 0 for value in cc["metrics"]["values"].values())
    assert cc["metrics"]["context"] == {"onboarding_profiles": 0, "approved_knowledge": 0}

    for name, points in cc["trends"]["series"].items():
        assert len(points) == 7, name
        assert all(point["value"] == 0 for point in points), name

    assert cc["delivery"]["total_orders"] == 0
    assert cc["notifications"]["notifications"] == []
    assert cc["activity"] == []
    assert payload["company"]["workspace_id"] == workspace_id

    # Existing top-level fields are preserved.
    assert "stats" in payload and "task_status" in payload and "recent_activity" in payload


def test_overview_window_is_validated_and_additive(client):
    data = register_ok(client, email="window@example.com", workspace_name="Window Co")
    headers = bearer(data["token"])

    assert client.get("/api/overview?window=1", headers=headers).status_code == 422
    assert client.get("/api/overview?window=120", headers=headers).status_code == 422

    payload = client.get("/api/overview?window=90", headers=headers).json()["command_center"]
    assert payload["window_days"] == 90
    assert len(payload["trends"]["series"]["leads_created"]) == 90


def test_metrics_reflect_real_records(client):
    data = register_ok(client, email="metrics@example.com", workspace_name="Metrics Co")
    headers = bearer(data["token"])
    workspace_id = data["workspace_id"]

    qualified = create_lead(client, headers, name="Qualified Co", contact_email="q@qualified.example")
    update = client.patch(
        f"/api/leads/{qualified['id']}",
        headers=headers,
        json={"stage": "qualified"},
    )
    assert update.status_code == 200, update.text

    converted = create_lead(client, headers, name="Converted Co", contact_email="c@converted.example")
    convert = client.patch(
        f"/api/leads/{converted['id']}",
        headers=headers,
        json={"stage": "converted", "status": "converted"},
    )
    assert convert.status_code == 200, convert.text

    project = create_project(client, headers)
    patched = client.patch(f"/api/projects/{project['id']}", headers=headers, json={"status": "active"})
    assert patched.status_code == 200, patched.text

    create_order(client, headers)
    create_inquiry(client, headers)
    insert_failed_task(client, workspace_id, title="Failing delivery task")
    insert_open_alert(client, workspace_id, title="Queue backlog")

    values = client.get("/api/overview?window=30", headers=headers).json()["command_center"]["metrics"]["values"]
    assert values["total_clients"] >= 1
    assert values["active_projects"] == 1
    assert values["new_leads"] == 2
    assert values["qualified_leads"] == 1
    assert values["pending_inquiries"] == 1
    assert values["failed_tasks"] == 1
    assert values["overdue_projects"] == 1
    assert values["open_alerts"] == 1
    assert values["pending_approvals"] == 0
    assert values["active_workflows"] == 0


# ---------------------------------------------------------------------------
# Derived clients and workspace search
# ---------------------------------------------------------------------------


def test_clients_and_client_workspace_are_derived_from_real_records(client):
    data = register_ok(client, email="crm@example.com", workspace_name="CRM Co")
    headers = bearer(data["token"])

    lead = create_lead(client, headers, name="Acme Robotics", contact_email="ops@acme.example")
    client.patch(
        f"/api/leads/{lead['id']}",
        headers=headers,
        json={"stage": "converted", "status": "converted"},
    )
    create_order(client, headers, customer_name="Acme Robotics")
    create_inquiry(client, headers, customer_name="Acme Robotics")

    listing = client.get("/api/clients", headers=headers)
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["total"] >= 1
    acme = next(item for item in body["clients"] if "acme" in item["name"].lower())
    assert acme["key"]
    assert "lead" in acme["sources"]
    assert "service_order" in acme["sources"]
    assert "inquiry" in acme["sources"]

    detail = client.get(f"/api/clients/{acme['key']}", headers=headers)
    assert detail.status_code == 200, detail.text
    workspace = detail.json()
    assert workspace["client"]["name"]
    for section in ("knowledge", "leads", "inquiries", "projects", "service_orders", "workflows", "evidence", "approvals", "activity"):
        assert section in workspace, section

    assert client.get("/api/clients/not-a-real-key", headers=headers).status_code == 404


def test_search_finds_clients_leads_and_projects_but_not_sensitive_agents(client):
    data = register_ok(client, email="search@example.com", workspace_name="Search Co")
    headers = bearer(data["token"])

    create_lead(client, headers, name="Northwind Traders", contact_email="hello@northwind.example")
    create_project(client, headers, title="Northwind marketing site")

    found = client.get("/api/search?q=northwind", headers=headers)
    assert found.status_code == 200, found.text
    groups = found.json()["groups"]
    assert groups["leads"], "lead should be searchable"
    assert groups["projects"], "project should be searchable"

    empty = client.get("/api/search?q=zzzz-no-match", headers=headers).json()
    assert all(not items for items in empty["groups"].values())

    # Agents are global, but search must not expose them by secret-ish metadata.
    agent = client.get("/api/search?q=ceo", headers=headers).json()
    for item in agent["groups"].get("agents", []):
        assert set(item) <= {"id", "name", "sublabel", "type"}


def test_workspace_isolation_for_clients_search_and_activity(client):
    first = register_ok(client, email="first@example.com", workspace_name="First Co")
    second = register_ok(client, email="second@example.com", workspace_name="Second Co")
    first_headers = bearer(first["token"])
    second_headers = bearer(second["token"])

    lead = create_lead(client, first_headers, name="Isolated Client", contact_email="x@isolated.example")
    client.patch(
        f"/api/leads/{lead['id']}",
        headers=first_headers,
        json={"stage": "converted", "status": "converted"},
    )

    first_clients = client.get("/api/clients", headers=first_headers).json()
    key = first_clients["clients"][0]["key"]

    assert client.get(f"/api/clients/{key}", headers=second_headers).status_code == 404
    second_search = client.get("/api/search?q=isolated", headers=second_headers).json()
    assert all(not items for items in second_search["groups"].values())
    assert client.get("/api/clients", headers=second_headers).json()["total"] == 0
    assert client.get("/api/command-center/activity", headers=second_headers).json()["activity"] == []


# ---------------------------------------------------------------------------
# Notifications and activity sanitisation
# ---------------------------------------------------------------------------


def test_notifications_are_derived_and_do_not_leak_metadata(client):
    data = register_ok(client, email="notify@example.com", workspace_name="Notify Co")
    headers = bearer(data["token"])
    workspace_id = data["workspace_id"]

    create_inquiry(client, headers, subject="Please call me back")
    create_order(client, headers)
    insert_open_alert(client, workspace_id, title="Queue backlog")
    insert_failed_task(client, workspace_id, title="Broken workflow step")

    response = client.get("/api/notifications", headers=headers)
    assert response.status_code == 200, response.text
    payload = response.json()
    kinds = {item["kind"] for item in payload["notifications"]}
    assert {"inquiry", "alert", "task", "delivery"} <= kinds
    assert payload["total"] == len(payload["notifications"])
    for item in payload["notifications"]:
        assert "metadata" not in item
        assert "payload" not in item
        assert item["href"].startswith("#/")


def test_recent_activity_is_workspace_scoped_and_sanitised(client):
    data = register_ok(client, email="activity@example.com", workspace_name="Activity Co")
    headers = bearer(data["token"])
    workspace_id = data["workspace_id"]

    create_lead(client, headers, name="Activity Lead")
    insert_open_alert(client, workspace_id, title="Activity alert")

    response = client.get("/api/command-center/activity?limit=10", headers=headers)
    assert response.status_code == 200, response.text
    items = response.json()["activity"]
    assert items, "creating records should write activity"
    for item in items:
        assert "metadata" not in item
        assert set(item) <= {"id", "type", "message", "created_at", "agent_name", "agent_color", "related"}
        if item.get("related"):
            assert set(item["related"]) == {"type", "id", "href"}

    # The overview embeds the same sanitized activity.
    overview_items = client.get("/api/overview", headers=headers).json()["command_center"]["activity"]
    assert all("metadata" not in item for item in overview_items)


# ---------------------------------------------------------------------------
# Permissions
# ---------------------------------------------------------------------------


def test_viewer_can_read_command_center_but_cannot_write(client):
    owner = register_ok(client, email="owner-rbac@example.com", workspace_name="RBAC Co")
    workspace_id = owner["workspace_id"]

    viewer = register_ok(client, email="viewer-rbac@example.com", name="Viewer", workspace_name="Viewer Co")
    client.post(
        f"/api/workspaces/{workspace_id}/members",
        headers=bearer(owner["token"]),
        json={"email": "viewer-rbac@example.com", "role": "viewer"},
    )
    switched = client.post(
        f"/api/workspaces/{workspace_id}/switch",
        headers=bearer(viewer["token"]),
        json={},
    )
    assert switched.status_code == 200, switched.text
    viewer_headers = bearer(switched.json()["token"])

    for path in ("/api/overview", "/api/clients", "/api/search?q=acme", "/api/notifications", "/api/command-center/activity"):
        assert client.get(path, headers=viewer_headers).status_code == 200, path

    denied = client.post("/api/leads", headers=viewer_headers, json={"name": "Should Fail"})
    assert denied.status_code == 403, denied.text

    denied_order = client.post(
        "/api/execution/service-orders",
        headers=viewer_headers,
        json={"customer_name": "Nope", "title": "Should Fail"},
    )
    assert denied_order.status_code == 403, denied_order.text


def test_command_center_metrics_are_workspace_scoped(client):
    first = register_ok(client, email="scope-a@example.com", workspace_name="Scope A")
    second = register_ok(client, email="scope-b@example.com", workspace_name="Scope B")

    create_lead(client, bearer(first["token"]), name="Only In A")
    create_project(client, bearer(first["token"]))

    first_metrics = client.get("/api/overview", headers=bearer(first["token"])).json()["command_center"]["metrics"]["values"]
    second_metrics = client.get("/api/overview", headers=bearer(second["token"])).json()["command_center"]["metrics"]["values"]

    assert first_metrics["total_clients"] >= 0
    assert first_metrics["new_leads"] == 1
    assert first_metrics["active_projects"] == 0  # new project is not active yet
    assert second_metrics["new_leads"] == 0
    assert second_metrics["active_projects"] == 0
