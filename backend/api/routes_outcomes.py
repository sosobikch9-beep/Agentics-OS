"""Outcome Assurance API (Phase H).

Additive endpoints for acceptance checks, evidence and verification. The strict
verification gate lives in ``services.outcomes``: this module never marks a
service order delivered and never contacts a customer.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ..platform_models import OutcomeCheckCreate, OutcomeCheckRecord, OutcomeCreate, OutcomeFail, OutcomeVerify
from ..services import outcomes, reliability
from ..tenancy import require_permission
from .deps import get_db

router = APIRouter(tags=["outcomes"])


def _handle(exc: Exception) -> HTTPException:
    if isinstance(exc, outcomes.OutcomeNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, outcomes.OutcomeConflict):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/outcomes")
def list_outcomes(
    request: Request,
    status: str | None = Query(default=None, max_length=20),
    limit: int = Query(default=100, ge=1, le=300),
):
    workspace_id = require_permission(request, "outcome.read")
    db = get_db(request)
    return {
        "summary": outcomes.summary(db, workspace_id),
        "outcomes": outcomes.list_outcomes(db, workspace_id, status=status, limit=limit),
    }


@router.post("/outcomes", status_code=201)
def create_outcome(payload: OutcomeCreate, request: Request):
    workspace_id = require_permission(request, "outcome.write")
    try:
        return outcomes.create_outcome(
            get_db(request), workspace_id, **payload.model_dump()
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.get("/outcomes/{outcome_id}")
def get_outcome(outcome_id: str, request: Request):
    workspace_id = require_permission(request, "outcome.read")
    try:
        return outcomes.get_outcome(get_db(request), workspace_id, outcome_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/outcomes/{outcome_id}/checks", status_code=201)
def add_check(outcome_id: str, payload: OutcomeCheckCreate, request: Request):
    workspace_id = require_permission(request, "outcome.write")
    try:
        return outcomes.add_check(
            get_db(request), workspace_id, outcome_id, **payload.model_dump()
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/outcomes/{outcome_id}/checks/{check_id}")
def record_check(outcome_id: str, check_id: str, payload: OutcomeCheckRecord, request: Request):
    workspace_id = require_permission(request, "outcome.write")
    try:
        return outcomes.record_check(
            get_db(request), workspace_id, outcome_id, check_id, **payload.model_dump()
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/outcomes/{outcome_id}/verify")
def verify_outcome(outcome_id: str, payload: OutcomeVerify, request: Request):
    workspace_id = require_permission(request, "outcome.execute")
    try:
        return outcomes.verify(
            get_db(request), workspace_id, outcome_id, verified_by=payload.verified_by
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/outcomes/{outcome_id}/fail")
def fail_outcome(outcome_id: str, payload: OutcomeFail, request: Request):
    workspace_id = require_permission(request, "outcome.execute")
    try:
        return outcomes.fail(
            get_db(request), workspace_id, outcome_id, note=payload.note
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.get("/reliability/summary")
def reliability_summary(request: Request):
    workspace_id = require_permission(request, "outcome.read")
    return reliability.reliability_summary(get_db(request), workspace_id)
