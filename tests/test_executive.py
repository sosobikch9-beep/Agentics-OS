"""Executive-team orchestration, project, permission and isolation tests."""

from __future__ import annotations

from backend.agents.department_registry import agent_can
from backend.database import fetch_one, utc_now
from backend.services.llm import LLMError
from backend.tenancy import new_id


EXTERNAL_PLAN = {
    "summary": "A review-gated outreach draft plan.",
    "tasks": [
        {
            "title": "Prepare a review-ready outreach draft",
            "description": "Write a short draft email for human review. Do not send it.",
            "agent_id": "cro",
            "priority": "high",
            "approval_required": True,
        }
    ],
}


def _make_objective(client, title="Launch a local newsletter", description=""):
    response = client.post(
        "/api/objectives",
        json={"title": title, "description": description},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _orchestrate(client, objective_id, use_ai=True):
    response = client.post(
        f"/api/objectives/{objective_id}/orchestrate",
        json={"use_ai": use_ai},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _insert_other_workspace_project(client, workspace_id="other"):
    db = client.app.state.db
    project_id = new_id()
    now = utc_now()
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO projects
                (id, workspace_id, title, description, status, owner_agent_id, created_at, updated_at)
            VALUES (?, ?, 'Other tenant project', '', 'new', 'ceo', ?, ?)
            """,
            (project_id, workspace_id, now, now),
        )
    return project_id


def test_departments_are_seeded_with_powers_and_agents(client):
    response = client.get("/api/departments")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["total"] == 6
    ids = {item["id"] for item in data["departments"]}
    assert ids == {"technology", "operations", "finance", "marketing", "sales", "research"}

    technology = next(item for item in data["departments"] if item["id"] == "technology")
    assert technology["head_agent_id"] == "cto"
    assert "cto" in technology["agents"]
    assert "execute_local" in technology["powers"]
    assert technology["instructions"]
    assert technology["agent_details"][0]["id"] == "cto"
    assert "report" in technology["permissions"]


def test_orchestration_assigns_tasks_to_departments_and_messages(client, fake_llm):
    objective = _make_objective(client)
    result = _orchestrate(client, objective["id"])

    assert result["project"]["status"] == "delegated"
    assert len(result["tasks"]) == 2
    departments = {task["agent_id"]: task["department_id"] for task in result["tasks"]}
    assert departments == {"cto": "technology", "cfo": "finance"}
    assert len(result["messages"]) == 2
    assert {message["to_department_id"] for message in result["messages"]} == {
        "technology",
        "finance",
    }
    assert all("none are claimed as executed" in message["body"] for message in result["messages"])

    detail = client.get(f"/api/projects/{result['project']['id']}")
    assert detail.status_code == 200, detail.text
    project = detail.json()
    assert len(project["tasks"]) == 2
    assert len(project["messages"]) == 2
    assert project["reports"] == []

    fake_calls = [call for call in fake_llm.calls if call["json_mode"]]
    assert len(fake_calls) == 1


def test_project_crud_and_status_update(client):
    created = client.post(
        "/api/projects",
        json={"title": "Quarterly operations review", "description": "Internal planning."},
    )
    assert created.status_code == 201, created.text
    project = created.json()
    assert project["status"] == "new"

    listing = client.get("/api/projects")
    assert listing.status_code == 200
    assert any(item["id"] == project["id"] for item in listing.json()["projects"])

    updated = client.patch(
        f"/api/projects/{project['id']}",
        json={"status": "cancelled"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "cancelled"


def test_department_history_performance_and_detail(client):
    objective = _make_objective(client)
    orchestrated = _orchestrate(client, objective["id"])

    detail = client.get("/api/departments/technology")
    assert detail.status_code == 200, detail.text
    data = detail.json()
    assert data["department"]["id"] == "technology"
    assert len(data["tasks"]) == 1
    assert data["tasks"][0]["department_id"] == "technology"
    assert data["performance"]["total_tasks"] == 1
    assert data["performance"]["pending"] == 1
    assert data["performance"]["completion_rate"] == 0.0

    tasks = client.get("/api/departments/finance/tasks")
    assert tasks.status_code == 200
    assert len(tasks.json()["tasks"]) == 1
    assert tasks.json()["tasks"][0]["agent_id"] == "cfo"

    assert orchestrated["project"]["id"]


def test_run_and_review_store_reports_without_fabrication(client, fake_llm):
    objective = _make_objective(client)
    orchestrated = _orchestrate(client, objective["id"])
    project_id = orchestrated["project"]["id"]

    run = client.post(f"/api/projects/{project_id}/run")
    assert run.status_code == 200, run.text
    run_data = run.json()
    assert run_data["counts"]["completed"] == 2
    assert run_data["project"]["status"] == "review"
    assert all(task["status"] == "completed" for task in run_data["project"]["tasks"])
    assert all(task["output"] for task in run_data["project"]["tasks"])

    review = client.post(f"/api/projects/{project_id}/review", json={"use_ai": True})
    assert review.status_code == 200, review.text
    data = review.json()
    assert data["project"]["status"] == "reviewed"
    assert len(data["department_reports"]) == 2
    assert data["final_report"]
    assert "Deliverable" in data["final_report"]
    assert all("completed" in report["metrics"] for report in data["department_reports"])

    detail = client.get(f"/api/projects/{project_id}").json()
    assert detail["final_report"] == data["final_report"]
    assert len(detail["reports"]) == 2
    report_messages = [m for m in detail["messages"] if m["subject"].startswith("Department report:")]
    assert len(report_messages) == 2
    assert all(m["to_agent_id"] == "ceo" for m in report_messages)


def test_external_task_waits_for_human_approval_then_runs(client, fake_llm):
    fake_llm.plan = EXTERNAL_PLAN
    objective = _make_objective(client, title="Start a review-gated sales outreach")
    orchestrated = _orchestrate(client, objective["id"])
    project_id = orchestrated["project"]["id"]
    assert orchestrated["tasks"][0]["department_id"] == "sales"

    blocked = client.post(f"/api/projects/{project_id}/run")
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["counts"]["waiting_approval"] == 1
    assert blocked.json()["counts"]["completed"] == 0
    assert blocked.json()["project"]["status"] == "awaiting_approval"

    approvals = client.get("/api/approvals?status=pending").json()["approvals"]
    assert len(approvals) == 1
    approval_id = approvals[0]["id"]

    decided = client.post(
        f"/api/approvals/{approval_id}/decision",
        json={"decision": "approved", "note": "Approved for draft preparation only."},
    )
    assert decided.status_code == 200, decided.text

    rerun = client.post(f"/api/projects/{project_id}/run")
    assert rerun.status_code == 200, rerun.text
    assert rerun.json()["counts"]["completed"] == 1
    assert rerun.json()["project"]["tasks"][0]["status"] == "completed"


def test_provider_failure_produces_honest_failed_tasks_and_local_report(client, fake_llm):
    objective = _make_objective(client, title="Map a cautious operations workflow")
    orchestrated = _orchestrate(client, objective["id"], use_ai=False)
    project_id = orchestrated["project"]["id"]
    fake_llm.chat_error = LLMError("Ollama is not running")

    run = client.post(f"/api/projects/{project_id}/run")
    assert run.status_code == 200, run.text
    data = run.json()
    assert data["counts"]["failed"] == data["counts"]["total"]
    assert data["counts"]["completed"] == 0
    assert all(task["error"] for task in data["project"]["tasks"])

    review = client.post(f"/api/projects/{project_id}/review", json={"use_ai": True})
    assert review.status_code == 200, review.text
    assert review.json()["report_mode"] == "local"
    assert "No completed deliverables exist yet" in review.json()["final_report"]


def test_permissions_are_enforced_for_messages(client):
    db = client.app.state.db
    now = utc_now()
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO agents
                (id, name, title, description, system_prompt, responsibilities,
                 status, color, sort_order, created_at, updated_at)
            VALUES ('intern', 'Intern', 'Intern', 'Temporary test agent', '', '[]',
                    'active', '#000000', 99, ?, ?)
            """,
            (now, now),
        )
        assert agent_can(conn, "cto", "execute_local") is True
        assert agent_can(conn, "cfo", "execute_local") is False

    denied = client.post(
        "/api/messages",
        json={
            "from_agent_id": "intern",
            "to_department_id": "sales",
            "subject": "Unauthorized note",
            "body": "This should be rejected.",
        },
    )
    assert denied.status_code == 403, denied.text

    allowed = client.post(
        "/api/messages",
        json={
            "from_agent_id": "cto",
            "to_department_id": "sales",
            "subject": "Technical handoff",
            "body": "Please review the technical constraints before outreach drafting.",
        },
    )
    assert allowed.status_code == 201, allowed.text
    message_id = allowed.json()["id"]

    read = client.post(f"/api/messages/{message_id}/read")
    assert read.status_code == 200, read.text
    assert read.json()["read_at"]


def test_workspace_isolation_for_projects_departments_and_messages(client):
    objective = _make_objective(client)
    orchestrated = _orchestrate(client, objective["id"])
    assert orchestrated["project"]["id"]

    other_project = _insert_other_workspace_project(client)
    assert client.get(f"/api/projects/{other_project}").status_code == 404
    assert client.post(f"/api/projects/{other_project}/run").status_code == 404
    assert client.post(f"/api/projects/{other_project}/review", json={"use_ai": False}).status_code == 404

    db = client.app.state.db
    with db.session() as conn:
        now = utc_now()
        conn.execute(
            """
            INSERT INTO tasks
                (id, workspace_id, objective_id, title, description, agent_id, status,
                 priority, approval_required, position, department_id, created_at, updated_at)
            VALUES (?, 'other', NULL, 'Other tenant task', '', 'cto', 'pending',
                    'medium', 0, 0, 'technology', ?, ?)
            """,
            (new_id(), now, now),
        )
    performance = client.get("/api/departments/technology/performance").json()
    assert performance["total_tasks"] == 1

    other_messages = client.get("/api/messages?project_id=" + other_project).json()["messages"]
    assert other_messages == []


def test_cross_workspace_objective_cannot_be_orchestrated(client):
    db = client.app.state.db
    objective_id = new_id()
    now = utc_now()
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO objectives (id, workspace_id, title, description, status, created_at, updated_at)
            VALUES (?, 'other', 'Other tenant objective', '', 'new', ?, ?)
            """,
            (objective_id, now, now),
        )
    response = client.post(
        f"/api/objectives/{objective_id}/orchestrate",
        json={"use_ai": False},
    )
    assert response.status_code == 404, response.text


def test_department_reports_endpoint_is_workspace_scoped(client):
    objective = _make_objective(client)
    orchestrated = _orchestrate(client, objective["id"])
    project_id = orchestrated["project"]["id"]
    client.post(f"/api/projects/{project_id}/run")
    client.post(f"/api/projects/{project_id}/review", json={"use_ai": False})

    reports = client.get("/api/departments/technology/reports")
    assert reports.status_code == 200
    assert len(reports.json()["reports"]) == 1
    assert reports.json()["reports"][0]["department_id"] == "technology"

    project_reports = client.get(f"/api/projects/{project_id}/reports")
    assert project_reports.status_code == 200
    assert len(project_reports.json()["reports"]) == 2


def test_missing_message_target_is_rejected(client):
    response = client.post(
        "/api/messages",
        json={"from_agent_id": "ceo", "subject": "No recipient", "body": "Hello."},
    )
    assert response.status_code == 422, response.text


def test_project_task_serializer_includes_department_id(client):
    objective = _make_objective(client)
    orchestrated = _orchestrate(client, objective["id"])
    tasks = client.get(
        f"/api/projects/{orchestrated['project']['id']}/tasks"
    ).json()["tasks"]
    assert tasks
    assert all(task["department_id"] for task in tasks)


def test_review_without_tasks_reports_no_completed_work(client):
    project = client.post(
        "/api/projects",
        json={"title": "Unplanned initiative", "description": "No objective yet."},
    ).json()
    response = client.post(f"/api/projects/{project['id']}/review", json={"use_ai": False})
    assert response.status_code == 409, response.text
