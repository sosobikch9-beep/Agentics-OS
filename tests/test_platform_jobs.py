"""Phase D/E: durable queue, workers, retries, dead-letter, capacity."""

from __future__ import annotations

from backend.database import fetch_one
from backend.services import jobs, workers, capacity


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register_ok(client, *, email="owner@example.com", password="Secret123", name="Owner", workspace_name="Jobs Co") -> dict:
    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": password, "name": name, "workspace_name": workspace_name},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_job_enqueue_claim_complete_and_stats(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    db = client.app.state.db
    ws = owner["workspace_id"]

    created = client.post(
        "/api/jobs",
        headers=headers,
        json={
            "job_type": "echo",
            "payload": {"message": "hello"},
            "queue": "default",
            "priority": 5,
            "max_attempts": 3,
            "idempotency_key": "idem-1",
        },
    )
    assert created.status_code == 201, created.text
    job = created.json()
    assert job["status"] == "pending"
    assert job["attempts"] == 0
    assert job["job_type"] == "echo"
    assert job["payload"]["message"] == "hello"

    # Idempotency returns existing record.
    again = client.post(
        "/api/jobs",
        headers=headers,
        json={"job_type": "echo", "payload": {"message": "hello"}, "idempotency_key": "idem-1"},
    )
    assert again.status_code == 201
    assert again.json()["id"] == job["id"]

    # Register worker and claim.
    worker = workers.register_worker(db, name="worker-1", kind="worker", concurrency_limit=2)
    assert worker["online"] is True

    claimed = jobs.claim_next(db, worker["id"], workspace_id=ws)
    assert claimed is not None
    assert claimed["id"] == job["id"]
    assert claimed["status"] == "claimed"
    assert claimed["attempts"] == 1
    assert claimed["locked_by"] == worker["id"]

    # Mark running then complete.
    assert jobs.mark_running(db, worker["id"], job["id"]) is True
    done = jobs.complete(db, worker["id"], job["id"], result={"ok": True, "echoed": "hello"})
    assert done["status"] == "succeeded"
    assert done["result"]["ok"] is True
    assert done["completed_at"] is not None

    # Stats reflect real state.
    stats = client.get("/api/jobs/stats", headers=headers)
    assert stats.status_code == 200
    body = stats.json()
    assert body["pending"] == 0
    assert body["succeeded"] == 1
    assert body["dead"] == 0
    assert body["queue_depth"] == 0
    assert body["counts"]["succeeded"] == 1
    assert body["workers_online"] >= 1

    # Attempts recorded.
    attempts = client.get(f"/api/jobs/{job['id']}/attempts", headers=headers)
    assert attempts.status_code == 200
    rows = attempts.json()["attempts"]
    assert len(rows) == 1
    assert rows[0]["status"] == "succeeded"
    assert rows[0]["attempt"] == 1

    # Events recorded.
    events = client.get(f"/api/jobs/{job['id']}/events", headers=headers)
    assert events.status_code == 200
    kinds = [e["event_type"] for e in events.json()["events"]]
    assert "enqueued" in kinds
    assert "claimed" in kinds
    assert "succeeded" in kinds


def test_job_retry_backoff_dead_letter_and_manual_retry(client):
    owner = register_ok(client, email="retry@example.com", workspace_name="Retry Co")
    headers = bearer(owner["token"])
    db = client.app.state.db
    ws = owner["workspace_id"]
    worker = workers.register_worker(db, name="retry-worker", kind="worker")

    # Non-retryable failure goes straight to dead letter.
    created = jobs.enqueue(db, ws, job_type="boom", payload={}, max_attempts=3)
    claimed = jobs.claim_next(db, worker["id"], workspace_id=ws)
    assert claimed is not None
    jobs.mark_running(db, worker["id"], claimed["id"])
    dead = jobs.fail(db, worker["id"], claimed["id"], error="bad input", error_class="invalid_request", retryable=False)
    assert dead["status"] == "dead"
    assert dead["last_error"] == "bad input"
    assert dead["error_class"] == "invalid_request"

    dl = client.get("/api/jobs/dead-letter", headers=headers)
    assert dl.status_code == 200
    assert any(item["id"] == claimed["id"] for item in dl.json()["jobs"])

    # Manual retry resets dead job.
    retried = client.post(f"/api/jobs/{claimed['id']}/retry", headers=headers)
    assert retried.status_code == 200
    assert retried.json()["status"] == "pending"
    assert retried.json()["attempts"] == 0
    assert retried.json()["last_error"] is None

    # Remove the retried job so the next claims target the flaky job only.
    jobs.cancel(db, ws, claimed["id"])

    # Retryable failure schedules backoff then exhausts to dead.
    job2 = jobs.enqueue(db, ws, job_type="flaky", payload={}, max_attempts=2, backoff_seconds=30)
    for i in range(2):
        claimed2 = jobs.claim_next(db, worker["id"], workspace_id=ws)
        assert claimed2 is not None
        jobs.mark_running(db, worker["id"], claimed2["id"])
        result = jobs.fail(db, worker["id"], claimed2["id"], error="timeout", error_class="timeout", retryable=True)
        if i == 0:
            assert result["status"] == "pending"
            assert result["run_after"] is not None
            # Force due now so we can claim again deterministically.
            with db.session() as conn:
                conn.execute("UPDATE jobs SET run_after = ? WHERE id = ?", ("2000-01-01T00:00:00+00:00", job2["id"]))
        else:
            assert result["status"] == "dead"
    final = jobs.get_job(db, ws, job2["id"])
    assert final["status"] == "dead"
    assert final["attempts"] == 2


