"""CEO planning: AI path, deterministic fallback, and conflict handling."""

from __future__ import annotations

from backend.services.llm import LLMError


def test_ai_plan_creates_pending_tasks_without_executing(client, fake_llm, make_objective, plan_objective):
    objective = make_objective("Launch a local newsletter", "Build a small pilot for operators.")
    result = plan_objective(objective["id"], use_ai=True)

    assert result["plan_mode"] == "ai"
    assert result["warning"] is None
    assert result["objective"]["status"] == "planned"
    assert result["objective"]["plan_mode"] == "ai"
    assert len(result["tasks"]) == 2
    assert {task["agent_id"] for task in result["tasks"]} == {"cto", "cfo"}
    assert all(task["status"] == "pending" for task in result["tasks"])
    assert all(task["output"] is None for task in result["tasks"])
    assert fake_llm.calls and fake_llm.calls[0]["json_mode"] is True

    detail = client.get(f"/api/objectives/{objective['id']}").json()
    assert detail["status"] == "planned"
    assert detail["plan_mode"] == "ai"
    assert len(detail["tasks"]) == 2
    assert detail["report"] is None
    assert all(task["status"] == "pending" for task in detail["tasks"])

    activity = client.get("/api/activity", params={"type": "objective.planned"}).json()
    assert activity["total"] == 1
    assert "No tasks have been executed" in activity["activities"][0]["message"]


def test_planning_falls_back_when_model_is_unavailable(client, fake_llm, make_objective, plan_objective):
    fake_llm.plan_error = LLMError("Cannot reach Ollama.")
    objective = make_objective("Improve onboarding", "Reduce friction for new users.")
    result = plan_objective(objective["id"], use_ai=True)

    assert result["plan_mode"] == "heuristic"
    assert result["warning"]
    assert "deterministic fallback" in result["warning"].lower()
    assert result["tasks"]
    assert all(task["status"] == "pending" for task in result["tasks"])
    assert "Deterministic fallback" in result["objective"]["plan_summary"]
    assert "no task has been executed" in result["objective"]["plan_summary"].lower()


def test_invalid_model_json_falls_back_transparently(client, fake_llm, make_objective, plan_objective):
    fake_llm.plan_raw = "this is not valid json"
    objective = make_objective("Research the market", "Map competitors and unknowns.")
    result = plan_objective(objective["id"], use_ai=True)

    assert result["plan_mode"] == "heuristic"
    assert "invalid" in result["warning"].lower() or "json" in result["warning"].lower()
    assert len(result["tasks"]) >= 1
    assert all(task["status"] == "pending" for task in result["tasks"])


def test_planning_can_be_forced_to_skip_ai(client, fake_llm, make_objective, plan_objective):
    objective = make_objective("Design a support workflow")
    result = plan_objective(objective["id"], use_ai=False)

    assert result["plan_mode"] == "heuristic"
    assert result["warning"]
    assert "skipped" in result["warning"].lower()
    assert fake_llm.calls == []
    assert len(result["tasks"]) >= 1


def test_objective_cannot_be_planned_twice(client, make_objective, plan_objective):
    objective = make_objective()
    plan_objective(objective["id"])
    again = client.post(f"/api/objectives/{objective['id']}/plan", json={"use_ai": True})
    assert again.status_code == 409
    assert "already has tasks" in again.json()["detail"]


def test_planned_external_task_is_gated(client, fake_llm, make_objective, plan_objective):
    fake_llm.plan = {
        "summary": "Plan with an external action.",
        "tasks": [
            {
                "title": "Send the launch email to the waitlist",
                "description": "Draft and send the approved announcement email to the current waitlist.",
                "agent_id": "copywriter",
                "priority": "high",
                "approval_required": False,
            }
        ],
    }
    objective = make_objective("Announce the beta")
    result = plan_objective(objective["id"])

    assert result["plan_mode"] == "ai"
    task = result["tasks"][0]
    assert task["approval_required"] is True
    assert task["approval_reason"]
    assert "external action" in task["approval_reason"].lower()

    run = client.post(f"/api/tasks/{task['id']}/execute")
    assert run.status_code == 200
    body = run.json()
    assert body["task"]["status"] == "waiting_approval"
    assert body["approval"]["status"] == "pending"
    assert len(fake_llm.calls) == 1  # planning only; execution did not call the model


def test_heuristic_plan_stays_within_configured_limit(client, make_objective, plan_objective):
    client.put("/api/settings", json={"planner_max_tasks": 2})
    objective = make_objective("Launch a marketing campaign with a budget")
    result = plan_objective(objective["id"], use_ai=False)
    assert len(result["tasks"]) == 2
