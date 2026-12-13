"""Integration Intelligence and Data Trust API (Phase G).

Additive endpoints for authorised integrations, health probes and data quality.
Credentials are only ever referenced by environment-variable name; a probe runs
only for kinds with a real adapter and an explicit target. Nothing here fakes a
successful connection.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ..platform_models import DataIssueCreate, DataSourceCreate, DataSourceUpdate, IntegrationCreate, IntegrationUpdate
from ..services import data_trust, integrations
from ..tenancy import get_auth_session, require_permission
from .deps import get_db

router = APIRouter(tags=["integrations"])


def _handle(exc: Exception) -> HTTPException:
    if isinstance(exc, (integrations.IntegrationNotFound, data_trust.DataSourceNotFound)):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (integrations.IntegrationConflict, data_trust.DataSourceConflict)):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# Integrations
# ---------------------------------------------------------------------------


@router.get("/integrations")
def list_integrations(request: Request):
    workspace_id = require_permission(request, "integration.read")
    return integrations.summary(get_db(request), workspace_id)


@router.post("/integrations", status_code=201)
def create_integration(payload: IntegrationCreate, request: Request):
    workspace_id = require_permission(request, "integration.write")
    try:
        return integrations.create_integration(
            get_db(request), workspace_id, **payload.model_dump()
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.get("/integrations/{integration_id}")
def get_integration(integration_id: str, request: Request):
    workspace_id = require_permission(request, "integration.read")
    try:
        return integrations.get_integration(get_db(request), workspace_id, integration_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.patch("/integrations/{integration_id}")
def update_integration(integration_id: str, payload: IntegrationUpdate, request: Request):
    workspace_id = require_permission(request, "integration.write")
    try:
        return integrations.update_integration(
            get_db(request),
            workspace_id,
            integration_id,
            **payload.model_dump(exclude_none=True),
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.delete("/integrations/{integration_id}")
def delete_integration(integration_id: str, request: Request):
    workspace_id = require_permission(request, "integration.write")
    try:
        return integrations.delete_integration(get_db(request), workspace_id, integration_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/integrations/{integration_id}/check")
def check_integration(integration_id: str, request: Request):
    workspace_id = require_permission(request, "integration.write")
    session = get_auth_session(request)
    actor = (session or {}).get("user", {}).get("id")
    try:
        return integrations.check_integration(
            get_db(request), workspace_id, integration_id, actor_user_id=actor
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.get("/integrations/{integration_id}/events")
def integration_events(
    integration_id: str,
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
):
    workspace_id = require_permission(request, "integration.read")
    integrations.get_integration(get_db(request), workspace_id, integration_id)
    return {"events": integrations.health_events(get_db(request), workspace_id, integration_id, limit=limit)}


# ---------------------------------------------------------------------------
# Data sources
# ---------------------------------------------------------------------------


@router.get("/data-sources")
def list_sources(request: Request):
    workspace_id = require_permission(request, "integration.read")
    return data_trust.summary(get_db(request), workspace_id)


@router.post("/data-sources", status_code=201)
def create_source(payload: DataSourceCreate, request: Request):
    workspace_id = require_permission(request, "integration.write")
    try:
        return data_trust.create_source(
            get_db(request), workspace_id, **payload.model_dump()
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.get("/data-sources/{source_id}")
def get_source(source_id: str, request: Request):
    workspace_id = require_permission(request, "integration.read")
    try:
        return data_trust.get_source(get_db(request), workspace_id, source_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.patch("/data-sources/{source_id}")
def update_source(source_id: str, payload: DataSourceUpdate, request: Request):
    workspace_id = require_permission(request, "integration.write")
    try:
        return data_trust.update_source(
            get_db(request),
            workspace_id,
            source_id,
            **payload.model_dump(exclude_none=True),
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.delete("/data-sources/{source_id}")
def delete_source(source_id: str, request: Request):
    workspace_id = require_permission(request, "integration.write")
    try:
        return data_trust.delete_source(get_db(request), workspace_id, source_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


# ---------------------------------------------------------------------------
# Data quality
# ---------------------------------------------------------------------------


@router.get("/data-quality")
def data_quality(
    request: Request,
    status: str | None = Query(default=None, max_length=20),
    limit: int = Query(default=100, ge=1, le=300),
):
    workspace_id = require_permission(request, "integration.read")
    db = get_db(request)
    return {
        "summary": data_trust.summary(db, workspace_id),
        "issues": data_trust.list_issues(db, workspace_id, status=status, limit=limit),
    }


@router.post("/data-quality", status_code=201)
def record_issue(payload: DataIssueCreate, request: Request):
    workspace_id = require_permission(request, "integration.write")
    try:
        return data_trust.record_issue(
            get_db(request), workspace_id, **payload.model_dump()
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/data-quality/{issue_id}/resolve")
def resolve_issue(issue_id: str, request: Request):
    workspace_id = require_permission(request, "integration.write")
    try:
        return data_trust.resolve_issue(get_db(request), workspace_id, issue_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc
