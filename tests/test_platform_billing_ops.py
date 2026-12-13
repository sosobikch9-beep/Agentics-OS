"""Phase I/J: entitlements, simulated invoices, readiness, platform overview."""

from __future__ import annotations


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register_ok(client, *, email="owner@example.com", name="Owner", workspace_name="Billing Co") -> dict:
    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": "Secret123", "name": name, "workspace_name": workspace_name},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_entitlements_follow_plan_and_custom_override(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])

    free = client.get("/api/billing/entitlements", headers=headers)
    assert free.status_code == 200, free.text
    free_body = free.json()
    assert "business.engine" in free_body["enabled"]
    assert "integration.intelligence" in free_body["enabled"]
    assert "outcome.assurance" in free_body["disabled"]
    assert "platform.distributed" in free_body["disabled"]
    items = {item["feature_key"]: item for item in free_body["entitlements"]}
    assert items["limit.members"]["source_plan"] == "free"

    # Upgrade to starter: outcome assurance becomes enabled, distributed stays off.
    started = client.post("/api/billing/subscribe", headers=headers, json={"plan_id": "starter"})
    assert started.status_code == 200, started.text
    starter = client.get("/api/billing/entitlements", headers=headers).json()
    assert "outcome.assurance" in starter["enabled"]
    assert "platform.distributed" in starter["disabled"]

    # Upgrade to growth: distributed platform becomes enabled.
    grown = client.post("/api/billing/subscribe", headers=headers, json={"plan_id": "growth"})
    assert grown.status_code == 200, grown.text
    growth = client.get("/api/billing/entitlements", headers=headers).json()
    assert "platform.distributed" in growth["enabled"]
    assert "advanced.analytics" in growth["enabled"]

    # A custom entitlement is additive and persists across plan sync.
    custom = client.post(
        "/api/billing/entitlements",
        headers=headers,
        json={"feature_key": "custom.feature", "enabled": True, "limit_value": 7},
    )
    assert custom.status_code == 200, custom.text
    assert custom.json()["enabled"] is True
    assert custom.json()["limit_value"] == 7

    refreshed = client.get("/api/billing/entitlements", headers=headers).json()
    entries = {item["feature_key"]: item for item in refreshed["entitlements"]}
    assert entries["custom.feature"]["enabled"] is True
    assert entries["custom.feature"]["limit_value"] == 7


def test_simulated_invoice_lifecycle_and_summary(client):
    owner = register_ok(client, email="inv@example.com", workspace_name="Invoice Co")
    headers = bearer(owner["token"])

    created = client.post(
        "/api/billing/invoices",
        headers=headers,
        json={"amount_cents": 2500, "currency": "usd", "description": "Monthly plan"},
    )
    assert created.status_code == 201, created.text
    invoice = created.json()
    assert invoice["amount_cents"] == 2500
    assert invoice["currency"] == "USD"
    assert invoice["status"] == "simulated"
    assert invoice["simulated"] is True
    assert invoice["provider"] == "simulated"
    assert invoice["number"].startswith("INV-")

    summary = client.get("/api/billing/invoices", headers=headers).json()
    assert summary["summary"]["invoices"] == 1
    assert summary["summary"]["simulated"] is True
    assert summary["summary"]["by_status"]["simulated"]["amount_cents"] == 2500
    assert len(summary["invoices"]) == 1

    paid = client.post(f"/api/billing/invoices/{invoice['id']}/pay", headers=headers, json={"provider_ref": "SIM-1"})
    assert paid.status_code == 200, paid.text
    assert paid.json()["status"] == "paid"
    assert paid.json()["paid_at"] is not None
    assert paid.json()["provider_ref"] == "SIM-1"

    # Idempotent second payment.
    again = client.post(f"/api/billing/invoices/{invoice['id']}/pay", headers=headers, json={})
    assert again.status_code == 200
    assert again.json()["status"] == "paid"

    # A paid invoice cannot be voided.
    void_paid = client.post(f"/api/billing/invoices/{invoice['id']}/void", headers=headers)
    assert void_paid.status_code == 409

    second = client.post(
        "/api/billing/invoices",
        headers=headers,
        json={"amount_cents": 900, "description": "Adjustment"},
    ).json()
    voided = client.post(f"/api/billing/invoices/{second['id']}/void", headers=headers)
    assert voided.status_code == 200
    assert voided.json()["status"] == "void"

    after = client.get("/api/billing/invoices", headers=headers).json()
    assert after["summary"]["paid_cents"] == 2500
    assert after["summary"]["by_status"]["void"]["count"] == 1


