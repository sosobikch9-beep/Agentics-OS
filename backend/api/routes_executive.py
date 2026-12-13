"""Executive-team endpoints: departments, projects, messages and CEO review."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ..agents.department_registry import (
    department_agents,
    get_department,
    list_departments,
    list_permissions,
)
from ..executive_models import (
    MessageCreate,
    OrchestrateRequest,
    ProjectCreate,
    ProjectUpdate,
    ReviewRequest,
)
from ..executive_serializers import department_public, project_public, report_public
from ..serializers import task_public
from ..services.departments import (
    DepartmentNotFound,
    DepartmentPermissionDenied,
    MessageNotFound,
    ProjectConflict,
    ProjectNotFound,
    add_message,
    create_project,
    department_performance,
    department_task_history,
    get_project,
    list_messages,
    list_project_tasks,
    list_projects,
    list_reports,
    mark_message_read,
    save_report,
    update_project,
)
from ..services.orchestrator import delegate_objective, review_project, run_project
from ..services.planner import ObjectiveNotFound, PlanConflict
from ..services.subscriptions import PlanLimitExceeded
from ..tenancy import get_workspace_id, require_permission
from .deps import get_db, get_provider, get_runtime_settings

router = APIRouter(tags=["executive"])


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, PlanLimitExceeded):
        return HTTPException(status_code=402, detail=str(exc))
    if isinstance(exc, (ObjectiveNotFound, ProjectNotFound, DepartmentNotFound, MessageNotFound)):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, DepartmentPermissionDenied):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, (PlanConflict, ProjectConflict)):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# Departments
# ---------------------------------------------------------------------------


@router.get("/departments")
def departments(request: Request):
    db = get_db(request)
    workspace_id = get_workspace_id(request)
    with db.session() as conn:
        rows = list_departments(conn, workspace_id)
        result = []
        for row in rows:
            agents = department_agents(conn, row)
            result.append(
                department_public(
                    row,
                    agents=agents,
                    permissions=sorted(list_permissions(conn, row["head_agent_id"])),
                )
            )
    return {"departments": result, "total": len(result)}


@router.get("/departments/{department_id}")
def department_detail(department_id: str, request: Request):
    db = get_db(request)
    workspace_id = get_workspace_id(request)
    with db.session() as conn:
        row = get_department(conn, department_id)
        if not row:
            raise HTTPException(status_code=404, detail="Department not found.")
        row = next(
            (item for item in list_departments(conn, workspace_id) if item["id"] == department_id),
            row,
        )
        agents = department_agents(conn, row)
        department = department_public(
            row,
            agents=agents,
            permissions=sorted(list_permissions(conn, row["head_agent_id"])),
        )
    return {
        "department": department,
        "tasks": [task_public(task) for task in department_task_history(db, workspace_id, department_id)],
        "reports": list_reports(db, workspace_id, department_id=department_id),
        "performance": department_performance(db, workspace_id, department_id),
    }


@router.get("/departments/{department_id}/tasks")
def department_tasks(
    department_id: str,
    request: Request,
    limit: int = Query(default=100, ge=1, le=300),
):
    try:
        rows = department_task_history(
            get_db(request), get_workspace_id(request), department_id, limit
        )
    except DepartmentNotFound as exc:
        raise _http(exc) from exc
    return {"tasks": [task_public(row) for row in rows], "total": len(rows)}


@router.get("/departments/{department_id}/reports")
def department_reports(department_id: str, request: Request):
    return {
        "reports": list_reports(
            get_db(request), get_workspace_id(request), department_id=department_id
        )
    }


@router.get("/departments/{department_id}/performance")
def department_performance_route(department_id: str, request: Request):
    try:
        return department_performance(get_db(request), get_workspace_id(request), department_id)
    except DepartmentNotFound as exc:
        raise _http(exc) from exc


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------


@router.get("/projects")
def projects(request: Request, limit: int = Query(default=100, ge=1, le=300)):
    return {
        "projects": list_projects(get_db(request), get_workspace_id(request), limit)
    }


@router.post("/projects", status_code=201)
def project_create(payload: ProjectCreate, request: Request):
    workspace_id = require_permission(request, "project.write")
    try:
        project = create_project(
            get_db(request),
            workspace_id,
            payload.title,
            payload.description,
            payload.objective_id,
            payload.owner_agent_id,
        )
    except ProjectConflict as exc:
        raise _http(exc) from exc
    return project


@router.get("/projects/{project_id}")
def project_detail(project_id: str, request: Request):
    db = get_db(request)
    workspace_id = get_workspace_id(request)
    try:
        project = get_project(db, workspace_id, project_id)
        tasks = list_project_tasks(db, workspace_id, project_id)
    except ProjectNotFound as exc:
        raise _http(exc) from exc
    return {
        **project,
        "tasks": [task_public(task) for task in tasks],
        "reports": list_reports(db, workspace_id, project_id=project_id),
        "messages": list_messages(db, workspace_id, project_id=project_id),
    }


@router.patch("/projects/{project_id}")
def project_update(project_id: str, payload: ProjectUpdate, request: Request):
    workspace_id = require_permission(request, "project.write")
    try:
        return update_project(
            get_db(request),
            workspace_id,
            project_id,
            title=payload.title,
            description=payload.description,
            status=payload.status,
        )
    except (ProjectNotFound, ProjectConflict) as exc:
        raise _http(exc) from exc


@router.get("/projects/{project_id}/tasks")
def project_tasks(project_id: str, request: Request):
    try:
        rows = list_project_tasks(
            get_db(request), get_workspace_id(request), project_id
        )
    except ProjectNotFound as exc:
        raise _http(exc) from exc
    return {"tasks": [task_public(row) for row in rows], "total": len(rows)}


@router.get("/projects/{project_id}/messages")
def project_messages(project_id: str, request: Request):
    return {
        "messages": list_messages(
            get_db(request), get_workspace_id(request), project_id=project_id
        )
    }


@router.get("/projects/{project_id}/reports")
def project_reports(project_id: str, request: Request):
    return {
        "reports": list_reports(
            get_db(request), get_workspace_id(request), project_id=project_id
        )
    }


@router.post("/projects/{project_id}/run")
async def project_run(project_id: str, request: Request):
    workspace_id = require_permission(request, "task.execute")
    try:
        return await run_project(
            get_db(request),
            workspace_id,
            project_id,
            get_provider(request),
            get_runtime_settings(request),
        )
    except (ProjectNotFound, ProjectConflict) as exc:
        raise _http(exc) from exc


@router.post("/projects/{project_id}/review")
async def project_review(project_id: str, payload: ReviewRequest, request: Request):
    workspace_id = require_permission(request, "report.generate")
    try:
        return await review_project(
            get_db(request),
            workspace_id,
            project_id,
            get_provider(request),
            get_runtime_settings(request),
            use_ai=payload.use_ai,
        )
    except (ProjectNotFound, ProjectConflict) as exc:
        raise _http(exc) from exc


# ---------------------------------------------------------------------------
# Department communication
# ---------------------------------------------------------------------------


@router.get("/messages")
def messages(
    request: Request,
    project_id: str | None = Query(default=None, max_length=64),
    department_id: str | None = Query(default=None, max_length=60),
    agent_id: str | None = Query(default=None, max_length=60),
    limit: int = Query(default=200, ge=1, le=500),
):
    return {
        "messages": list_messages(
            get_db(request),
            get_workspace_id(request),
            project_id=project_id,
            department_id=department_id,
            agent_id=agent_id,
            limit=limit,
        )
    }


@router.post("/messages", status_code=201)
def message_create(payload: MessageCreate, request: Request):
    workspace_id = require_permission(request, "project.write")
    try:
        return add_message(
            get_db(request),
            workspace_id,
            from_agent_id=payload.from_agent_id,
            to_department_id=payload.to_department_id,
            to_agent_id=payload.to_agent_id,
            project_id=payload.project_id,
            subject=payload.subject,
            body=payload.body,
        )
    except (DepartmentNotFound, ProjectNotFound, DepartmentPermissionDenied, ProjectConflict) as exc:
        raise _http(exc) from exc


@router.post("/messages/{message_id}/read")
def message_read(message_id: str, request: Request):
    try:
        return mark_message_read(get_db(request), get_workspace_id(request), message_id)
    except MessageNotFound as exc:
        raise _http(exc) from exc


# ---------------------------------------------------------------------------
# Unified CEO entry point
# ---------------------------------------------------------------------------


@router.post("/objectives/{objective_id}/orchestrate")
async def orchestrate(objective_id: str, payload: OrchestrateRequest, request: Request):
    try:
        return await delegate_objective(
            get_db(request),
            get_workspace_id(request),
            objective_id,
            get_provider(request),
            get_runtime_settings(request),
            use_ai=payload.use_ai,
        )
    except (ObjectiveNotFound, ProjectNotFound, DepartmentNotFound) as exc:
        raise _http(exc) from exc
    except (PlanConflict, ProjectConflict) as exc:
        raise _http(exc) from exc
