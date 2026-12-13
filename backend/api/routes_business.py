"""Business Solution Engine API (Phase D/F).

Additive endpoints over business assessments, diagnosis and solution
architecture. Every query is workspace-scoped and requires a business
permission. Recommendations are proposals only: they never provision a
workflow automatically.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ..platform_models import AssessmentCreate, AssessmentUpdate
from ..services import business_engine, business_intelligence
from ..tenancy import require_permission
from .deps import get_db

router = APIRouter(prefix="/business", tags=["business"])


def _handle(exc: Exception) -> HTTPException:
    if isinstance(exc, business_engine.AssessmentNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, business_engine.AssessmentConflict):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/categories")
def categories(request: Request):
    require_permission(request, "business.read")
    return {"categories": business_engine.categories()}


@router.get("/summary")
def summary(request: Request):
    workspace_id = require_permission(request, "business.read")
    return business_engine.summary(get_db(request), workspace_id)


@router.get("/assessments")
def list_assessments(
    request: Request,
    limit: int = Query(default=100, ge=1, le=300),
):
    workspace_id = require_permission(request, "business.read")
    return {"assessments": business_engine.list_assessments(get_db(request), workspace_id, limit=limit)}


@router.post("/assessments", status_code=201)
def create_assessment(payload: AssessmentCreate, request: Request):
    workspace_id = require_permission(request, "business.write")
    try:
        return business_engine.create_assessment(
            get_db(request), workspace_id, **payload.model_dump()
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.get("/assessments/{assessment_id}")
def get_assessment(assessment_id: str, request: Request):
    workspace_id = require_permission(request, "business.read")
    try:
        return business_engine.get_assessment(get_db(request), workspace_id, assessment_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.patch("/assessments/{assessment_id}")
def update_assessment(assessment_id: str, payload: AssessmentUpdate, request: Request):
    workspace_id = require_permission(request, "business.write")
    try:
        return business_engine.update_assessment(
            get_db(request),
            workspace_id,
            assessment_id,
            **payload.model_dump(exclude_none=True),
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/assessments/{assessment_id}/diagnose")
def diagnose(assessment_id: str, request: Request):
    workspace_id = require_permission(request, "business.execute")
    try:
        return business_engine.diagnose(get_db(request), workspace_id, assessment_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/assessments/{assessment_id}/architect")
def architect(assessment_id: str, request: Request):
    workspace_id = require_permission(request, "business.execute")
    try:
        return business_engine.architect(get_db(request), workspace_id, assessment_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.get("/intelligence")
def intelligence(request: Request):
    workspace_id = require_permission(request, "business.read")
    return business_intelligence.summary(get_db(request), workspace_id)


@router.get("/snapshots")
def snapshots(request: Request, limit: int = Query(default=100, ge=1, le=300)):
    workspace_id = require_permission(request, "business.read")
    return {"snapshots": business_intelligence.snapshots(get_db(request), workspace_id, limit=limit)}
