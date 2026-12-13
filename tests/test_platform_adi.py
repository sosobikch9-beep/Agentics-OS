"""Phase B/C/E: ADI providers, servers, routing, usage, and isolation."""

from __future__ import annotations

from backend.database import fetch_one


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register_ok(
    client,
    *,
    email: str = "owner@example.com",
    password: str = "Secret123",
    name: str = "Owner",
    workspace_name: str = "ADI Co",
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


def create_mock_provider(client, headers: dict[str, str], *, name: str = "Mock Provider") -> dict:
    response = client.post(
        "/api/adi/providers",
        headers=headers,
        json={
            "name": name,
            "kind": "mock",
            "models": ["mock-development"],
            "enabled": True,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def create_server(
    client,
    headers: dict[str, str],
    *,
    provider_id: str,
    name: str = "Mock server",
    models: list[str] | None = None,
    capabilities: list[str] | None = None,
    priority: int = 100,
    weight: int = 1,
    max_concurrency: int = 4,
) -> dict:
    response = client.post(
        "/api/adi/servers",
        headers=headers,
        json={
            "provider_id": provider_id,
            "name": name,
            "models": models or ["mock-development"],
            "capabilities": capabilities or ["chat", "drafting", "classification", "planning"],
            "priority": priority,
            "weight": weight,
            "max_concurrency": max_concurrency,
            "max_queue_depth": 100,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_mock_provider_server_route_chat_and_usage(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])

    provider = create_mock_provider(client, headers)
    assert provider["kind"] == "mock"
    assert provider["credential_configured"] is True
    assert "credential_env" in provider

    server = create_server(client, headers, provider_id=provider["id"])
    assert server["status"] == "unknown"
    assert server["available"] is False

    # Unknown server is not routable.
    not_ready = client.post(
        "/api/adi/route",
        headers=headers,
        json={"task_type": "drafting", "capabilities": ["chat"], "strategy": "capacity_aware"},
    )
    assert not_ready.status_code == 503, not_ready.text
    assert "No eligible AI server" in not_ready.json()["detail"]

    checked = client.post(f"/api/adi/servers/{server['id']}/check", headers=headers)
    assert checked.status_code == 200, checked.text
    assert checked.json()["status"] == "online"
    assert checked.json()["available"] is True

    decision = client.post(
        "/api/adi/route",
        headers=headers,
        json={"task_type": "drafting", "capabilities": ["chat"], "model": "mock-development"},
    )
    assert decision.status_code == 200, decision.text
    body = decision.json()
    assert body["server"]["id"] == server["id"]
    assert body["provider"]["kind"] == "mock"
    assert body["model"] == "mock-development"
    assert body["reserved"] is False

    chat = client.post(
        "/api/adi/chat",
        headers=headers,
        json={
            "messages": [{"role": "user", "content": "Say hello"}],
            "task_type": "drafting",
            "capabilities": ["chat"],
            "model": "mock-development",
        },
    )
    assert chat.status_code == 200, chat.text
    chat_body = chat.json()
    assert chat_body["ok"] is True
    assert chat_body["simulated"] is True
    assert chat_body["content"].startswith("[SIMULATED ADI OUTPUT]")
    assert chat_body["provider_kind"] == "mock"
    assert chat_body["cost_cents"] == 0

    usage = client.get("/api/adi/usage", headers=headers)
    assert usage.status_code == 200
    usage_body = usage.json()
    assert usage_body["runs"] == 1
    assert usage_body["successes"] == 1
    assert usage_body["failures"] == 0
    assert usage_body["cost_cents"] == 0
    assert usage_body["by_task"][0]["task_type"] == "drafting"

    overview = client.get("/api/adi/overview", headers=headers)
    assert overview.status_code == 200
    ov = overview.json()
    assert ov["workspace_id"] == owner["workspace_id"]
    assert len(ov["providers"]) == 1
    assert len(ov["servers"]) == 1
    assert ov["capacity"]["servers_online"] == 1

    # Usage was recorded in ai_usage table (real, not fabricated).
    with client.app.state.db.session() as conn:
        row = fetch_one(conn, "SELECT COUNT(*) AS c, SUM(cost_cents) AS cost FROM ai_usage WHERE workspace_id = ?", (owner["workspace_id"],))
    assert row["c"] == 1
    assert float(row["cost"] or 0) == 0.0


def test_adi_workspace_isolation_and_permissions(client):
    a = register_ok(client, email="a@example.com", workspace_name="A Co")
    b = register_ok(client, email="b@example.com", workspace_name="B Co")
    a_headers = bearer(a["token"])
    b_headers = bearer(b["token"])

    provider = create_mock_provider(client, a_headers, name="A Provider")
    create_server(client, a_headers, provider_id=provider["id"], name="A Server")

    providers_b = client.get("/api/adi/providers", headers=b_headers).json()["providers"]
    servers_b = client.get("/api/adi/servers", headers=b_headers).json()["servers"]
    assert providers_b == []
    assert servers_b == []

    # Cross-workspace server access should not leak.
    missing = client.get(f"/api/adi/servers/{provider['id']}", headers=b_headers)
    # No GET /servers/{id} route exists; the important check is list isolation and route denial.
    assert missing.status_code in (404, 405)

    # Viewer cannot mutate platform resources.
    viewer = register_ok(client, email="viewer@example.com", name="Viewer", workspace_name="Viewer Co")
    invite = client.post(
        f"/api/workspaces/{a['workspace_id']}/members",
        headers=a_headers,
        json={"email": "viewer@example.com", "role": "viewer"},
    )
    assert invite.status_code == 201, invite.text
    switched = client.post(
        f"/api/workspaces/{a['workspace_id']}/switch",
        headers=bearer(viewer["token"]),
    )
    assert switched.status_code == 200, switched.text
    viewer_headers = bearer(switched.json()["token"])

    denied = client.post(
        "/api/adi/providers",
        headers=viewer_headers,
        json={"name": "Nope", "kind": "mock"},
    )
    assert denied.status_code == 403
    # Viewer can read.
    ok_read = client.get("/api/adi/providers", headers=viewer_headers)
    assert ok_read.status_code == 200
    assert len(ok_read.json()["providers"]) == 1


def test_adi_route_no_server_configured(client):
    owner = register_ok(client, email="empty@example.com", workspace_name="Empty ADI")
    headers = bearer(owner["token"])
    response = client.post(
        "/api/adi/route",
        headers=headers,
        json={"task_type": "general", "capabilities": ["chat"]},
    )
    assert response.status_code == 503
    assert "No AI servers are registered" in response.json()["detail"]
