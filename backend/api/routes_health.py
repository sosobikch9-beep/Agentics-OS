"""Health and system-level endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..config import get_config
from ..database import fetch_one, utc_now
from .deps import get_db

router = APIRouter(tags=["system"])


@router.get("/health")
def health(request: Request):
    db = get_db(request)
    config = get_config()
    try:
        with db.session() as conn:
            agents = fetch_one(conn, "SELECT COUNT(*) AS count FROM agents")
            tasks = fetch_one(conn, "SELECT COUNT(*) AS count FROM tasks")
        return {
            "status": "ok",
            "version": config.version,
            "time": utc_now(),
            "database": "ok",
            "agents": agents["count"] if agents else 0,
            "tasks": tasks["count"] if tasks else 0,
        }
    except Exception:
        return {
            "status": "degraded",
            "version": config.version,
            "time": utc_now(),
            "database": "error",
        }


@router.get("/ready")
def ready(request: Request):
    """Readiness probe for orchestrators.

    Reports only what can be verified locally. It never claims cloud capacity,
    autoscaling or a payment provider that is not configured.
    """

    db = get_db(request)
    config = get_config()
    checks: dict[str, Any] = {}
    ok = True
    try:
        with db.session() as conn:
            applied = fetch_one(conn, "SELECT COUNT(*) AS c FROM schema_migrations")
            fetch_one(conn, "SELECT 1 AS ok")
            queue = fetch_one(
                conn,
                "SELECT "
                "SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending, "
                "SUM(CASE WHEN status IN ('claimed','running') THEN 1 ELSE 0 END) AS active, "
                "SUM(CASE WHEN status = 'dead' THEN 1 ELSE 0 END) AS dead "
                "FROM jobs",
            )
            worker_row = fetch_one(
                conn,
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN status = 'online' THEN 1 ELSE 0 END) AS online "
                "FROM workers",
            )
        checks["database"] = {
            "ok": True,
            "dialect": getattr(db, "dialect", "sqlite"),
            "migrations": int((applied or {}).get("c") or 0),
        }
        checks["queue"] = {
            "pending": int((queue or {}).get("pending") or 0),
            "active": int((queue or {}).get("active") or 0),
            "dead": int((queue or {}).get("dead") or 0),
        }
        checks["workers"] = {
            "mode": "separate-process",
            "auto_started": False,
            "total": int((worker_row or {}).get("total") or 0),
            "online": int((worker_row or {}).get("online") or 0),
        }
    except Exception as exc:  # noqa: BLE001
        ok = False
        checks["database"] = {"ok": False, "error": type(exc).__name__}

    from ..services.rate_limit import default_limit, enabled as rate_limit_enabled, status as rate_limit_status

    checks["rate_limit"] = {
        "enabled": rate_limit_enabled(),
        "per_minute": default_limit(),
        **rate_limit_status(db, getattr(request.app.state, "rate_limit_backend", None)),
    }
    checks["billing"] = {"mode": getattr(request.app.state, "billing_mode", "simulated")}
    checks.setdefault("workers", {"mode": "separate-process", "auto_started": False})
    checks["infrastructure"] = {"adapter": "none", "autoscaling_executes": False}
    return JSONResponse(
        status_code=200 if ok else 503,
        content={
            "status": "ready" if ok else "not_ready",
            "version": config.version,
            "environment": config.environment,
            "time": utc_now(),
            "checks": checks,
        },
    )
