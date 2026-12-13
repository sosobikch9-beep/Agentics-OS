"""Phase 9: distributed workers, leases, crash recovery and duplicate safety.

These tests exercise the queue at the service/worker layer against a real
SQLite database. They deliberately use multiple threads (each opening its own
connection) to prove that concurrent claiming is atomic and that a reclaimed
lease cannot be completed by the worker that lost it.

The same code paths run unchanged against PostgreSQL in a real deployment; this
suite verifies the SQLite implementation that is available locally.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from backend.database import Database, fetch_all, fetch_one
from backend.services import jobs, workers
from backend.worker import Worker, register_handler


def _db(tmp_path) -> Database:
    db = Database(tmp_path / "queue.db")
    db.init()
    return db


def _expire_lease(db: Database, job_id: str) -> str:
    past = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat(timespec="seconds")
    with db.session() as conn:
        conn.execute("UPDATE jobs SET lease_expires_at = ? WHERE id = ?", (past, job_id))
    return past


def _status(db: Database, job_id: str) -> str:
    with db.session() as conn:
        row = fetch_one(conn, "SELECT status FROM jobs WHERE id = ?", (job_id,))
    assert row is not None
    return row["status"]


def test_concurrent_claiming_is_exactly_once(tmp_path):
    db = _db(tmp_path)
    enqueued = [
        jobs.enqueue(db, "default", job_type="phase9.concurrent", payload={"n": n})["id"]
        for n in range(30)
    ]
    worker_ids = [
        workers.register_worker(db, name=f"claimer-{n}", concurrency_limit=1)["id"]
        for n in range(6)
    ]

    barrier = threading.Barrier(len(worker_ids))
    claimed: list[str] = []
    lock = threading.Lock()

    def drain(worker_id: str) -> None:
        barrier.wait()
        while True:
            job = jobs.claim_next(db, worker_id)
            if job is None:
                return
            with lock:
                claimed.append(job["id"])

    with ThreadPoolExecutor(max_workers=len(worker_ids)) as pool:
        list(pool.map(drain, worker_ids))

    assert len(claimed) == len(enqueued)
    assert len(set(claimed)) == len(enqueued)
    assert set(claimed) == set(enqueued)

    # Every job advanced to "claimed" exactly once with exactly one attempt row.
    with db.session() as conn:
        statuses = fetch_all(conn, "SELECT status, COUNT(*) AS c FROM jobs GROUP BY status")
        attempts = fetch_all(conn, "SELECT job_id, COUNT(*) AS c FROM job_attempts GROUP BY job_id")
    assert statuses == [{"status": "claimed", "c": len(enqueued)}]
    assert all(row["c"] == 1 for row in attempts)


def test_expired_lease_is_reclaimed_by_another_worker(tmp_path):
    db = _db(tmp_path)
    job = jobs.enqueue(db, "default", job_type="phase9.reclaim")
    first = workers.register_worker(db, name="worker-a")
    second = workers.register_worker(db, name="worker-b")

    claimed = jobs.claim_next(db, first["id"], lease_seconds=30)
    assert claimed is not None and claimed["locked_by"] == first["id"]

    _expire_lease(db, job["id"])

    reclaimed = jobs.claim_next(db, second["id"], lease_seconds=30)
    assert reclaimed is not None
    assert reclaimed["id"] == job["id"]
    assert reclaimed["locked_by"] == second["id"]
    assert reclaimed["attempts"] == 2

    events = [event["event_type"] for event in jobs.events_for(db, "default", job["id"])]
    assert "lease_expired" in events
    assert events.count("claimed") == 2


def test_worker_that_lost_its_lease_cannot_complete(tmp_path):
    db = _db(tmp_path)
    job = jobs.enqueue(db, "default", job_type="phase9.stale")
    stale = workers.register_worker(db, name="stale-worker")
    active = workers.register_worker(db, name="active-worker")

    assert jobs.claim_next(db, stale["id"], lease_seconds=30) is not None
    _expire_lease(db, job["id"])
    assert jobs.claim_next(db, active["id"], lease_seconds=30) is not None
    assert jobs.mark_running(db, active["id"], job["id"]) is True

    # The stale worker can neither advance nor complete the reclaimed job.
    assert jobs.mark_running(db, stale["id"], job["id"]) is False
    with pytest.raises(jobs.JobConflict):
        jobs.complete(db, stale["id"], job["id"], result={"stale": True})

    finished = jobs.complete(db, active["id"], job["id"], result={"ok": True})
    assert finished["status"] == "succeeded"


def test_heartbeat_extends_the_lease(tmp_path):
    db = _db(tmp_path)
    job = jobs.enqueue(db, "default", job_type="phase9.heartbeat")
    worker = workers.register_worker(db, name="heartbeat-worker")
    claimed = jobs.claim_next(db, worker["id"], lease_seconds=30)
    assert claimed is not None

    with db.session() as conn:
        before = fetch_one(conn, "SELECT lease_expires_at FROM jobs WHERE id = ?", (job["id"],))
    assert jobs.heartbeat(db, worker["id"], job["id"], lease_seconds=180) is True
    with db.session() as conn:
        after = fetch_one(conn, "SELECT lease_expires_at FROM jobs WHERE id = ?", (job["id"],))

    before_at = datetime.fromisoformat(before["lease_expires_at"])
    after_at = datetime.fromisoformat(after["lease_expires_at"])
    assert after_at > before_at

    # A different worker cannot renew someone else's lease.
    other = workers.register_worker(db, name="other-worker")
    assert jobs.heartbeat(db, other["id"], job["id"], lease_seconds=180) is False


def test_claim_is_scoped_to_one_workspace(tmp_path):
    db = _db(tmp_path)
    alpha = jobs.enqueue(db, "tenant-alpha", job_type="phase9.scoped")
    beta = jobs.enqueue(db, "tenant-beta", job_type="phase9.scoped")
    worker = workers.register_worker(db, name="scoped-worker")

    first = jobs.claim_next(db, worker["id"], workspace_id="tenant-alpha")
    assert first is not None and first["id"] == alpha["id"]
    assert jobs.claim_next(db, worker["id"], workspace_id="tenant-alpha") is None

    second = jobs.claim_next(db, worker["id"], workspace_id="tenant-beta")
    assert second is not None and second["id"] == beta["id"]


def test_retryable_failures_back_off_then_dead_letter(tmp_path):
    db = _db(tmp_path)
    job = jobs.enqueue(
        db,
        "default",
        job_type="phase9.retry",
        max_attempts=2,
        backoff_seconds=0,
    )
    worker = workers.register_worker(db, name="retry-worker")

    first = jobs.claim_next(db, worker["id"])
    assert first is not None
    jobs.mark_running(db, worker["id"], job["id"])
    retried = jobs.fail(db, worker["id"], job["id"], error="boom", error_class="timeout")
    assert retried["status"] == "pending"

    second = jobs.claim_next(db, worker["id"])
    assert second is not None and second["attempts"] == 2
    jobs.mark_running(db, worker["id"], job["id"])
    dead = jobs.fail(db, worker["id"], job["id"], error="boom again", error_class="timeout")
    assert dead["status"] == "dead"
    assert jobs.claim_next(db, worker["id"]) is None


def test_crashed_worker_job_is_recovered_and_processed(tmp_path):
    db = _db(tmp_path)
    job = jobs.enqueue(db, "default", job_type="phase9.crash")
    crashed = workers.register_worker(db, name="crashed-worker")
    assert jobs.claim_next(db, crashed["id"], lease_seconds=10) is not None
    # Simulate a hard crash: the process disappears without releasing the lease.
    _expire_lease(db, job["id"])

    handled: list[str] = []

    def handler(payload, context):  # noqa: ANN001
        handled.append(context["worker_id"])
        return {"recovered": True}

    register_handler("phase9.crash", handler)
    recovery = Worker(db, name="recovery-worker", lease_seconds=30, poll_seconds=0.05, max_jobs=1)
    processed = recovery.run()

    assert processed == 1
    assert len(handled) == 1
    assert handled[0] == recovery.worker_id
    assert _status(db, job["id"]) == "succeeded"
    with db.session() as conn:
        recovered = fetch_one(conn, "SELECT attempts, result_json FROM jobs WHERE id = ?", (job["id"],))
    assert recovered["attempts"] == 2
    assert "recovered" in recovered["result_json"]


def test_two_workers_drain_queue_without_duplicate_execution(tmp_path):
    db = _db(tmp_path)
    total = 12
    job_ids = {
        jobs.enqueue(db, "default", job_type="phase9.drain", payload={"n": n})["id"]
        for n in range(total)
    }

    executed: list[tuple[str, str]] = []
    lock = threading.Lock()

    def handler(payload, context):  # noqa: ANN001
        with lock:
            executed.append((context["worker_id"], str(payload.get("n"))))
        return {"worker": context["worker_id"]}

    register_handler("phase9.drain", handler)

    first = Worker(db, name="drain-1", poll_seconds=0.02, lease_seconds=30)
    second = Worker(db, name="drain-2", poll_seconds=0.02, lease_seconds=30)
    for worker in (first, second):
        worker.register()

    threads = [threading.Thread(target=worker.run, daemon=True) for worker in (first, second)]
    for thread in threads:
        thread.start()

    deadline = time.time() + 20
    while time.time() < deadline:
        with db.session() as conn:
            done = fetch_one(
                conn,
                "SELECT COUNT(*) AS c FROM jobs WHERE job_type = 'phase9.drain' AND status = 'succeeded'",
            )
        if int(done["c"]) >= total:
            break
        time.sleep(0.05)

    for worker in (first, second):
        worker.stop_event.set()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive()

    with db.session() as conn:
        succeeded = fetch_all(
            conn,
            "SELECT id FROM jobs WHERE job_type = 'phase9.drain' AND status = 'succeeded'",
        )
        attempts = fetch_all(
            conn,
            "SELECT job_id, COUNT(*) AS c FROM job_attempts GROUP BY job_id",
        )

    assert len(succeeded) == total
    assert {row["id"] for row in succeeded} == job_ids
    assert len(executed) == total
    assert len({number for _, number in executed}) == total
    # Both processes did real work, and no job was attempted twice.
    assert len({worker_id for worker_id, _ in executed}) == 2
    assert all(row["c"] == 1 for row in attempts)
