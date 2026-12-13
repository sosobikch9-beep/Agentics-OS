"""Reports, company memory, and settings behavior."""

from __future__ import annotations

from backend.services.llm import LLMError


def test_ai_report_uses_stored_completed_output(client, fake_llm, make_objective, plan_objective):
    objective = make_objective()
    plan = plan_objective(objective["id"])
    completed = client.post(f"/api/tasks/{plan['tasks'][0]['id']}/execute").json()
    assert completed["task"]["status"] == "completed"

    response = client.post(
        f"/api/objectives/{objective['id']}/report",
        json={"use_ai": True},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["report_mode"] == "ai"
    assert data["objective"]["report"]
    assert data["objective"]["report_mode"] == "ai"
    assert data["objective"]["reviewed_at"]
    # One of two tasks is complete, so the objective is still active, not reviewed.
    assert data["objective"]["status"] == "active"


def test_local_report_reports_completed_and_failed_honestly(
    client, fake_llm, make_objective, plan_objective
):
    objective = make_objective()
    plan = plan_objective(objective["id"])
    first, second = plan["tasks"]

    ok = client.post(f"/api/tasks/{first['id']}/execute").json()
    assert ok["task"]["status"] == "completed"

    fake_llm.chat_error = LLMError("The local model went offline.")
    failed = client.post(f"/api/tasks/{second['id']}/execute").json()
    assert failed["task"]["status"] == "failed"

    response = client.post(
        f"/api/objectives/{objective['id']}/report",
        json={"use_ai": True},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["report_mode"] == "local"
    assert data["warning"]
    report = data["objective"]["report"]
    assert "1 of 2" in report
    assert "Not completed" in report
    assert "failed" in report.lower()
    assert "No completed deliverables exist yet" not in report
    assert data["objective"]["status"] == "active"


def test_report_with_no_completed_work_does_not_claim_success(
    client, make_objective, plan_objective
):
    objective = make_objective()
    plan_objective(objective["id"])

    response = client.post(
        f"/api/objectives/{objective['id']}/report",
        json={"use_ai": True},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["report_mode"] == "local"
    report = data["objective"]["report"]
    assert "No completed deliverables exist yet" in report
    assert "0 of 2" in report
    assert data["objective"]["status"] != "reviewed"
    assert data["warning"]

    activity = client.get(
        "/api/activity", params={"type": "objective.reported"}
    ).json()
    assert activity["total"] == 1
    assert "0 completed task(s), 0 failed" in activity["activities"][0]["message"]


def test_report_can_be_compiled_locally_when_ai_is_skipped(client, make_objective, plan_objective):
    objective = make_objective()
    plan = plan_objective(objective["id"])
    client.post(f"/api/tasks/{plan['tasks'][0]['id']}/execute")

    response = client.post(
        f"/api/objectives/{objective['id']}/report",
        json={"use_ai": False},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["report_mode"] == "local"
    assert "Generated locally from stored task records" in data["objective"]["report"]


def test_memory_create_search_filter_and_delete(client):
    created = client.post(
        "/api/memory",
        json={
            "title": "Brand voice",
            "content": "Write plainly. Avoid hype and never invent customer quotes.",
            "category": "brand",
            "source": "human note",
        },
    )
    assert created.status_code == 201
    memory = created.json()
    assert memory["title"] == "Brand voice"
    assert memory["category"] == "brand"
    assert memory["agent_name"] is None

    by_search = client.get("/api/memory", params={"q": "hype"}).json()
    assert by_search["total"] == 1
    assert by_search["memories"][0]["id"] == memory["id"]

    by_category = client.get("/api/memory", params={"category": "brand"}).json()
    assert by_category["total"] == 1

    missing_search = client.get("/api/memory", params={"q": "not-present"}).json()
    assert missing_search["total"] == 0

    invalid = client.post(
        "/api/memory",
        json={"title": "x", "content": "", "category": "a"},
    )
    assert invalid.status_code == 422

    unknown_agent = client.post(
        "/api/memory",
        json={
            "title": "Agent note",
            "content": "Some durable context.",
            "category": "general",
            "agent_id": "missing-agent",
        },
    )
    assert unknown_agent.status_code == 422

    deleted = client.delete(f"/api/memory/{memory['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert client.get("/api/memory", params={"q": "hype"}).json()["total"] == 0
    assert client.delete(f"/api/memory/{memory['id']}").status_code == 404


def test_settings_save_and_reflect_in_overview(client):
    response = client.put(
        "/api/settings",
        json={
            "company_name": "Northstar Labs",
            "model": "qwen3:4b",
            "temperature": 0.4,
            "max_tokens": 2048,
            "request_timeout": 180,
            "planner_max_tasks": 4,
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["message"] == "Settings saved."
    assert data["settings"]["company_name"] == "Northstar Labs"
    assert data["settings"]["model"] == "qwen3:4b"
    assert data["settings"]["temperature"] == 0.4
    assert data["settings"]["planner_max_tasks"] == 4

    overview = client.get("/api/overview").json()
    assert overview["company"]["name"] == "Northstar Labs"
    assert overview["company"]["model"] == "qwen3:4b"


def test_settings_validation(client):
    bad_url = client.put("/api/settings", json={"ollama_url": "not-a-url"})
    assert bad_url.status_code == 422

    extra = client.put("/api/settings", json={"secret_key": "abc"})
    assert extra.status_code == 422

    empty = client.put("/api/settings", json={})
    assert empty.status_code == 400

    out_of_range = client.put("/api/settings", json={"planner_max_tasks": 99})
    assert out_of_range.status_code == 422

    too_short_company = client.put("/api/settings", json={"company_name": ""})
    assert too_short_company.status_code == 422


def test_disabled_provider_status(client, app):
    app.state.llm_override = None
    response = client.put("/api/settings", json={"llm_provider": "disabled"})
    assert response.status_code == 200

    status = client.get("/api/llm/status").json()
    assert status["provider"] == "disabled"
    assert status["available"] is False
    assert "disabled" in status["message"].lower()


def test_settings_activity_is_logged(client):
    client.put("/api/settings", json={"company_name": "Audit Co"})
    activity = client.get("/api/activity", params={"type": "settings.updated"}).json()
    assert activity["total"] == 1
    assert activity["activities"][0]["type"] == "settings.updated"
