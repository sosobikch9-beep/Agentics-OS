"""AI LeadFlow automation template builder API.

All routes are workspace-scoped through the existing permission helpers. Reads
require ``task.read``; creating/executing/pausing/cancelling runs requires
``task.execute``. Execution itself goes through the existing tool registry and
autonomy policy, so these routes never bypass the execution layer.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ..leadflow.template_runner import (
    WorkflowConflict,
    cancel_automation_run,
    create_automation_run,
    execute_automation_run,
    get_automation_run,
    list_automation_alerts,
    list_automation_events,
    list_automation_runs,
    pause_automation_run,
)
from ..leadflow.templates import (
    TemplateNotFound,
    TemplateValidationError,
    get_template,
    list_templates,
    validate_payload,
)
from ..leadflow.workflow_models import (
    AutomationExecuteRequest,
    AutomationRunCreate,
    AutomationValidateRequest,
)
from ..services.execution_engine import WorkflowNotFound
from ..tenancy import require_permission
from .deps import get_db

router = APIRouter(prefix="/automation", tags=["automation"])


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, (TemplateNotFound, WorkflowNotFound)):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, WorkflowConflict):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, TemplateValidationError):
        raise HTTPException(
            status_code=422,
            detail={"message": str(exc), "errors": exc.errors},
        ) from exc
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    raise exc


@router.get("/templates")
def automation_templates(request: Request):
    require_permission(request, "task.read")
    templates = [template.public() for template in list_templates()]
    return {"templates": templates, "total": len(templates)}


@router.get("/templates/{template_id}")
def automation_template_detail(template_id: str, request: Request):
    require_permission(request, "task.read")
    try:
        return get_template(template_id).public()
    except TemplateNotFound as exc:
        _raise_http(exc)
        raise  # unreachable


@router.post("/templates/{template_id}/validate")
def automation_template_validate(
    template_id: str,
    payload: AutomationValidateRequest,
    request: Request,
):
    require_permission(request, "task.read")
    try:
        return validate_payload(template_id, payload.input, payload.config)
    except TemplateNotFound as exc:
        _raise_http(exc)
        raise  # unreachable


@router.post("/templates/{template_id}/runs", status_code=201)
def automation_run_create(
    template_id: str,
    payload: AutomationRunCreate,
    request: Request,
):
    workspace_id = require_permission(request, "task.execute")
    try:
        return create_automation_run(
            get_db(request),
            workspace_id,
            template_id,
            input_data=payload.input,
            config=payload.config,
            idempotency_key=payload.idempotency_key,
            initiated_by=payload.initiated_by or "owner",
        )
    except (TemplateNotFound, TemplateValidationError, WorkflowNotFound, WorkflowConflict, ValueError) as exc:
        _raise_http(exc)
        raise  # unreachable


@router.get("/runs")
def automation_runs(
    request: Request,
    template_id: str | None = None,
    status: str | None = None,
    limit: int = Query(default=100, ge=1, le=300),
):
    workspace_id = require_permission(request, "task.read")
    runs = list_automation_runs(
        get_db(request),
        workspace_id,
        template_id=template_id,
        status=status,
        limit=limit,
    )
    return {"runs": runs, "total": len(runs)}


@router.get("/runs/{run_id}")
def automation_run_detail(run_id: str, request: Request):
    workspace_id = require_permission(request, "task.read")
    try:
        return get_automation_run(get_db(request), workspace_id, run_id)
    except (WorkflowNotFound, WorkflowConflict) as exc:
        _raise_http(exc)
        raise  # unreachable


@router.get("/runs/{run_id}/events")
def automation_run_events(
    run_id: str,
    request: Request,
    limit: int = Query(default=200, ge=1, le=500),
):
    workspace_id = require_permission(request, "task.read")
    try:
        events = list_automation_events(get_db(request), workspace_id, run_id, limit=limit)
    except WorkflowNotFound as exc:
        _raise_http(exc)
        raise  # unreachable
    return {"events": events, "total": len(events)}


@router.get("/runs/{run_id}/alerts")
def automation_run_alerts(
    run_id: str,
    request: Request,
    limit: int = Query(default=100, ge=1, le=200),
):
    workspace_id = require_permission(request, "task.read")
    try:
        alerts = list_automation_alerts(get_db(request), workspace_id, run_id, limit=limit)
    except WorkflowNotFound as exc:
        _raise_http(exc)
        raise  # unreachable
    return {"alerts": alerts, "total": len(alerts)}


@router.post("/runs/{run_id}/execute")
def automation_run_execute(
    run_id: str,
    payload: AutomationExecuteRequest,
    request: Request,
):
    workspace_id = require_permission(request, "task.execute")
    try:
        return execute_automation_run(
            get_db(request),
            workspace_id,
            run_id,
            approved=payload.approved,
        )
    except (WorkflowNotFound, WorkflowConflict) as exc:
        _raise_http(exc)
        raise  # unreachable


@router.post("/runs/{run_id}/pause")
def automation_run_pause(run_id: str, request: Request):
    workspace_id = require_permission(request, "task.execute")
    try:
        return pause_automation_run(get_db(request), workspace_id, run_id)
    except (WorkflowNotFound, WorkflowConflict) as exc:
        _raise_http(exc)
        raise  # unreachable


@router.post("/runs/{run_id}/cancel")
def automation_run_cancel(run_id: str, request: Request):
    workspace_id = require_permission(request, "task.execute")
    try:
        return cancel_automation_run(get_db(request), workspace_id, run_id)
    except (WorkflowNotFound, WorkflowConflict) as exc:
        _raise_http(exc)
        raise  # unreachable
