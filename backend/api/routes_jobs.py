"""Durable background queue, worker fleet and capacity API.

Additive endpoints over the SQLite-backed job queue. Jobs are always scoped to
the caller's workspace. Worker metadata is platform infrastructure and is only
visible to the workspace that registered it.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ..platform_models import CapacityPolicyUpsert, JobCreate, WorkerHeartbeat, WorkerRegister, WorkerStatus
from ..services import capacity, jobs, reliability, workers
from ..tenancy import get_workspace_id, require_permission
from .deps import get_db

router = APIRouter(tags=["jobs"])


def _handle(exc: Exception) -> HTTPException:
    if isinstance(exc, (jobs.JobNotFound, workers.WorkerNotFound)):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (jobs.JobConflict, workers.WorkerConflict)):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------


@router.get("/jobs")
def list_jobs(
    request: Request,
    status: str | None = Query(default=None, max_length=20),
    queue: str | None = Query(default=None, max_length=60),
    limit: int = Query(default=100, ge=1, le=300),
):
    workspace_id = require_permission(request, "platform.read")
    return {"jobs": jobs.list_jobs(get_db(request), workspace_id, status=status, queue=queue, limit=limit)}


@router.get("/jobs/stats")
def job_stats(request: Request):
    workspace_id = require_permission(request, "platform.read")
    return jobs.stats(get_db(request), workspace_id)


@router.get("/jobs/dead-letter")
def dead_letter(request: Request, limit: int = Query(default=100, ge=1, le=300)):
    workspace_id = require_permission(request, "platform.read")
    return {"jobs": jobs.dead_letter(get_db(request), workspace_id, limit=limit)}


@router.post("/jobs", status_code=201)
def enqueue(payload: JobCreate, request: Request):
    workspace_id = require_permission(request, "platform.write")
    try:
        return jobs.enqueue(get_db(request), workspace_id, **payload.model_dump())
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.get("/jobs/{job_id}")
def get_job(job_id: str, request: Request):
    workspace_id = require_permission(request, "platform.read")
    try:
        return jobs.get_job(get_db(request), workspace_id, job_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.get("/jobs/{job_id}/attempts")
def job_attempts(job_id: str, request: Request):
    workspace_id = require_permission(request, "platform.read")
    jobs.get_job(get_db(request), workspace_id, job_id)
    return {"attempts": jobs.attempts_for(get_db(request), workspace_id, job_id)}


@router.get("/jobs/{job_id}/events")
def job_events(job_id: str, request: Request, limit: int = Query(default=100, ge=1, le=300)):
    workspace_id = require_permission(request, "platform.read")
    jobs.get_job(get_db(request), workspace_id, job_id)
    return {"events": jobs.events_for(get_db(request), workspace_id, job_id, limit=limit)}


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, request: Request):
    workspace_id = require_permission(request, "platform.execute")
    try:
        return jobs.cancel(get_db(request), workspace_id, job_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: str, request: Request):
    workspace_id = require_permission(request, "platform.execute")
    try:
        return jobs.retry(get_db(request), workspace_id, job_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


# ---------------------------------------------------------------------------
# Workers
# ---------------------------------------------------------------------------


@router.get("/workers")
def list_workers(request: Request):
    workspace_id = require_permission(request, "platform.read")
    return workers.worker_summary(get_db(request), workspace_id)


@router.post("/workers", status_code=201)
def register_worker(payload: WorkerRegister, request: Request):
    workspace_id = require_permission(request, "platform.write")
    try:
        return workers.register_worker(
            get_db(request),
            **payload.model_dump(),
            registered_by_workspace_id=workspace_id,
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/workers/{worker_id}/heartbeat")
def worker_heartbeat(worker_id: str, payload: WorkerHeartbeat, request: Request):
    require_permission(request, "platform.execute")
    try:
        return workers.heartbeat_worker(
            get_db(request), worker_id, active_jobs=payload.active_jobs
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/workers/{worker_id}/status")
def worker_status(worker_id: str, payload: WorkerStatus, request: Request):
    require_permission(request, "platform.execute")
    try:
        return workers.set_worker_status(get_db(request), worker_id, payload.status)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.delete("/workers/{worker_id}")
def remove_worker(worker_id: str, request: Request):
    workspace_id = require_permission(request, "platform.write")
    try:
        return workers.remove_worker(get_db(request), worker_id, workspace_id=workspace_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


# ---------------------------------------------------------------------------
# Capacity
# ---------------------------------------------------------------------------


@router.get("/capacity/policies")
def list_policies(request: Request):
    workspace_id = require_permission(request, "platform.read")
    return {"policies": capacity.list_policies(get_db(request), workspace_id)}


@router.post("/capacity/policies")
def upsert_policy(payload: CapacityPolicyUpsert, request: Request):
    workspace_id = require_permission(request, "platform.write")
    try:
        return capacity.upsert_policy(get_db(request), workspace_id, **payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/capacity/evaluate")
def evaluate_capacity(request: Request):
    workspace_id = require_permission(request, "platform.execute")
    return capacity.evaluate(get_db(request), workspace_id)


@router.get("/capacity/events")
def capacity_events(request: Request, limit: int = Query(default=50, ge=1, le=300)):
    workspace_id = require_permission(request, "platform.read")
    return {"events": capacity.scaling_events(get_db(request), workspace_id, limit=limit)}


@router.get("/capacity/summary")
def capacity_summary(request: Request):
    workspace_id = require_permission(request, "platform.read")
    db = get_db(request)
    return {
        "jobs": jobs.stats(db, workspace_id),
        "workers": workers.worker_summary(db, workspace_id),
        "policies": capacity.list_policies(db, workspace_id),
        "recent_scaling": capacity.scaling_events(db, workspace_id, limit=10),
        "reliability": reliability.reliability_summary(db, workspace_id),
    }
