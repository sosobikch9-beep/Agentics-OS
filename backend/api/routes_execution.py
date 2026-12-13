"""Autonomous execution layer API."""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, HTTPException, Query, Request

from ..database import fetch_all, fetch_one, utc_now
from ..execution_models import (
    AutonomyPolicyUpdate,
    DeliveryApprovalDecision,
    DeliveryTaskCreate,
    DeliveryTaskUpdate,
    EvidenceCreate,
    EvidenceVerifyRequest,
    IntegrationUpsert,
    QACheckCreate,
    QAResultRequest,
    QARunRequest,
    ServiceOrderCreate,
    ServiceOrderUpdate,
    SupportTicketCreate,
    SupportTicketUpdate,
    ToolExecuteRequest,
    WorkflowRunRequest,
)
from ..services.autonomy import ensure_policy, get_policy, update_policy
from ..services.delivery_support import (
    RecordConflict,
    RecordNotFound,
    add_delivery_evidence,
    create_delivery_task,
    create_qa_check,
    create_service_order,
    create_support_ticket,
    decide_delivery_approval,
    delivery_monitoring_summary,
    draft_support_answer,
    get_service_order,
    list_delivery_approvals,
    list_delivery_evidence,
    list_delivery_history,
    list_delivery_tasks,
    list_qa_checks,
    list_service_orders,
    list_support_tickets,
    record_manual_qa_result,
    run_delivery_qa,
    start_service_order_workflow,
    update_delivery_task,
    update_service_order,
    update_support_ticket,
    verify_delivery_evidence,
)
from ..services.execution_engine import (
    WorkflowNotFound,
    create_tool_workflow_run,
    get_workflow_run,
    list_alerts,
    list_execution_events,
    list_workflow_runs,
    resolve_alert,
    run_objective_workflow,
)
from ..services.monitoring import BackupFailed, create_backup, list_backups, list_health_checks, run_basic_health_check
from ..services.tool_registry import ToolDenied, ToolExecutionError, execute_tool, list_tool_executions, list_tools
from ..tenancy import get_workspace_id, require_permission
from .deps import get_db, get_provider, get_runtime_settings

router = APIRouter(tags=["execution"])


def _http_404(exc: Exception) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))


@router.get("/execution/autonomy")
def read_autonomy(request: Request):
    workspace_id = require_permission(request, "settings.read")
    db = get_db(request)
    with db.session() as conn:
        return ensure_policy(conn, workspace_id)