def test_job_cancel_and_workspace_isolation(client):
    a = register_ok(client, email="a@example.com", workspace_name="A Jobs")
    b = register_ok(client, email="b@example.com", workspace_name="B Jobs")
    db = client.app.state.db

    job = jobs.enqueue(db, a["workspace_id"], job_type="echo", payload={"x": 1})
    # B cannot see/cancel A's job.
    missing = client.get(f"/api/jobs/{job['id']}", headers=bearer(b["token"]))
    assert missing.status_code == 404
    denied_cancel = client.post(f"/api/jobs/{job['id']}/cancel", headers=bearer(b["token"]))
    assert denied_cancel.status_code == 404

    listed_b = client.get("/api/jobs", headers=bearer(b["token"])).json()["jobs"]
    assert listed_b == []

    cancelled = client.post(f"/api/jobs/{job['id']}/cancel", headers=bearer(a["token"]))
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    # Cannot cancel again.
    again = client.post(f"/api/jobs/{job['id']}/cancel", headers=bearer(a["token"]))
    assert again.status_code == 409


def test_capacity_evaluate_records_recommendation(client):
    owner = register_ok(client, email="cap@example.com", workspace_name="Cap Co")
    headers = bearer(owner["token"])
    db = client.app.state.db
    ws = owner["workspace_id"]

    # Enqueue enough pending jobs to exceed threshold.
    for i in range(12):
        jobs.enqueue(db, ws, job_type="echo", payload={"i": i}, queue="default")

    result = client.post("/api/capacity/evaluate", headers=headers)
    assert result.status_code == 200, result.text
    body = result.json()
    rec = body["recommendation"]
    assert rec["action"] in ("scale_up", "hold")
    assert rec["executed"] is False
    assert rec["adapter"] == "none"
    assert "No infrastructure adapter" in rec["message"]
    assert body["observed"]["queue_depth"] >= 12

    events = client.get("/api/capacity/events", headers=headers)
    assert events.status_code == 200
    assert len(events.json()["events"]) >= 1
    latest = events.json()["events"][0]
    assert latest["executed"] is False
    assert latest["adapter"] == "none"


def test_worker_cli_register_and_once(client):
    # Run the worker in-process against the same database as the app.
    from backend.worker import Worker

    owner = register_ok(client, email="wcli@example.com", workspace_name="Worker Co")
    db = client.app.state.db
    ws = owner["workspace_id"]
    job = jobs.enqueue(db, ws, job_type="echo", payload={"ping": "pong"})

    worker = Worker(
        db,
        name="test-worker",
        kind="worker",
        queues=["default"],
        workspace_id=ws,
        once=True,
        poll_seconds=0.01,
        max_jobs=1,
    )
    worker.register()
    processed = worker.run()
    assert processed == 1

    refreshed = jobs.get_job(db, ws, job["id"])
    assert refreshed["status"] == "succeeded"
    assert refreshed["result"]["echo"]["ping"] == "pong"

    # Unknown job type is parked in dead-letter rather than silently dropped.
    unknown = jobs.enqueue(db, ws, job_type="mystery", payload={})
    worker2 = Worker(db, name="test-worker-2", queues=["default"], workspace_id=ws, once=True, poll_seconds=0.01)
    worker2.register()
    worker2.run()
    parked = jobs.get_job(db, ws, unknown["id"])
    assert parked["status"] == "dead"
    assert parked["error_class"] == "no_handler"
