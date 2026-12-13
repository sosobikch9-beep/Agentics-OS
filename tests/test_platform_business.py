"""Phase D/F/H: business solution engine and business intelligence."""

from __future__ import annotations


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register_ok(client, *, email="owner@example.com", workspace_name="Business Co") -> dict:
    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": "Secret123", "name": "Owner", "workspace_name": workspace_name},
    )
    assert response.status_code == 201, response.text
    return response.json()


def create_assessment(client, headers, **overrides) -> dict:
    payload = {
        "company_name": "Acme Consulting",
        "industry": "consulting",
        "company_size": "11-50",
        "goals": ["generate more leads"],
        "tools": ["email", "sheets", "crm", "calendar", "docs"],
        "processes": ["sales calls", "delivery"],
        "pain_points": ["we have no leads and our pipeline is unclear"],
        "notes": "Manual follow-up across spreadsheets.",
    }
    payload.update(overrides)
    response = client.post("/api/business/assessments", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_business_empty_summary_is_honest(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])

    summary = client.get("/api/business/summary", headers=headers)
    assert summary.status_code == 200
    body = summary.json()
    assert body["assessments"] == 0
    assert body["problems"] == 0
    assert body["recommendations"] == 0
    assert body["problems_by_severity"] == {}
    assert body["recent_assessments"] == []

    intelligence = client.get("/api/business/intelligence", headers=headers).json()
    assert intelligence["jobs"]["total"] == 0
    assert intelligence["jobs"]["completion_rate"] is None
    assert intelligence["ai"]["runs"] == 0
    assert intelligence["ai"]["failure_rate"] is None
    assert intelligence["operational_cost_cents"] == 0

    snapshots = client.get("/api/business/snapshots", headers=headers)
    assert snapshots.status_code == 200
    assert snapshots.json()["snapshots"] == []


def test_business_full_discovery_diagnosis_architecture(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])

    categories = client.get("/api/business/categories", headers=headers)
    assert categories.status_code == 200
    assert len(categories.json()["categories"]) > 0
    keys = {item["key"] for item in categories.json()["categories"]}
    assert "lead_generation" in keys

    assessment = create_assessment(client, headers)
    assert assessment["company_name"] == "Acme Consulting"
    assert assessment["status"] == "draft"
    assert assessment["completeness"] >= 0

    diagnosed = client.post(f"/api/business/assessments/{assessment['id']}/diagnose", headers=headers)
    assert diagnosed.status_code == 200, diagnosed.text
    body = diagnosed.json()
    assert body["problem_count"] >= 1
    assert {p["category"] for p in body["problems"]} >= {"lead_generation"}
    for problem in body["problems"]:
        assert problem["evidence"]
        assert 0 < problem["confidence"] <= 1

    architected = client.post(f"/api/business/assessments/{assessment['id']}/architect", headers=headers)
    assert architected.status_code == 200, architected.text
    assert architected.json()["count"] >= 1

    detail = client.get(f"/api/business/assessments/{assessment['id']}", headers=headers)
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["status"] == "architected"
    assert len(detail_body["problems"]) >= 1
    assert len(detail_body["recommendations"]) >= 1
    for rec in detail_body["recommendations"]:
        assert rec["requires_approval"] is True
        assert rec["status"] == "proposed"

    summary = client.get("/api/business/summary", headers=headers).json()
    assert summary["assessments"] == 1
    assert summary["problems"] >= 1
    assert summary["recommendations"] >= 1

    # Update assessment recomputes completeness deterministically.
    updated = client.patch(
        f"/api/business/assessments/{assessment['id']}",
        headers=headers,
        json={"company_size": "51-200"},
    )
    assert updated.status_code == 200
    assert updated.json()["company_size"] == "51-200"


def test_business_no_evidence_produces_no_fabricated_problem(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    assessment = create_assessment(
        client,
        headers,
        goals=["improve quality"],
        tools=[],
        processes=[],
        pain_points=[],
        notes="",
    )
    diagnosed = client.post(f"/api/business/assessments/{assessment['id']}/diagnose", headers=headers)
    assert diagnosed.status_code == 200
    assert diagnosed.json()["problem_count"] == 0

    # Architect before diagnosis should conflict when no problems exist.
    architected = client.post(f"/api/business/assessments/{assessment['id']}/architect", headers=headers)
    assert architected.status_code == 409


def test_business_workspace_isolation(client):
    a = register_ok(client, email="a@example.com", workspace_name="A Biz")
    b = register_ok(client, email="b@example.com", workspace_name="B Biz")
    a_headers = bearer(a["token"])
    b_headers = bearer(b["token"])

    assessment = create_assessment(client, a_headers)

    listed_b = client.get("/api/business/assessments", headers=b_headers).json()["assessments"]
    assert listed_b == []

    denied = client.get(f"/api/business/assessments/{assessment['id']}", headers=b_headers)
    assert denied.status_code == 404

    diagnosed = client.post(f"/api/business/assessments/{assessment['id']}/diagnose", headers=b_headers)
    assert diagnosed.status_code == 404

    summary_b = client.get("/api/business/summary", headers=b_headers).json()
    assert summary_b["assessments"] == 0