@router.put("/execution/autonomy")
def write_autonomy(payload: AutonomyPolicyUpdate, request: Request):
    workspace_id = require_permission(request, "settings.write")
    db = get_db(request)
    updates = payload.model_dump(exclude_none=True)
    try:
        with db.session() as conn:
            return update_policy(conn, workspace_id, updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/execution/tools")
def tools_catalog(request: Request):
    require_permission(request, "task.read")
    return {"tools": list_tools(), "total": len(list_tools())}


@router.post("/execution/tools/execute")
def tools_execute(payload: ToolExecuteRequest, request: Request):
    workspace_id = require_permission(request, "task.execute")
    db = get_db(request)
    try:
        result = execute_tool(
            db,
            workspace_id,
            payload.tool_name,
            payload.arguments,
            initiated_by="owner",
            approved=payload.approved,
        )
        return result
    except (ToolDenied, ToolExecutionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/execution/tool-executions")
def tool_executions(request: Request, limit: int = Query(default=100, ge=1, le=300)):
    workspace_id = require_permission(request, "task.read")
    db = get_db(request)
    with db.session() as conn:
        rows = list_tool_executions(conn, workspace_id, limit=limit)
    return {"tool_executions": rows, "total": len(rows)}


@router.get("/execution/integrations")
def list_integrations(request: Request):
    workspace_id = require_permission(request, "settings.read")
    db = get_db(request)
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM tool_integrations WHERE workspace_id = ? ORDER BY updated_at DESC",
            (workspace_id,),
        )
    items = []
    for row in rows:
        item = dict(row)
        try:
            item["config"] = json.loads(item.pop("config_json", "{}") or "{}")
        except Exception:
            item["config"] = {}
        items.append(item)
    return {"integrations": items, "total": len(items)}


@router.post("/execution/integrations")
def upsert_integration(payload: IntegrationUpsert, request: Request):
    workspace_id = require_permission(request, "settings.write")
    db = get_db(request)
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT id FROM tool_integrations WHERE workspace_id = ? AND tool_name = ? AND provider = ?",
            (workspace_id, payload.tool_name, payload.provider),
        )
        if row:
            conn.execute(
                """
                UPDATE tool_integrations
                SET status = ?, config_json = ?, secret_ref = ?, updated_at = ?
                WHERE id = ?
                """,
                (payload.status, json.dumps(payload.config), payload.secret_ref, now, row["id"]),
            )
            integration_id = row["id"]
        else:
            integration_id = uuid.uuid4().hex
            conn.execute(
                """
                INSERT INTO tool_integrations
                    (id, workspace_id, tool_name, provider, status, config_json, secret_ref, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (integration_id, workspace_id, payload.tool_name, payload.provider, payload.status,
                 json.dumps(payload.config), payload.secret_ref, now, now),
            )
        saved = fetch_one(conn, "SELECT * FROM tool_integrations WHERE id = ?", (integration_id,))
        assert saved is not None
        item = dict(saved)
        item["config"] = json.loads(item.pop("config_json", "{}") or "{}")
        return item


@router.get("/execution/runs")
def runs(request: Request, limit: int = Query(default=100, ge=1, le=300)):
    workspace_id = require_permission(request, "task.read")
    return {"runs": list_workflow_runs(get_db(request), workspace_id, limit=limit)}


@router.get("/execution/runs/{run_id}")
def run_detail(run_id: str, request: Request):
    workspace_id = require_permission(request, "task.read")
    try:
        return get_workflow_run(get_db(request), workspace_id, run_id)
    except WorkflowNotFound as exc:
        raise _http_404(exc) from exc


@router.post("/execution/runs")
async def create_run(payload: WorkflowRunRequest, request: Request):
    workspace_id = require_permission(request, "task.execute")
    db = get_db(request)
    if payload.workflow_type == "objective_delegation":
        if not payload.objective_id:
            raise HTTPException(status_code=400, detail="objective_id is required for objective_delegation workflows.")
        try:
            return await run_objective_workflow(
                db,
                workspace_id,
                payload.objective_id,
                get_provider(request),
                get_runtime_settings(request),
                initiated_by="owner",
                run_project_now=payload.run_project_now,
                use_ai=payload.use_ai,
            )
        except WorkflowNotFound as exc:
            raise _http_404(exc) from exc
        except Exception as exc:
            # The engine records failures, but if it bubbles unexpectedly return honest error.
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    if payload.workflow_type == "tool_call":
        if not payload.tool_name:
            raise HTTPException(status_code=400, detail="tool_name is required for tool_call workflows.")
        return create_tool_workflow_run(
            db,
            workspace_id,
            tool_name=payload.tool_name,
            arguments=payload.arguments,
            initiated_by="owner",
            approved=payload.approved,
        )
    raise HTTPException(status_code=400, detail="Unsupported workflow type.")


@router.get("/execution/events")
def events(request: Request, limit: int = Query(default=200, ge=1, le=500)):
    workspace_id = require_permission(request, "task.read")
    return {"events": list_execution_events(get_db(request), workspace_id, limit=limit)}


@router.get("/execution/alerts")
def alerts(request: Request, status: str | None = None, limit: int = Query(default=100, ge=1, le=300)):
    workspace_id = require_permission(request, "task.read")
    return {"alerts": list_alerts(get_db(request), workspace_id, status=status, limit=limit)}


@router.post("/execution/alerts/{alert_id}/resolve")
def alert_resolve(alert_id: str, request: Request):
    workspace_id = require_permission(request, "task.execute")
    try:
        return resolve_alert(get_db(request), workspace_id, alert_id)
    except WorkflowNotFound as exc:
        raise _http_404(exc) from exc


@router.get("/execution/service-orders")
def service_orders(request: Request, limit: int = Query(default=100, ge=1, le=300)):
    workspace_id = require_permission(request, "project.read")
    return {"service_orders": list_service_orders(get_db(request), workspace_id, limit=limit)}


@router.post("/execution/service-orders", status_code=201)
def service_order_create(payload: ServiceOrderCreate, request: Request):
    workspace_id = require_permission(request, "project.write")
    return create_service_order(get_db(request), workspace_id, payload.model_dump())


@router.get("/execution/service-orders/{order_id}")
def service_order_detail(order_id: str, request: Request):
    workspace_id = require_permission(request, "project.read")
    try:
        from ..services.delivery_support import get_service_order
        return get_service_order(get_db(request), workspace_id, order_id)
    except RecordNotFound as exc:
        raise _http_404(exc) from exc


@router.patch("/execution/service-orders/{order_id}")
def service_order_update(order_id: str, payload: ServiceOrderUpdate, request: Request):
    workspace_id = require_permission(request, "project.write")
    try:
        return update_service_order(get_db(request), workspace_id, order_id, payload.model_dump(exclude_none=True))
    except RecordNotFound as exc:
        raise _http_404(exc) from exc
    except RecordConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

@router.post("/execution/service-orders/{order_id}/start")
async def service_order_start(order_id: str, request: Request):
    workspace_id = require_permission(request, "task.execute")
    try:
        return await start_service_order_workflow(
            get_db(request),
            workspace_id,
            order_id,
            get_provider(request),
            get_runtime_settings(request),
            initiated_by="owner",
        )
    except RecordNotFound as exc:
        raise _http_404(exc) from exc
    except RecordConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/execution/support-tickets")
def support_tickets(request: Request, status: str | None = None, limit: int = Query(default=100, ge=1, le=300)):
    workspace_id = require_permission(request, "task.read")
    return {"support_tickets": list_support_tickets(get_db(request), workspace_id, status=status, limit=limit)}


@router.post("/execution/support-tickets", status_code=201)
def support_ticket_create(payload: SupportTicketCreate, request: Request):
    workspace_id = require_permission(request, "task.write")
    return create_support_ticket(get_db(request), workspace_id, payload.model_dump())


@router.patch("/execution/support-tickets/{ticket_id}")
def support_ticket_update(ticket_id: str, payload: SupportTicketUpdate, request: Request):
    workspace_id = require_permission(request, "task.write")
    try:
        return update_support_ticket(get_db(request), workspace_id, ticket_id, payload.model_dump(exclude_none=True))
    except RecordNotFound as exc:
        raise _http_404(exc) from exc

@router.post("/execution/support-tickets/{ticket_id}/draft")
async def support_ticket_draft(ticket_id: str, request: Request):
    workspace_id = require_permission(request, "task.write")
    try:
        return await draft_support_answer(
            get_db(request),
            workspace_id,
            ticket_id,
            get_provider(request),
            get_runtime_settings(request),
        )
    except RecordNotFound as exc:
        raise _http_404(exc) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Self-monitoring and backups
# ---------------------------------------------------------------------------


@router.get("/execution/monitoring/health")
def monitoring_health(request: Request, limit: int = Query(default=50, ge=1, le=200)):
    workspace_id = require_permission(request, "task.read")
    db = get_db(request)
    return {"health_checks": list_health_checks(db, workspace_id, limit=limit)}


@router.post("/execution/monitoring/health/check")
def monitoring_health_check(request: Request):
    workspace_id = require_permission(request, "task.execute")
    try:
        return run_basic_health_check(get_db(request), workspace_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/execution/monitoring/backups")
def monitoring_backups(request: Request, limit: int = Query(default=50, ge=1, le=200)):
    workspace_id = require_permission(request, "task.read")
    return {"backups": list_backups(get_db(request), workspace_id, limit=limit)}


@router.post("/execution/monitoring/backups", status_code=201)
def monitoring_backup_create(request: Request):
    workspace_id = require_permission(request, "settings.write")
    try:
        return create_backup(get_db(request), workspace_id)
    except BackupFailed as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Phase 7: service delivery lifecycle, tasks, QA, evidence, approvals
# ---------------------------------------------------------------------------


@router.get("/execution/service-orders/{order_id}/history")
def service_order_history(order_id: str, request: Request):
    workspace_id = require_permission(request, "project.read")
    try:
        return {"history": list_delivery_history(get_db(request), workspace_id, order_id)}
    except RecordNotFound as exc:
        raise _http_404(exc) from exc


@router.get("/execution/service-orders/{order_id}/tasks")
def service_order_tasks(order_id: str, request: Request):
    workspace_id = require_permission(request, "task.read")
    try:
        return {"tasks": list_delivery_tasks(get_db(request), workspace_id, order_id)}
    except RecordNotFound as exc:
        raise _http_404(exc) from exc


@router.post("/execution/service-orders/{order_id}/tasks", status_code=201)
def service_order_task_create(order_id: str, payload: DeliveryTaskCreate, request: Request):
    workspace_id = require_permission(request, "task.write")
    try:
        return create_delivery_task(get_db(request), workspace_id, order_id, payload.model_dump())
    except RecordNotFound as exc:
        raise _http_404(exc) from exc
    except RecordConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.patch("/execution/service-orders/{order_id}/tasks/{task_id}")
def service_order_task_update(order_id: str, task_id: str, payload: DeliveryTaskUpdate, request: Request):
    workspace_id = require_permission(request, "task.write")
    try:
        return update_delivery_task(
            get_db(request), workspace_id, order_id, task_id, payload.model_dump(exclude_none=True)
        )
    except RecordNotFound as exc:
        raise _http_404(exc) from exc
    except RecordConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/execution/service-orders/{order_id}/evidence")
def service_order_evidence(order_id: str, request: Request):
    workspace_id = require_permission(request, "project.read")
    try:
        return {"evidence": list_delivery_evidence(get_db(request), workspace_id, order_id)}
    except RecordNotFound as exc:
        raise _http_404(exc) from exc


@router.post("/execution/service-orders/{order_id}/evidence", status_code=201)
def service_order_evidence_create(order_id: str, payload: EvidenceCreate, request: Request):
    workspace_id = require_permission(request, "project.write")
    try:
        return add_delivery_evidence(
            get_db(request), workspace_id, order_id, payload.model_dump(), actor="owner"
        )
    except RecordNotFound as exc:
        raise _http_404(exc) from exc


@router.post("/execution/service-orders/{order_id}/evidence/{evidence_id}/verify")
def service_order_evidence_verify(
    order_id: str, evidence_id: str, payload: EvidenceVerifyRequest, request: Request
):
    workspace_id = require_permission(request, "project.write")
    try:
        return verify_delivery_evidence(
            get_db(request), workspace_id, order_id, evidence_id,
            status=payload.status, actor="owner", note=payload.note,
        )
    except RecordNotFound as exc:
        raise _http_404(exc) from exc
    except RecordConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/execution/qa/checks")
def qa_checks(request: Request):
    workspace_id = require_permission(request, "project.read")
    return {"checks": list_qa_checks(get_db(request), workspace_id)}


@router.post("/execution/qa/checks", status_code=201)
def qa_check_create(payload: QACheckCreate, request: Request):
    workspace_id = require_permission(request, "project.write")
    return create_qa_check(get_db(request), workspace_id, payload.model_dump())


@router.post("/execution/service-orders/{order_id}/qa/run")
def service_order_qa_run(order_id: str, payload: QARunRequest, request: Request):
    workspace_id = require_permission(request, "task.execute")
    try:
        return run_delivery_qa(
            get_db(request), workspace_id, order_id, checked_by=payload.checked_by, notes=payload.notes
        )
    except RecordNotFound as exc:
        raise _http_404(exc) from exc
    except RecordConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/execution/service-orders/{order_id}/qa/results", status_code=201)
def service_order_qa_result(order_id: str, payload: QAResultRequest, request: Request):
    workspace_id = require_permission(request, "task.execute")
    try:
        return record_manual_qa_result(
            get_db(request),
            workspace_id,
            order_id,
            check_name=payload.check_name,
            status=payload.status,
            notes=payload.notes,
            checked_by=payload.checked_by,
            evidence_ids=payload.evidence_ids,
        )
    except RecordNotFound as exc:
        raise _http_404(exc) from exc
    except RecordConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/execution/service-orders/{order_id}/approvals")
def service_order_approvals(order_id: str, request: Request):
    workspace_id = require_permission(request, "project.read")
    try:
        return {"approvals": list_delivery_approvals(get_db(request), workspace_id, order_id)}
    except RecordNotFound as exc:
        raise _http_404(exc) from exc


@router.post("/execution/service-orders/{order_id}/approvals", status_code=201)
def service_order_approval_decision(order_id: str, payload: DeliveryApprovalDecision, request: Request):
    workspace_id = require_permission(request, "approval.decide")
    try:
        return decide_delivery_approval(
            get_db(request),
            workspace_id,
            order_id,
            decision=payload.decision,
            note=payload.note,
            decided_by=payload.decided_by,
        )
    except RecordNotFound as exc:
        raise _http_404(exc) from exc
    except RecordConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/execution/delivery/monitoring")
def delivery_monitoring(request: Request):
    workspace_id = require_permission(request, "project.read")
    return delivery_monitoring_summary(get_db(request), workspace_id)
