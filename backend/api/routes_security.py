"""Security, Privacy & Trust Center API (Phase 10).

Every route requires a real authenticated session and an explicit role
permission, even when the legacy anonymous default workspace is enabled for
local development. Responses contain stored records only; no score, test result
or penetration-test claim is invented.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ..security_models import (
    DataAssetCreate,
    DataAssetUpdate,
    PrivacyDecisionRequest,
    PrivacyRequestCreate,
    RetentionPolicyCreate,
    RetentionPolicyUpdate,
    RetentionRunRequest,
    SecretCreate,
    SecretRotateRequest,
    SecurityReportRequest,
    SecuritySettingsUpdate,
    ThreatUpdate,
)
from ..services import security
from ..tenancy import require_authenticated_permission
from .deps import get_db

router = APIRouter(prefix="/security", tags=["security"])


def _handle(exc: Exception) -> HTTPException:
    if isinstance(exc, security.SecurityNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, security.SecurityConflict):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, security.SecurityError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


def _session(request: Request, permission: str) -> dict:
    return require_authenticated_permission(request, permission)


def _actor(session: dict) -> str | None:
    return (session.get("user") or {}).get("id")


@router.get("/overview")
def overview(request: Request):
    session = _session(request, "security.read")
    return security.overview(get_db(request), session["workspace_id"])


@router.get("/settings")
def get_settings(request: Request):
    session = _session(request, "security.read")
    return security.get_settings(get_db(request), session["workspace_id"])


@router.patch("/settings")
def update_settings(payload: SecuritySettingsUpdate, request: Request):
    session = _session(request, "security.write")
    try:
        return security.update_settings(
            get_db(request),
            session["workspace_id"],
            **payload.model_dump(exclude_none=True),
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


# ---------------------------------------------------------------------------
# Data inventory
# ---------------------------------------------------------------------------


@router.get("/data-assets")
def list_data_assets(request: Request):
    session = _session(request, "privacy.read")
    return {"assets": security.list_assets(get_db(request), session["workspace_id"])}


@router.post("/data-assets", status_code=201)
def create_data_asset(payload: DataAssetCreate, request: Request):
    session = _session(request, "privacy.write")
    try:
        return security.create_asset(
            get_db(request), session["workspace_id"], **payload.model_dump()
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.patch("/data-assets/{asset_id}")
def update_data_asset(asset_id: str, payload: DataAssetUpdate, request: Request):
    session = _session(request, "privacy.write")
    try:
        return security.update_asset(
            get_db(request),
            session["workspace_id"],
            asset_id,
            **payload.model_dump(exclude_none=True),
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------


@router.get("/retention/policies")
def list_retention_policies(request: Request):
    session = _session(request, "privacy.read")
    return {"policies": security.list_policies(get_db(request), session["workspace_id"])}


@router.post("/retention/policies", status_code=201)
def create_retention_policy(payload: RetentionPolicyCreate, request: Request):
    session = _session(request, "privacy.write")
    try:
        return security.create_policy(
            get_db(request), session["workspace_id"], **payload.model_dump()
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.patch("/retention/policies/{policy_id}")
def update_retention_policy(
    policy_id: str, payload: RetentionPolicyUpdate, request: Request
):
    session = _session(request, "privacy.write")
    try:
        return security.update_policy(
            get_db(request),
            session["workspace_id"],
            policy_id,
            **payload.model_dump(exclude_none=True),
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/retention/policies/{policy_id}/run")
def run_retention_policy(policy_id: str, payload: RetentionRunRequest, request: Request):
    """Preview by default. Passing ``dry_run: false`` performs the deletion."""

    session = _session(request, "privacy.execute")
    dry_run = payload.dry_run
    try:
        result = security.run_policy(
            get_db(request), session["workspace_id"], policy_id, dry_run=dry_run
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc
    from ..services.security import record_event

    record_event(
        request.app.state.db,
        session["workspace_id"],
        "privacy.retention_executed" if not dry_run else "privacy.retention_previewed",
        f"Retention policy run ({'execute' if not dry_run else 'preview'}).",
        severity="warning" if not dry_run else "info",
        actor_user_id=_actor(session),
        metadata={"policy_id": policy_id, "dry_run": dry_run},
    )
    return result


@router.get("/retention/backups/expiry")
def backup_expiry(
    request: Request,
    older_than_days: int = Query(default=30, ge=1, le=36500),
    delete_files: bool = Query(default=False),
):
    session = _session(
        request, "privacy.execute" if delete_files else "privacy.read"
    )
    return security.backup_expiry_plan(
        get_db(request),
        session["workspace_id"],
        older_than_days=older_than_days,
        delete_files=delete_files,
    )


# ---------------------------------------------------------------------------
# Privacy requests
# ---------------------------------------------------------------------------


@router.get("/privacy/requests")
def list_privacy_requests(request: Request):
    session = _session(request, "privacy.read")
    return {
        "requests": security.list_privacy_requests(
            get_db(request), session["workspace_id"]
        )
    }


@router.post("/privacy/requests", status_code=201)
def create_privacy_request(payload: PrivacyRequestCreate, request: Request):
    session = _session(request, "privacy.write")
    try:
        return security.create_privacy_request(
            get_db(request),
            session["workspace_id"],
            kind=payload.kind,
            subject_email=payload.subject_email,
            requested_by=_actor(session),
            notes=payload.notes,
            legal_hold=payload.legal_hold,
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.get("/privacy/requests/{request_id}")
def get_privacy_request(request_id: str, request: Request):
    session = _session(request, "privacy.read")
    try:
        return security.get_privacy_request(
            get_db(request), session["workspace_id"], request_id
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/privacy/requests/{request_id}/decision")
def decide_privacy_request(
    request_id: str, payload: PrivacyDecisionRequest, request: Request
):
    session = _session(request, "privacy.write")
    try:
        return security.decide_privacy_request(
            get_db(request),
            session["workspace_id"],
            request_id,
            decision=payload.decision,
            actor_user_id=_actor(session),
            notes=payload.notes,
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/privacy/requests/{request_id}/execute")
def execute_privacy_request(request_id: str, request: Request):
    session = _session(request, "privacy.execute")
    try:
        return security.execute_privacy_request(
            get_db(request),
            session["workspace_id"],
            request_id,
            actor_user_id=_actor(session),
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


# ---------------------------------------------------------------------------
# Secrets and credential access
# ---------------------------------------------------------------------------


@router.get("/secrets")
def list_secrets(request: Request):
    session = _session(request, "secret.read")
    return {"secrets": security.list_secrets(get_db(request), session["workspace_id"])}


@router.post("/secrets", status_code=201)
def create_secret(payload: SecretCreate, request: Request):
    session = _session(request, "secret.write")
    try:
        return security.create_secret(
            get_db(request),
            session["workspace_id"],
            **payload.model_dump(),
            actor_user_id=_actor(session),
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/secrets/{secret_id}/rotate")
def rotate_secret(secret_id: str, payload: SecretRotateRequest, request: Request):
    session = _session(request, "secret.write")
    try:
        return security.rotate_secret(
            get_db(request),
            session["workspace_id"],
            secret_id,
            stage=payload.stage,
            actor_user_id=_actor(session),
            notes=payload.notes,
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/secrets/{secret_id}/exposure-check")
def check_secret_exposure(secret_id: str, request: Request):
    session = _session(request, "secret.write")
    try:
        return security.detect_secret_exposure(
            get_db(request),
            session["workspace_id"],
            secret_id,
            actor_user_id=_actor(session),
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.get("/secrets/credential-access")
def credential_access(request: Request, limit: int = Query(default=100, ge=1, le=500)):
    session = _session(request, "secret.read")
    return {
        "events": security.list_credential_access(
            get_db(request), session["workspace_id"], limit=limit
        )
    }


@router.get("/secrets/validate-env")
def validate_environment(request: Request):
    session = _session(request, "secret.write")
    return security.validate_environment(get_db(request), session["workspace_id"])


# ---------------------------------------------------------------------------
# Threat map
# ---------------------------------------------------------------------------


@router.get("/threats")
def list_threats(request: Request):
    session = _session(request, "threat.read")
    return {"threats": security.list_threats(get_db(request), session["workspace_id"])}


@router.patch("/threats/{threat_id}")
def update_threat(threat_id: str, payload: ThreatUpdate, request: Request):
    session = _session(request, "threat.write")
    try:
        return security.update_threat(
            get_db(request),
            session["workspace_id"],
            threat_id,
            actor_user_id=_actor(session),
            **payload.model_dump(exclude_none=True),
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


# ---------------------------------------------------------------------------
# Events, audit integrity and reports
# ---------------------------------------------------------------------------


@router.get("/events")
def list_events(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    event_type: str | None = Query(default=None, max_length=80),
    severity: str | None = Query(default=None, max_length=20),
):
    session = _session(request, "security.audit")
    return {
        "events": security.list_events(
            get_db(request),
            session["workspace_id"],
            limit=limit,
            event_type=event_type,
            severity=severity,
        )
    }


@router.get("/audit/verify")
def verify_audit_chain(request: Request):
    session = _session(request, "security.audit")
    return security.verify_chain(get_db(request), session["workspace_id"])


@router.get("/reports")
def list_reports(request: Request):
    session = _session(request, "security.report.read")
    return {"reports": security.list_reports(get_db(request), session["workspace_id"])}


@router.post("/reports", status_code=201)
def generate_report(payload: SecurityReportRequest, request: Request):
    session = _session(request, "security.report.generate")
    try:
        return security.generate_report(
            get_db(request),
            session["workspace_id"],
            report_type=payload.report_type,
            generated_by=_actor(session),
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc
