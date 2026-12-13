"""Agentics OS — FastAPI application factory."""

from __future__ import annotations

import logging
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .agents.department_registry import seed_departments
from .agents.registry import seed_agents
from .api import (
    routes_activity,
    routes_adi,
    routes_agents,
    routes_approvals,
    routes_auth,
    routes_automation,
    routes_billing,
    routes_business,
    routes_executive,
    routes_execution,
    routes_health,
    routes_command_center,
    routes_inquiries,
    routes_integrations,
    routes_jobs,
    routes_leadflow,
    routes_leads,
    routes_memory,
    routes_objectives,
    routes_outcomes,
    routes_overview,
    routes_security,
    routes_settings,
    routes_tasks,
    routes_workspaces,
)
from .config import get_config
from .database import Database, create_database
from .logging_config import REQUEST_ID, configure_logging
from .services.autonomy import ensure_policy
from .services.saas import seed_saas
from .services.security import seed_all_workspaces
from .services.settings import seed_settings

logger = logging.getLogger(__name__)


def _client_identity(request: Request, *, trust_proxy: bool) -> str:
    if trust_proxy:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip() or "unknown"
        real_ip = request.headers.get("x-real-ip", "").strip()
        if real_ip:
            return real_ip
    return getattr(request.client, "host", None) or "unknown"


def create_app(db_path: str | Path | None = None, llm=None) -> FastAPI:
    config = get_config()
    configure_logging(config.log_format)
    if config.is_production and not config.allow_anonymous_default:
        logger.info("Production mode: anonymous default-workspace access is disabled.")

    app = FastAPI(
        title="Agentics OS",
        version=config.version,
        description="Local-first AI company operating system.",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )

    # A caller-supplied db_path (tests, embedded use) always means SQLite. The
    # PostgreSQL URL only applies when the app builds its own database.
    if db_path is not None:
        database = Database(db_path)
    else:
        database = create_database(url=config.database_url or None, default_path=config.db_path)

    database.init(backup_before_migration=config.backup_before_migration)
    seed_agents(database)
    seed_departments(database)
    seed_saas(database)
    seed_all_workspaces(database)
    with database.session() as conn:
        seed_settings(conn)
        ensure_policy(conn, "default")

    app.state.db = database
    app.state.llm_override = llm
    app.state.allow_anonymous_default = config.allow_anonymous_default
    app.state.billing_mode = config.billing_mode
    app.state.environment = config.environment
    app.state.trust_proxy_headers = config.trust_proxy_headers
    app.state.cookie_name = config.cookie_name
    app.state.cookie_secure = config.cookie_secure
    app.state.cookie_samesite = config.cookie_samesite
    app.state.rate_limit_backend = config.rate_limit_backend
    app.state.hsts_seconds = config.hsts_seconds

    for router in (
        routes_health.router,
        routes_auth.router,
        routes_workspaces.router,
        routes_billing.router,
        routes_overview.router,
        routes_command_center.router,
        routes_agents.router,
        routes_objectives.router,
        routes_tasks.router,
        routes_approvals.router,
        routes_activity.router,
        routes_leadflow.router,
        routes_leads.router,
        routes_adi.router,
        routes_jobs.router,
        routes_business.router,
        routes_integrations.router,
        routes_outcomes.router,
        routes_executive.router,
        routes_execution.router,
        routes_automation.router,
        routes_inquiries.router,
        routes_memory.router,
        routes_settings.router,
        routes_security.router,
    ):
        app.include_router(router, prefix="/api")

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request, exc):
        """Return validation errors without echoing submitted values.

        Pydantic normally includes the raw input in each error. That could echo
        passwords or API keys back to a client, so only location, message and
        type are returned.
        """

        details = []
        for error in exc.errors():
            details.append(
                {
                    "loc": list(error.get("loc", [])),
                    "msg": str(error.get("msg", "Invalid value.")),
                    "type": str(error.get("type", "value_error")),
                }
            )
        return JSONResponse(status_code=422, content={"detail": details})

    def _apply_headers(response, request_id: str, *, include_csp: bool = True):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("X-Request-ID", request_id)
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if include_csp:
            # The SPA ships its own scripts/styles; no third-party origins are
            # required. Inline styles are used by the existing UI.
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data: https:; "
                "style-src 'self' 'unsafe-inline'; script-src 'self'; "
                "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
            )
        if app.state.hsts_seconds > 0:
            response.headers.setdefault(
                "Strict-Transport-Security",
                f"max-age={int(app.state.hsts_seconds)}; includeSubDomains",
            )
        return response

    @app.middleware("http")
    async def observability_and_limit(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        REQUEST_ID.set(request_id)
        request.state.request_id = request_id

        from .services import rate_limit

        path = request.url.path
        if request.method == "POST" and path in (
            "/api/auth/login",
            "/api/auth/register",
            "/api/auth/password",
        ):
            if rate_limit.enabled():
                client = _client_identity(request, trust_proxy=app.state.trust_proxy_headers)
                allowed, retry_after = rate_limit.check(
                    f"auth:{client}",
                    limit=rate_limit.auth_limit(),
                    window_seconds=60,
                    db=app.state.db,
                    backend=app.state.rate_limit_backend,
                )
                if not allowed:
                    response = JSONResponse(
                        status_code=429,
                        content={"detail": "Too many authentication attempts. Please retry shortly."},
                        headers={"Retry-After": str(retry_after)},
                    )
                    return _apply_headers(response, request_id)

        started = time.monotonic()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception(
                "Unhandled request error",
                extra={"method": request.method, "path": path, "request_id": request_id},
            )
            raise
        duration_ms = round((time.monotonic() - started) * 1000, 1)
        response = _apply_headers(response, request_id)
        logger.info(
            "%s %s %s",
            request.method,
            path,
            response.status_code,
            extra={
                "method": request.method,
                "path": path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
                "request_id": request_id,
                "client": _client_identity(request, trust_proxy=app.state.trust_proxy_headers),
            },
        )
        return response

    # Add CORS last so it is the outermost middleware: preflight and early
    # rate-limit responses still carry the correct CORS headers.
    if config.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(config.cors_origins),
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["X-Request-ID"],
        )

    frontend_dir = config.frontend_dir
    if frontend_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(frontend_dir)), name="static")

        @app.get("/", include_in_schema=False)
        def index():
            return FileResponse(frontend_dir / "index.html")

        @app.get("/favicon.svg", include_in_schema=False)
        def favicon():
            candidate = frontend_dir / "favicon.svg"
            if candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(frontend_dir / "index.html")

    logger.info(
        "Agentics OS %s initialised (dialect=%s, env=%s)",
        config.version,
        database.dialect,
        config.environment,
    )
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    cfg = get_config()
    uvicorn.run(app, host=cfg.host, port=cfg.port)
