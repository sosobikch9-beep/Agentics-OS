"""Phase H/E: outcome assurance, verification gate, reliability and BI."""

from __future__ import annotations


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register_ok(client, *, email="owner@example.com", workspace_name="Outcomes Co") -> dict:
    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": "Secret123", "name": "Owner", "workspace_name": workspace_name},
    )
    assert response.status_code == 201, response.text
    return response.json()


def create_outcome(client, headers, **overrides) -> dict:
    payload = {
        "title": "Deliver onboarding pack",
        "description": "Produce and review the onboarding pack.",
        "acceptance_criteria": ["Document exists", "Reviewed by owner"],
    }
    payload.update(overrides)
    response = client.post("/api/outcomes", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_outcome_verification_requires_all_checks(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])

    outcome = create_outcome(client, headers)
    assert outcome["status"] == "draft"
    assert len(outcome["checks"]) == 2
    assert all(c["status"] == "pending" for c in outcome["checks"])

    # Verification blocked while checks pending.
    blocked = client.post(f"/api/outcomes/{outcome['id']}/verify", headers=headers, json={})
    assert blocked.status_code == 409
    assert "required checks are not complete" in blocked.json()["detail"]

    # Pass first check only; still blocked.
    first = outcome["checks"][0]
    recorded = client.post(
        f"/api/outcomes/{outcome['id']}/checks/{first['id']}",
        headers=headers,
        json={"status": "pass", "evidence_ref": "doc://123"},
    )
    assert recorded.status_code == 200, recorded.text
    assert recorded.json()["status"] == "pass"

    still_blocked = client.post(f"/api/outcomes/{outcome['id']}/verify", headers=headers, json={})
    assert still_blocked.status_code == 409

    # Waive the second check: allowed for required checks by a human.
    second = outcome["checks"][1]
    waived = client.post(
        f"/api/outcomes/{outcome['id']}/checks/{second['id']}",
        headers=headers,
        json={"status": "waived", "evidence_ref": "owner-approved"},
    )
    assert waived.status_code == 200

    verified = client.post(
        f"/api/outcomes/{outcome['id']}/verify", headers=headers, json={"verified_by": "owner@example.com"}
    )
    assert verified.status_code == 200, verified.text
    body = verified.json()
    assert body["status"] == "verified"
    assert body["verified_by"] == "owner@example.com"
    assert body["verified_at"] is not None

    summary = client.get("/api/outcomes", headers=headers).json()
    assert summary["summary"]["total"] == 1
    assert summary["summary"]["verified"] == 1
    assert summary["summary"]["verification_rate"] == 1.0


def test_outcome_fail_and_bi_reflects_real_records(client):
    owner = register_ok(client, email="fail@example.com", workspace_name="Fail Co")
    headers = bearer(owner["token"])

    outcome = create_outcome(client, headers, title="Deliver report")
    failed = client.post(
        f"/api/outcomes/{outcome['id']}/fail", headers=headers, json={"note": "Customer rejected the draft."}
    )
    assert failed.status_code == 200
    assert failed.json()["status"] == "failed"
    assert failed.json()["description"] == "Customer rejected the draft."

    intelligence = client.get("/api/business/intelligence", headers=headers).json()
    assert intelligence["outcomes"]["total"] == 1
    assert intelligence["outcomes"]["failed"] == 1
    assert intelligence["outcomes"]["verified"] == 0
    assert intelligence["outcomes"]["verification_rate"] == 0.0


def test_outcome_verification_never_marks_service_order_delivered(client):
    owner = register_ok(client, email="order@example.com", workspace_name="Order Co")
    headers = bearer(owner["token"])

    order = client.post(
        "/api/execution/service-orders",
        headers=headers,
        json={
            "customer_name": "Customer",
            "title": "Onboarding delivery",
            "service_type": "onboarding",
            "requirements": "Deliver onboarding pack",
        },
    )
    assert order.status_code == 201, order.text
    order_id = order.json()["id"]
    original_status = order.json()["status"]

    outcome = create_outcome(client, headers, service_order_id=order_id)
    for check in outcome["checks"]:
        client.post(
            f"/api/outcomes/{outcome['id']}/checks/{check['id']}",
            headers=headers,
            json={"status": "pass", "evidence_ref": "evidence://1"},
        )
    verified = client.post(f"/api/outcomes/{outcome['id']}/verify", headers=headers, json={})
    assert verified.status_code == 200, verified.text
    assert verified.json()["status"] == "verified"
    assert verified.json()["service_order_id"] == order_id

    refreshed = client.get(f"/api/execution/service-orders/{order_id}", headers=headers)
    assert refreshed.status_code == 200
    # Outcome verification must not bypass the delivery gate.
    assert refreshed.json()["status"] == original_status
    assert refreshed.json().get("delivered_at") is None


def test_outcome_requires_at_least_one_check_and_isolation(client):
    a = register_ok(client, email="a@example.com", workspace_name="A Outcome")
    b = register_ok(client, email="b@example.com", workspace_name="B Outcome")
    a_headers = bearer(a["token"])
    b_headers = bearer(b["token"])

    empty = create_outcome(client, a_headers, title="No checks", acceptance_criteria=[])
    cannot = client.post(f"/api/outcomes/{empty['id']}/verify", headers=a_headers, json={})
    assert cannot.status_code == 409
    assert "no acceptance checks" in cannot.json()["detail"]

    # Add a check then verify.
    added = client.post(
        f"/api/outcomes/{empty['id']}/checks",
        headers=a_headers,
        json={"criterion": "Owner sign-off", "required": True},
    )
    assert added.status_code == 201, added.text
    client.post(
        f"/api/outcomes/{empty['id']}/checks/{added.json()['id']}",
        headers=a_headers,
        json={"status": "pass"},
    )
    assert client.post(f"/api/outcomes/{empty['id']}/verify", headers=a_headers, json={}).status_code == 200

    # B cannot see or verify A's outcome.
    listed_b = client.get("/api/outcomes", headers=b_headers).json()
    assert listed_b["summary"]["total"] == 0
    assert client.get(f"/api/outcomes/{empty['id']}", headers=b_headers).status_code == 404
    assert client.post(f"/api/outcomes/{empty['id']}/verify", headers=b_headers, json={}).status_code == 404


def test_reliability_summary_counts_real_failures(client):
    owner = register_ok(client, email="rel@example.com", workspace_name="Rel Co")
    headers = bearer(owner["token"])
    db = client.app.state.db
    ws = owner["workspace_id"]

    from backend.services import jobs, workers

    # One dead job.
    worker = workers.register_worker(db, name="rel-worker")
    job = jobs.enqueue(db, ws, job_type="boom", payload={})
    claimed = jobs.claim_next(db, worker["id"], workspace_id=ws)
    jobs.mark_running(db, worker["id"], claimed["id"])
    jobs.fail(db, worker["id"], claimed["id"], error="bad", error_class="invalid_request", retryable=False)

    # One failed outcome.
    outcome = create_outcome(client, headers, title="Doomed outcome")
    client.post(f"/api/outcomes/{outcome['id']}/fail", headers=headers, json={"note": "no"})

    summary = client.get("/api/reliability/summary", headers=headers)
    assert summary.status_code == 200
    body = summary.json()
    assert body["dead_jobs"] == 1
    assert body["failed_outcomes"] == 1
    assert body["ai_runs"] == 0
    assert body["ai_failure_rate"] == 0.0
    assert any(item["source"] == "job" for item in body["recent_failures"])
