"""Phase 9: production auth, cookie sessions, rate limiting and hardening.

These tests verify the fail-closed production defaults and the additive
same-origin cookie session. They do not make any network calls or require a
real PostgreSQL server.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.config import get_config
from backend.main import create_app
from backend.services import rate_limit


def _clear_config_cache() -> None:
    get_config.cache_clear()


def test_cookie_session_is_set_and_allows_me_and_logout(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTICS_COOKIE_SECURE", "true")
    monkeypatch.setenv("AGENTICS_SESSION_COOKIE", "agentics_session")
    monkeypatch.setenv("AGENTICS_COOKIE_SAMESITE", "lax")
    _clear_config_cache()
    try:
        app = create_app(db_path=tmp_path / "cookie.db")
        # HTTPS base URL so the Secure cookie is stored and replayed by the client.
        with TestClient(app, base_url="https://testserver") as client:
            response = client.post(
                "/api/auth/register",
                json={
                    "email": "cookie@example.com",
                    "password": "Secret123",
                    "name": "Cookie",
                    "workspace_name": "Cookie Co",
                },
            )
            assert response.status_code == 201
            set_cookie = response.headers.get("set-cookie", "")
            assert "agentics_session=" in set_cookie
            assert "HttpOnly" in set_cookie
            assert "Secure" in set_cookie
            assert "samesite=lax" in set_cookie.lower()
            assert "Path=/" in set_cookie
            assert "agentics_session" in client.cookies

            # Cookie alone (no Authorization header) authenticates /me.
            me = client.get("/api/auth/me")
            assert me.status_code == 200
            body = me.json()
            assert body["authenticated"] is True
            assert body["user"]["email"] == "cookie@example.com"

            # Logout revokes the session and clears the cookie.
            out = client.post("/api/auth/logout")
            assert out.status_code == 200
            assert out.json()["logged_out"] is True
            assert "agentics_session" not in client.cookies
            after = client.get("/api/auth/me")
            assert after.status_code == 200
            assert after.json()["authenticated"] is False
    finally:
        _clear_config_cache()


def test_production_mode_disables_anonymous_default_even_if_env_allows(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTICS_ENV", "production")
    monkeypatch.setenv("AGENTICS_ALLOW_ANONYMOUS_DEFAULT", "true")
    _clear_config_cache()
    try:
        app = create_app(db_path=tmp_path / "prod.db")
        with TestClient(app) as client:
            me = client.get("/api/auth/me")
            assert me.status_code == 200
            body = me.json()
            assert body["authenticated"] is False
            assert body["anonymous"] is False
            assert body["workspace_id"] is None

            denied = client.get("/api/overview")
            assert denied.status_code == 401
    finally:
        _clear_config_cache()


def test_security_headers_and_request_id_present(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTICS_HSTS_SECONDS", "31536000")
    _clear_config_cache()
    try:
        app = create_app(db_path=tmp_path / "headers.db")
        with TestClient(app) as client:
            response = client.get("/api/health")
            assert response.status_code == 200
            headers = response.headers
            assert headers.get("x-content-type-options") == "nosniff"
            assert headers.get("x-frame-options") == "DENY"
            assert headers.get("referrer-policy") == "no-referrer"
            assert "camera=()" in headers.get("permissions-policy", "")
            assert "default-src 'self'" in headers.get("content-security-policy", "")
            assert "max-age=31536000" in headers.get("strict-transport-security", "")
            request_id = headers.get("x-request-id")
            assert request_id
            # Client-provided request id is echoed.
            echoed = client.get("/api/health", headers={"X-Request-ID": "req-fixed-123"})
            assert echoed.headers.get("x-request-id") == "req-fixed-123"
    finally:
        _clear_config_cache()


def test_cors_headers_for_configured_origin(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTICS_CORS_ORIGINS", "https://app.example.com,https://admin.example.com")
    _clear_config_cache()
    try:
        app = create_app(db_path=tmp_path / "cors.db")
        with TestClient(app) as client:
            response = client.options(
                "/api/auth/login",
                headers={
                    "Origin": "https://app.example.com",
                    "Access-Control-Request-Method": "POST",
                },
            )
            assert response.status_code in (200, 204)
            assert response.headers.get("access-control-allow-origin") == "https://app.example.com"
            assert response.headers.get("access-control-allow-credentials") == "true"

            blocked = client.options(
                "/api/auth/login",
                headers={
                    "Origin": "https://evil.example.com",
                    "Access-Control-Request-Method": "POST",
                },
            )
            # Disallowed origin should not be echoed as allowed.
            assert blocked.headers.get("access-control-allow-origin") != "https://evil.example.com"
    finally:
        _clear_config_cache()


def test_database_rate_limit_is_shared_across_app_instances(monkeypatch, tmp_path):
    # Two separate app instances pointed at the same SQLite DB simulate two
    # processes sharing a production database.
    db_path = tmp_path / "shared-rate.db"
    monkeypatch.setenv("AGENTICS_RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("AGENTICS_RATE_LIMIT_BACKEND", "database")
    monkeypatch.setenv("AGENTICS_AUTH_RATE_LIMIT_PER_MINUTE", "2")
    _clear_config_cache()
    try:
        app_a = create_app(db_path=db_path)
        app_b = create_app(db_path=db_path)

        with TestClient(app_a) as client_a, TestClient(app_b) as client_b:
            payload = {"email": "missing@example.com", "password": "wrong-password"}
            assert client_a.post("/api/auth/login", json=payload).status_code == 401
            assert client_b.post("/api/auth/login", json=payload).status_code == 401
            third = client_a.post("/api/auth/login", json=payload)
            assert third.status_code == 429
            assert third.json()["detail"] == "Too many authentication attempts. Please retry shortly."
            assert third.headers.get("retry-after") is not None
    finally:
        rate_limit.reset()
        _clear_config_cache()


def test_cors_headers_are_present_on_rate_limited_responses(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTICS_CORS_ORIGINS", "https://app.example.com")
    monkeypatch.setenv("AGENTICS_RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("AGENTICS_RATE_LIMIT_BACKEND", "memory")
    monkeypatch.setenv("AGENTICS_AUTH_RATE_LIMIT_PER_MINUTE", "1")
    _clear_config_cache()
    rate_limit.reset()
    try:
        app = create_app(db_path=tmp_path / "cors-limit.db")
        with TestClient(app) as client:
            payload = {"email": "missing@example.com", "password": "wrong-password"}
            headers = {"Origin": "https://app.example.com"}
            first = client.post("/api/auth/login", json=payload, headers=headers)
            assert first.status_code == 401
            second = client.post("/api/auth/login", json=payload, headers=headers)
            assert second.status_code == 429
            # CORS is outermost, so even the early rate-limit response is usable
            # by a browser from an allowed origin.
            assert second.headers.get("access-control-allow-origin") == "https://app.example.com"
    finally:
        rate_limit.reset()
        _clear_config_cache()


def test_readiness_reports_runtime_checks(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTICS_RATE_LIMIT_BACKEND", "database")
    monkeypatch.setenv("AGENTICS_ENV", "development")
    _clear_config_cache()
    try:
        app = create_app(db_path=tmp_path / "ready.db")
        with TestClient(app) as client:
            ready = client.get("/api/ready")
            assert ready.status_code == 200
            body = ready.json()
            assert body["status"] == "ready"
            checks = body["checks"]
            assert checks["database"]["ok"] is True
            assert checks["database"]["dialect"] == "sqlite"
            assert checks["database"]["migrations"] >= 17
            assert checks["queue"]["pending"] == 0
            assert checks["workers"]["auto_started"] is False
            assert checks["rate_limit"]["backend"] in ("database", "memory")
            assert "multi_instance" in checks["rate_limit"]
            assert checks["billing"]["mode"] == "simulated"
    finally:
        _clear_config_cache()