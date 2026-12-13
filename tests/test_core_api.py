"""Core API, seeding, validation, and static app tests."""

from __future__ import annotations

from pathlib import Path

EXPECTED_AGENTS = {
    "ceo",
    "cto",
    "coo",
    "cfo",
    "cmo",
    "cro",
    "researcher",
    "copywriter",
}


def test_health_reports_database_and_seeded_agents(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["database"] == "ok"
    assert data["agents"] == 8
    assert data["version"] == "0.5.0"


def test_agent_directory_is_seeded_from_definitions(client):
    response = client.get("/api/agents")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 8
    assert {agent["id"] for agent in data["agents"]} == EXPECTED_AGENTS
    ceo = next(agent for agent in data["agents"] if agent["id"] == "ceo")
    assert ceo["name"]
    assert ceo["title"]
    assert ceo["responsibilities"]
    assert "CEO" in ceo["system_prompt"] or "Astra" in ceo["system_prompt"]

    detail = client.get("/api/agents/cto")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["id"] == "cto"
    assert payload["stats"]["total"] == 0
    assert isinstance(payload["recent_tasks"], list)


def test_overview_starts_clean(client):
    response = client.get("/api/overview")
    assert response.status_code == 200
    data = response.json()
    assert data["stats"]["agents"] == 8
    assert data["stats"]["objectives"] == 0
    assert data["stats"]["tasks"] == 0
    assert data["stats"]["pending_approvals"] == 0
    assert data["company"]["version"] == "0.5.0"
    assert data["task_status"]["completed"] == 0
    assert data["recent_activity"] == []
    assert data["pending_approvals"] == []


def test_settings_defaults_are_local_and_secret_free(client):
    response = client.get("/api/settings")
    assert response.status_code == 200
    settings = response.json()["settings"]
    assert settings["llm_provider"] == "ollama"
    assert settings["model"] == "qwen3.5:4b"
    assert settings["ollama_url"].startswith("http://127.0.0.1")
    assert settings["planner_max_tasks"] == 6
    assert "api_key" not in settings
    assert "token" not in settings


def test_llm_status_uses_fake_provider(client):
    response = client.get("/api/llm/status")
    assert response.status_code == 200
    data = response.json()
    assert data["available"] is True
    assert data["model_available"] is True
    assert data["configured_model"] == "qwen3.5:4b"


def test_objective_validation_and_not_found(client):
    short = client.post("/api/objectives", json={"title": "x", "description": ""})
    assert short.status_code == 422

    extra = client.post(
        "/api/objectives",
        json={"title": "A valid objective", "description": "", "unexpected": True},
    )
    assert extra.status_code == 422

    missing = client.get("/api/objectives/does-not-exist")
    assert missing.status_code == 404

    missing_plan = client.post("/api/objectives/does-not-exist/plan", json={"use_ai": True})
    assert missing_plan.status_code == 404

    missing_report = client.post(
        "/api/objectives/does-not-exist/report", json={"use_ai": True}
    )
    assert missing_report.status_code == 404


def test_task_validation_and_automatic_external_gate(client):
    unknown_agent = client.post(
        "/api/tasks",
        json={
            "title": "Valid task title",
            "description": "A brief",
            "agent_id": "not-an-agent",
        },
    )
    assert unknown_agent.status_code == 422

    bad_agent_shape = client.post(
        "/api/tasks",
        json={"title": "Valid task title", "description": "A brief", "agent_id": "Bad Agent"},
    )
    assert bad_agent_shape.status_code == 422

    response = client.post(
        "/api/tasks",
        json={
            "title": "Publish the launch announcement",
            "description": "Prepare and publish the post to the public blog.",
            "agent_id": "copywriter",
        },
    )
    assert response.status_code == 201
    task = response.json()
    assert task["status"] == "pending"
    assert task["approval_required"] is True
    assert task["approval_reason"]
    assert "publish" in task["approval_reason"].lower()

    missing_objective = client.post(
        "/api/tasks",
        json={
            "title": "Valid standalone task",
            "description": "A brief",
            "agent_id": "cto",
            "objective_id": "missing-objective",
        },
    )
    assert missing_objective.status_code == 422


def test_task_crud_and_cancel(client, make_task):
    task = make_task()
    listing = client.get("/api/tasks", params={"agent_id": "cto"})
    assert listing.status_code == 200
    assert listing.json()["total"] == 1

    updated = client.patch(
        f"/api/tasks/{task['id']}",
        json={"title": "Renamed technical approach", "priority": "high"},
    )
    assert updated.status_code == 200
    assert updated.json()["title"] == "Renamed technical approach"
    assert updated.json()["priority"] == "high"

    cancelled = client.post(f"/api/tasks/{task['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert client.post(f"/api/tasks/{task['id']}/execute").status_code == 409

    deleted = client.delete(f"/api/tasks/{task['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert client.get(f"/api/tasks/{task['id']}").status_code == 404


def test_activity_feed_records_operations_and_filters(client, make_objective):
    objective = make_objective()
    activity = client.get("/api/activity", params={"limit": 50})
    assert activity.status_code == 200
    payload = activity.json()
    assert payload["total"] >= 1
    assert payload["activities"][0]["type"] == "objective.created"
    assert payload["activities"][0]["objective_id"] == objective["id"]

    filtered = client.get("/api/activity", params={"type": "objective.created"})
    assert filtered.status_code == 200
    assert filtered.json()["total"] >= 1
    assert all(item["type"] == "objective.created" for item in filtered.json()["activities"])

    empty = client.get("/api/activity", params={"type": "task.completed"})
    assert empty.status_code == 200
    assert empty.json()["activities"] == []


def test_frontend_and_assets_are_served(client):
    index = client.get("/")
    assert index.status_code == 200
    assert "Agentics OS" in index.text
    assert "/static/js/app.js" in index.text
    assert "id=\"view\"" in index.text

    assert client.get("/favicon.svg").status_code == 200
    assert client.get("/api/docs").status_code == 200
    assert client.get("/api/openapi.json").status_code == 200

    frontend = Path(__file__).resolve().parent.parent / "frontend"
    for relative in (
        "js/app.js",
        "js/api.js",
        "js/views/overview.js",
        "js/views/ceo.js",
        "js/views/agents.js",
        "js/views/tasks.js",
        "js/views/approvals.js",
        "js/views/activity.js",
        "js/views/memory.js",
        "js/views/settings.js",
        "css/tokens.css",
        "css/components.css",
        "css/views.css",
    ):
        assert (frontend / relative).is_file(), f"missing frontend asset: {relative}"
        response = client.get(f"/static/{relative}")
        assert response.status_code == 200, relative


def test_security_headers_are_set(client):
    response = client.get("/api/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
