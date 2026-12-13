"""Task execution honesty and the human approval gate."""

from __future__ import annotations

from backend.services.llm import LLMError


def test_successful_execution_stores_output_and_memory(client, make_task):
    task = make_task()
    response = client.post(f"/api/tasks/{task['id']}/execute")
    assert response.status_code == 200
    data = response.json()
    assert data["task"]["status"] == "completed"
    assert data["task"]["output"].strip()
    assert data["task"]["completed_at"]
    assert data["task"]["error"] is None

    detail = client.get(f"/api/tasks/{task['id']}").json()
    assert detail["status"] == "completed"
    assert "Deliverable" in detail["output"]

    memories = client.get("/api/memory", params={"category": "task_output"}).json()
    assert memories["total"] == 1
    assert memories["memories"][0]["source"] == f"task:{task['id']}"
    assert "Deliverable" in memories["memories"][0]["content"]

    again = client.post(f"/api/tasks/{task['id']}/execute")
    assert again.status_code == 409
    assert "already completed" in again.json()["detail"].lower()


def test_empty_model_response_marks_task_failed(client, fake_llm, make_task):
    fake_llm.output = "   \n"
    task = make_task()
    response = client.post(f"/api/tasks/{task['id']}/execute")
    assert response.status_code == 200
    data = response.json()
    assert data["task"]["status"] == "failed"
    assert data["task"]["output"] is None
    assert "empty response" in data["task"]["error"].lower()

    memories = client.get("/api/memory", params={"category": "task_output"}).json()
    assert memories["total"] == 0


def test_model_error_marks_task_failed_with_real_error(client, fake_llm, make_task):
    fake_llm.chat_error = LLMError("Cannot reach Ollama at http://127.0.0.1:11434.")
    task = make_task()
    response = client.post(f"/api/tasks/{task['id']}/execute")
    assert response.status_code == 200
    data = response.json()
    assert data["task"]["status"] == "failed"
    assert "Cannot reach Ollama" in data["task"]["error"]
    assert data["task"]["output"] is None


def test_disabled_provider_fails_honestly(client, app, fake_llm, make_task):
    app.state.llm_override = None
    saved = client.put("/api/settings", json={"llm_provider": "disabled"})
    assert saved.status_code == 200

    task = make_task()
    response = client.post(f"/api/tasks/{task['id']}/execute")
    assert response.status_code == 200
    data = response.json()
    assert data["task"]["status"] == "failed"
    assert "disabled" in data["task"]["error"].lower()
    assert fake_llm.calls == []


def test_external_task_waits_for_approval_and_does_not_call_model(client, fake_llm, make_task):
    task = make_task(
        title="Publish the pricing announcement",
        description="Publish the approved pricing page to the public site.",
        agent_id="copywriter",
    )
    assert task["approval_required"] is True

    first = client.post(f"/api/tasks/{task['id']}/execute")
    assert first.status_code == 200
    data = first.json()
    assert data["task"]["status"] == "waiting_approval"
    assert data["approval"]["status"] == "pending"
    assert fake_llm.calls == []

    approvals = client.get("/api/approvals", params={"status": "pending"}).json()
    assert approvals["total"] == 1
    approval = approvals["approvals"][0]
    assert approval["task_id"] == task["id"]
    assert approval["task_title"] == task["title"]
    assert approval["agent_id"] == "copywriter"

    second = client.post(f"/api/tasks/{task['id']}/execute")
    assert second.status_code == 200
    assert second.json()["task"]["status"] == "waiting_approval"
    assert client.get("/api/approvals", params={"status": "pending"}).json()["total"] == 1
    assert fake_llm.calls == []


def test_approved_task_unlocks_and_can_execute(client, fake_llm, make_task):
    task = make_task(
        title="Send the customer outreach email",
        description="Draft and send an outreach email to the approved contact list.",
        agent_id="cro",
    )
    waiting = client.post(f"/api/tasks/{task['id']}/execute").json()
    approval_id = waiting["approval"]["id"]
    assert waiting["task"]["status"] == "waiting_approval"

    decision = client.post(
        f"/api/approvals/{approval_id}/decision",
        json={"decision": "approved", "note": "Approved for the draft list only."},
    )
    assert decision.status_code == 200
    decided = decision.json()
    assert decided["status"] == "approved"
    assert decided["decided_by"] == "human"
    assert decided["task_status"] == "pending"

    run = client.post(f"/api/tasks/{task['id']}/execute")
    assert run.status_code == 200
    assert run.json()["task"]["status"] == "completed"
    assert len(fake_llm.calls) == 1

    repeat = client.post(
        f"/api/approvals/{approval_id}/decision",
        json={"decision": "approved", "note": "again"},
    )
    assert repeat.status_code == 409


def test_rejected_approval_cancels_task(client, fake_llm, make_task):
    task = make_task(
        title="Deploy the production release",
        description="Deploy the new build to production.",
        agent_id="cto",
    )
    waiting = client.post(f"/api/tasks/{task['id']}/execute").json()
    approval_id = waiting["approval"]["id"]

    decision = client.post(
        f"/api/approvals/{approval_id}/decision",
        json={"decision": "rejected", "note": "Not approved for production."},
    )
    assert decision.status_code == 200
    decided = decision.json()
    assert decided["status"] == "rejected"
    assert decided["task_status"] == "cancelled"
    assert "rejected" in (decided["decision_note"] or "").lower() or decided["decision_note"]

    detail = client.get(f"/api/tasks/{task['id']}").json()
    assert detail["status"] == "cancelled"
    assert "rejected" in detail["error"].lower()

    run = client.post(f"/api/tasks/{task['id']}/execute")
    assert run.status_code == 409
    assert fake_llm.calls == []


def test_approval_validation_and_not_found(client):
    missing = client.post(
        "/api/approvals/does-not-exist/decision",
        json={"decision": "approved", "note": ""},
    )
    assert missing.status_code == 404

    invalid = client.post("/api/approvals/anything/decision", json={"decision": "maybe"})
    assert invalid.status_code == 422


def test_overview_and_agent_stats_reflect_real_records(client, make_task):
    task = make_task()
    client.post(f"/api/tasks/{task['id']}/execute")

    overview = client.get("/api/overview").json()
    assert overview["stats"]["tasks"] == 1
    assert overview["stats"]["completed_tasks"] == 1
    assert overview["stats"]["memories"] == 1
    assert overview["task_status"]["completed"] == 1

    cto = client.get("/api/agents/cto").json()
    assert cto["stats"]["total"] == 1
    assert cto["stats"]["completed"] == 1
    assert cto["recent_tasks"][0]["id"] == task["id"]