def test_billing_isolation_and_permissions(client):
    a = register_ok(client, email="a@example.com", workspace_name="A Bill")
    b = register_ok(client, email="b@example.com", workspace_name="B Bill")
    a_headers = bearer(a["token"])
    b_headers = bearer(b["token"])

    invoice = client.post(
        "/api/billing/invoices", headers=a_headers, json={"amount_cents": 100}
    ).json()

    assert client.get(f"/api/billing/invoices/{invoice['id']}", headers=b_headers).status_code == 404
    assert client.post(f"/api/billing/invoices/{invoice['id']}/pay", headers=b_headers, json={}).status_code == 404

    # Viewer cannot create invoices (billing.manage only).
    viewer = register_ok(client, email="viewer@example.com", name="Viewer", workspace_name="Viewer Bill")
    client.post(
        f"/api/workspaces/{a['workspace_id']}/members",
        headers=a_headers,
        json={"email": "viewer@example.com", "role": "viewer"},
    )
    switched = client.post(
        f"/api/workspaces/{a['workspace_id']}/switch", headers=bearer(viewer["token"])
    )
    assert switched.status_code == 200
    viewer_headers = bearer(switched.json()["token"])
    denied = client.post("/api/billing/invoices", headers=viewer_headers, json={"amount_cents": 100})
    assert denied.status_code == 403
    # Viewer can still read entitlements per tenant plan.
    assert client.get("/api/billing/entitlements", headers=viewer_headers).status_code == 200


def test_readiness_is_honest_about_workers_and_infrastructure(client):
    response = client.get("/api/ready")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ready"
    checks = body["checks"]
    assert checks["database"]["ok"] is True
    assert checks["workers"]["mode"] == "separate-process"
    assert checks["workers"]["auto_started"] is False
    assert checks["infrastructure"]["adapter"] == "none"
    assert checks["infrastructure"]["autoscaling_executes"] is False
    assert checks["billing"]["mode"] == "simulated"
    assert checks["rate_limit"]["enabled"] is False  # disabled in test env


def test_platform_overview_is_empty_and_honest_then_reflects_records(client):
    owner = register_ok(client, email="plat@example.com", workspace_name="Platform Co")
    headers = bearer(owner["token"])

    empty = client.get("/api/platform/overview", headers=headers)
    assert empty.status_code == 200, empty.text
    body = empty.json()
    assert body["jobs"]["pending"] == 0
    assert body["workers"]["total"] == 0
    assert body["ai"]["providers_enabled"] == 0
    assert body["ai"]["runs"] == 0
    assert body["capacity"]["adapter"] == "none"
    assert body["integrations"]["total"] == 0
    assert body["outcomes"]["total"] == 0
    assert body["business"]["assessments"] == 0

    # Add real records and confirm the overview reflects them.
    client.post(
        "/api/integrations",
        headers=headers,
        json={"name": "Manual", "kind": "manual"},
    )
    client.post(
        "/api/outcomes",
        headers=headers,
        json={"title": "Verify me", "acceptance_criteria": ["one"]},
    )
    client.post(
        "/api/business/assessments",
        headers=headers,
        json={"company_name": "Overview Co", "industry": "retail"},
    )
    client.post("/api/jobs", headers=headers, json={"job_type": "echo", "payload": {}})

    populated = client.get("/api/platform/overview", headers=headers).json()
    assert populated["jobs"]["pending"] == 1
    assert populated["integrations"]["total"] == 1
    assert populated["outcomes"]["total"] == 1
    assert populated["business"]["assessments"] == 1


def test_rate_limiter_unit(monkeypatch):
    from backend.services import rate_limit

    monkeypatch.setenv("AGENTICS_RATE_LIMIT_ENABLED", "true")
    assert rate_limit.enabled() is True
    rate_limit.reset()
    key = "test-key"

    first = rate_limit.check(key, limit=2, window_seconds=60)
    second = rate_limit.check(key, limit=2, window_seconds=60)
    third = rate_limit.check(key, limit=2, window_seconds=60)
    assert first[0] is True
    assert second[0] is True
    assert third[0] is False
    assert third[1] >= 1

    rate_limit.reset()
    assert rate_limit.check(key, limit=1, window_seconds=60)[0] is True

    monkeypatch.setenv("AGENTICS_RATE_LIMIT_ENABLED", "false")
    assert rate_limit.enabled() is False


def test_auth_rate_limit_and_security_headers(client, monkeypatch):
    from backend.services import rate_limit

    rate_limit.reset()
    monkeypatch.setenv("AGENTICS_RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("AGENTICS_AUTH_RATE_LIMIT_PER_MINUTE", "2")

    def register(email: str):
        return client.post(
            "/api/auth/register",
            json={
                "email": email,
                "password": "Secret123",
                "name": "Limit",
                "workspace_name": "Limit Co",
            },
        )

    try:
        assert register("limit1@example.com").status_code == 201
        assert register("limit2@example.com").status_code == 201
        blocked = register("limit3@example.com")
        assert blocked.status_code == 429
        assert "Retry-After" in blocked.headers
        assert int(blocked.headers["Retry-After"]) >= 1

        # Security headers are applied to normal responses too.
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.headers["X-Content-Type-Options"] == "nosniff"
        assert health.headers["X-Frame-Options"] == "DENY"
        assert health.headers["Referrer-Policy"] == "no-referrer"
    finally:
        rate_limit.reset()
