"""Phase 10: Security, Privacy & Trust Center.

Every test here exercises real backend code against a temporary SQLite
database. There are no network calls, no fabricated security scores and no
penetration-test claims. Secret values are asserted to be absent from every
response and from stored audit rows.
"""

from __future__ import annotations

from backend.database import fetch_all, fetch_one
from backend.services import integrations as integrations_service
from backend.services import security as security_service


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register_ok(
    client,
    *,
    email: str = "owner@example.com",
    password: str = "Secret123",
    name: str = "Owner",
    workspace_name: str = "Acme Corp",
) -> dict:
    response = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": password,
            "name": name,
            "workspace_name": workspace_name,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def login_ok(client, *, email: str, password: str, workspace_id: str | None = None) -> dict:
    payload = {"email": email, "password": password}
    if workspace_id:
        payload["workspace_id"] = workspace_id
    response = client.post("/api/auth/login", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def join_workspace(client, owner_token: str, workspace_id: str, email: str, user_token: str, role: str) -> dict:
    invited = client.post(
        f"/api/workspaces/{workspace_id}/members",
        headers=bearer(owner_token),
        json={"email": email, "role": role},
    )
    assert invited.status_code == 201, invited.text
    switched = client.post(
        f"/api/workspaces/{workspace_id}/switch", headers=bearer(user_token)
    )
    assert switched.status_code == 200, switched.text
    return switched.json()


# ---------------------------------------------------------------------------
# Seeding, overview and honest assessment
# ---------------------------------------------------------------------------


def test_overview_is_seeded_and_never_invents_a_penetration_test(client):
    data = register_ok(client)
    headers = bearer(data["token"])

    response = client.get("/api/security/overview", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["workspace_id"] == data["workspace_id"]
    assert body["assessment"]["method"] == "automated_tests_only"
    assert body["assessment"]["penetration_test_performed"] is False
    assert "no penetration test" in body["assessment"]["disclaimer"].lower()
    assert set(body["assessment"]) == {
        "method",
        "penetration_test_performed",
        "disclaimer",
    }
    assert body["audit_chain"]["valid"] is True
    assert body["audit_chain"]["entries"] >= 1

    # Initial ratings requested by the brief are preserved as starting points.
    threats = client.get("/api/security/threats", headers=headers).json()["threats"]
    by_component = {item["component"]: item for item in threats}
    assert by_component["login"]["risk_rating"] == "high"
    assert by_component["contact_form"]["risk_rating"] == "high"
    assert by_component["file_upload"]["risk_rating"] == "medium"
    assert by_component["admin_panel"]["risk_rating"] == "high"
    assert by_component["contact_form"]["test_status"] == "not_tested"
    for item in threats:
        assert item["test_status"] in {"not_tested", "partial", "tested"}

    assets = client.get("/api/security/data-assets", headers=headers).json()["assets"]
    assert assets
    assert {item["classification"] for item in assets} <= {
        "public",
        "internal",
        "confidential",
        "restricted",
    }
    assert any(item["name"] == "User accounts" and item["contains_personal_data"] for item in assets)

    settings = client.get("/api/security/settings", headers=headers).json()
    assert "gdpr" in settings["privacy_frameworks"]
    assert settings["legal_disclaimer"]

    # Security headers are applied by the shared middleware.
    assert response.headers.get("x-content-type-options") == "nosniff"
    assert response.headers.get("x-frame-options") == "DENY"
    assert "default-src 'self'" in response.headers.get("content-security-policy", "")


def test_security_routes_reject_anonymous_access_even_in_development(app):
    from fastapi.testclient import TestClient

    with TestClient(app) as anonymous:
        for path in (
            "/api/security/overview",
            "/api/security/threats",
            "/api/security/events",
            "/api/security/audit/verify",
            "/api/security/secrets",
            "/api/auth/sessions",
        ):
            response = anonymous.get(path)
            assert response.status_code == 401, f"{path} leaked anonymous access: {response.text}"


# ---------------------------------------------------------------------------
# Password hashing, token storage and authentication events
# ---------------------------------------------------------------------------


def test_passwords_and_tokens_are_hashed_and_failures_are_audited(app, client):
    data = register_ok(client, email="hash@example.com", password="StrongPass123")
    token = data["token"]

    with app.state.db.session() as conn:
        user = fetch_one(conn, "SELECT * FROM users WHERE email = ?", ("hash@example.com",))
        session = fetch_one(conn, "SELECT * FROM sessions WHERE user_id = ?", (user["id"],))
    assert user["password_hash"].startswith("pbkdf2_sha256$")
    assert "StrongPass123" not in user["password_hash"]
    assert session["token_hash"] != token
    assert len(session["token_hash"]) == 64

    failed = client.post(
        "/api/auth/login",
        json={"email": "hash@example.com", "password": "WrongPassword123"},
        headers={"User-Agent": "phase10-test"},
    )
    assert failed.status_code == 401
    assert "traceback" not in failed.text.lower()

    with app.state.db.session() as conn:
        events = fetch_all(
            conn,
            "SELECT * FROM security_events WHERE workspace_id = ? AND event_type = 'auth.login_failed'",
            (data["workspace_id"],),
        )
    assert events, "a failed login must be recorded"
    assert all("WrongPassword123" not in (row["message"] or "") for row in events)
    assert all("WrongPassword123" not in (row["metadata_json"] or "") for row in events)

    chain = client.get("/api/security/audit/verify", headers=bearer(token)).json()
    assert chain["valid"] is True


# ---------------------------------------------------------------------------
# Sessions and revocation
# ---------------------------------------------------------------------------


def test_session_listing_never_returns_tokens_and_revoke_others_works(app, client):
    data = register_ok(client)
    other = login_ok(client, email="owner@example.com", password="Secret123")

    listing = client.get("/api/auth/sessions", headers=bearer(data["token"]))
    assert listing.status_code == 200, listing.text
    sessions = listing.json()["sessions"]
    assert len(sessions) >= 2
    assert sum(1 for item in sessions if item["current"]) == 1
    for item in sessions:
        assert "token" not in item
        assert "token_hash" not in item
        assert item["status"] in {"active", "revoked", "expired"}

    revoked = client.post(
        "/api/auth/sessions/revoke-others", headers=bearer(data["token"])
    )
    assert revoked.status_code == 200
    assert revoked.json()["revoked"] >= 1

    # The other token is rejected; the caller's session still works.
    assert client.get("/api/auth/me", headers=bearer(other["token"])).status_code == 401
    assert client.get("/api/auth/me", headers=bearer(data["token"])).status_code == 200


def test_expired_session_is_rejected_and_reported(app, client):
    data = register_ok(client, email="expiry@example.com")
    login_ok(client, email="expiry@example.com", password="Secret123")

    # Force every stored session for this user into the past.
    with app.state.db.session() as conn:
        conn.execute(
            "UPDATE sessions SET expires_at = ? WHERE user_id = ?",
            ("2000-01-01T00:00:00+00:00", data["user"]["id"]),
        )

    assert client.get("/api/auth/me", headers=bearer(data["token"])).status_code == 401

    # A fresh login still works and the listing reports the stale ones as expired.
    fresh = login_ok(client, email="expiry@example.com", password="Secret123")
    listing = client.get("/api/auth/sessions", headers=bearer(fresh["token"]))
    assert listing.status_code == 200
    statuses = [item["status"] for item in listing.json()["sessions"]]
    assert "expired" in statuses
    assert "active" in statuses


def test_password_change_revokes_other_sessions(app, client):
    data = register_ok(client, email="change@example.com")
    second = login_ok(client, email="change@example.com", password="Secret123")

    changed = client.post(
        "/api/auth/password",
        headers=bearer(data["token"]),
        json={"current_password": "Secret123", "new_password": "BrandNew456"},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["revoked_sessions"] >= 1

    assert client.get("/api/auth/me", headers=bearer(second["token"])).status_code == 401
    assert client.get("/api/auth/me", headers=bearer(data["token"])).status_code == 200

    assert client.post(
        "/api/auth/login",
        json={"email": "change@example.com", "password": "Secret123"},
    ).status_code == 401
    assert client.post(
        "/api/auth/login",
        json={"email": "change@example.com", "password": "BrandNew456"},
    ).status_code == 200

    with app.state.db.session() as conn:
        events = fetch_all(
            conn,
            "SELECT * FROM security_events WHERE workspace_id = ? AND event_type = 'auth.password_changed'",
            (data["workspace_id"],),
        )
    assert events


# ---------------------------------------------------------------------------
# Roles, privilege escalation and workspace isolation
# ---------------------------------------------------------------------------


def test_client_role_is_denied_security_and_write_permissions(client):
    owner = register_ok(client, email="owner@example.com", workspace_name="Owner Co")
    client_user = register_ok(
        client, email="client@example.com", name="Client", workspace_name="Client Co"
    )
    switched = join_workspace(
        client,
        owner["token"],
        owner["workspace_id"],
        "client@example.com",
        client_user["token"],
        "client",
    )
    client_headers = bearer(switched["token"])

    me = client.get("/api/auth/me", headers=client_headers).json()
    assert me["role"] == "client"

    denied = [
        client.get("/api/security/overview", headers=client_headers),
        client.get("/api/security/secrets", headers=client_headers),
        client.post(
            "/api/security/privacy/requests",
            headers=client_headers,
            json={"kind": "export", "subject_email": "someone@example.com"},
        ),
        client.patch(
            "/api/security/settings",
            headers=client_headers,
            json={"session_timeout_days": 7},
        ),
        client.post(
            "/api/workers",
            headers=client_headers,
            json={"name": "forbidden-worker"},
        ),
        client.post(
            "/api/leads",
            headers=client_headers,
            json={"name": "Forbidden Lead"},
        ),
    ]
    assert [response.status_code for response in denied] == [403, 403, 403, 403, 403, 403]

    # A member can read security records but cannot mutate security settings.
    member = register_ok(
        client, email="member@example.com", name="Member", workspace_name="Member Co"
    )
    joined = join_workspace(
        client,
        owner["token"],
        owner["workspace_id"],
        "member@example.com",
        member["token"],
        "member",
    )
    member_headers = bearer(joined["token"])
    assert client.get("/api/security/overview", headers=member_headers).status_code == 200
    assert client.get("/api/security/secrets", headers=member_headers).status_code == 403
    assert client.patch(
        "/api/security/settings",
        headers=member_headers,
        json={"session_timeout_days": 7},
    ).status_code == 403
    assert client.post(
        "/api/workers",
        headers=member_headers,
        json={"name": "member-worker"},
    ).status_code == 403


def test_security_records_are_workspace_scoped(client):
    workspace_a = register_ok(client, email="a@example.com", workspace_name="Alpha Co")
    workspace_b = register_ok(client, email="b@example.com", workspace_name="Beta Co")
    a = bearer(workspace_a["token"])
    b = bearer(workspace_b["token"])

    asset = client.post(
        "/api/security/data-assets",
        headers=a,
        json={"name": "Alpha secret inventory", "classification": "restricted"},
    )
    assert asset.status_code == 201, asset.text
    asset_id = asset.json()["id"]

    policy = client.post(
        "/api/security/retention/policies",
        headers=a,
        json={"name": "Alpha retention", "target_table": "activities", "retention_days": 30},
    )
    assert policy.status_code == 201, policy.text
    policy_id = policy.json()["id"]

    request = client.post(
        "/api/security/privacy/requests",
        headers=a,
        json={"kind": "export", "subject_email": "subject@example.com"},
    )
    assert request.status_code == 201, request.text
    request_id = request.json()["id"]

    secret = client.post(
        "/api/security/secrets",
        headers=a,
        json={"name": "Alpha key", "reference": "ALPHA_TEST_KEY"},
    )
    assert secret.status_code == 201, secret.text

    # Workspace B cannot see or mutate any workspace A record by id.
    assert client.patch(
        f"/api/security/data-assets/{asset_id}",
        headers=b,
        json={"classification": "public"},
    ).status_code == 404
    assert client.post(
        f"/api/security/retention/policies/{policy_id}/run",
        headers=b,
        json={"dry_run": True},
    ).status_code == 404
    assert client.get(f"/api/security/privacy/requests/{request_id}", headers=b).status_code == 404
    assert client.post(
        f"/api/security/privacy/requests/{request_id}/execute", headers=b
    ).status_code == 404

    assert asset_id not in {
        item["id"] for item in client.get("/api/security/data-assets", headers=b).json()["assets"]
    }
    assert policy_id not in {
        item["id"]
        for item in client.get("/api/security/retention/policies", headers=b).json()["policies"]
    }
    assert request_id not in {
        item["id"]
        for item in client.get("/api/security/privacy/requests", headers=b).json()["requests"]
    }
    assert "ALPHA_TEST_KEY" not in {
        item["reference"] for item in client.get("/api/security/secrets", headers=b).json()["secrets"]
    }


# ---------------------------------------------------------------------------
# Injection, XSS and upload validation
# ---------------------------------------------------------------------------


def test_sql_injection_and_xss_payloads_are_stored_as_inert_data(app, client):
    data = register_ok(client)
    headers = bearer(data["token"])
    injected = "Robert'); DROP TABLE users;-- <img src=x onerror=alert(1)>"
    created = client.post(
        "/api/security/data-assets",
        headers=headers,
        json={"name": injected, "classification": "internal"},
    )
    assert created.status_code == 201, created.text

    assets = client.get("/api/security/data-assets", headers=headers).json()["assets"]
    stored = next(item for item in assets if item["id"] == created.json()["id"])
    assert stored["name"] == injected

    # Query-parameter injection must not alter the schema or return foreign rows.
    events = client.get(
        "/api/security/events",
        headers=headers,
        params={"event_type": "' OR 1=1 --", "severity": "warning"},
    )
    assert events.status_code == 200
    assert events.json()["events"] == []

    with app.state.db.session() as conn:
        assert fetch_one(conn, "SELECT COUNT(*) AS c FROM users")["c"] >= 1
        assert fetch_one(conn, "SELECT COUNT(*) AS c FROM data_assets WHERE id = ?", (created.json()["id"],))[
            "c"
        ] == 1


def test_upload_validator_and_payment_card_scanning(client):
    assert security_service.validate_file_upload("invoice.pdf", "application/pdf", 1024)["allowed"]
    assert security_service.validate_file_upload("../secret.pdf", "application/pdf", 10)["allowed"] is False
    assert security_service.validate_file_upload("payload.exe", "application/octet-stream", 10)["allowed"] is False
    assert security_service.validate_file_upload("image.png", "text/plain", 10)["allowed"] is False
    assert security_service.validate_file_upload("large.pdf", "application/pdf", security_service.UPLOAD_MAX_BYTES + 1)[
        "allowed"
    ] is False

    scan = security_service.scan_for_payment_card_data("card 4111 1111 1111 1111 cvv: 123")
    assert scan["matches"] >= 1
    assert "4111" not in str(scan)

    data = register_ok(client)
    response = client.post(
        "/api/security/privacy/requests",
        headers=bearer(data["token"]),
        json={
            "kind": "deletion",
            "subject_email": "subject@example.com",
            "notes": "please remove card 4111111111111111",
        },
    )
    assert response.status_code == 409
    assert "4111111111111111" not in response.text


# ---------------------------------------------------------------------------
# Retention, backup expiry and audit integrity
# ---------------------------------------------------------------------------


def test_retention_whitelist_dry_run_and_audit_preservation(app, client):
    data = register_ok(client)
    headers = bearer(data["token"])
    workspace_id = data["workspace_id"]

    with app.state.db.session() as conn:
        conn.execute(
            """
            INSERT INTO activities (type, message, metadata, created_at, workspace_id)
            VALUES ('old.event', 'very old activity', '{}', '2020-01-01T00:00:00+00:00', ?)
            """,
            (workspace_id,),
        )
        before_events = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM security_events WHERE workspace_id = ?",
            (workspace_id,),
        )["c"]

    for target in ("security_events", "privacy_request_events", "credential_access_events", "users"):
        rejected = client.post(
            "/api/security/retention/policies",
            headers=headers,
            json={"name": f"bad {target}", "target_table": target, "retention_days": 30},
        )
        assert rejected.status_code == 409, f"{target} must not be a retention target"

    policy = client.post(
        "/api/security/retention/policies",
        headers=headers,
        json={
            "name": "Activity cleanup",
            "target_table": "activities",
            "retention_days": 30,
        },
    )
    assert policy.status_code == 201, policy.text
    policy_id = policy.json()["id"]

    preview = client.post(
        f"/api/security/retention/policies/{policy_id}/run",
        headers=headers,
        json={"dry_run": True},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["matched"] >= 1
    assert preview.json()["affected"] == 0

    executed = client.post(
        f"/api/security/retention/policies/{policy_id}/run",
        headers=headers,
        json={"dry_run": False},
    )
    assert executed.status_code == 200, executed.text
    assert executed.json()["affected"] >= 1

    with app.state.db.session() as conn:
        remaining = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM activities WHERE workspace_id = ? AND message = 'very old activity'",
            (workspace_id,),
        )["c"]
        after_events = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM security_events WHERE workspace_id = ?",
            (workspace_id,),
        )["c"]
    assert remaining == 0
    assert after_events >= before_events, "retention must never delete audit events"
    assert client.get("/api/security/audit/verify", headers=headers).json()["valid"] is True


def test_backup_expiry_is_a_read_only_plan_by_default(client):
    data = register_ok(client)
    headers = bearer(data["token"])

    from backend.database import utc_now

    with client.app.state.db.session() as conn:
        conn.execute(
            """
            INSERT INTO backups (id, workspace_id, file_path, size_bytes, created_at)
            VALUES ('old-backup', ?, 'outside/data/old-backup.db', 100, '2020-01-01T00:00:00+00:00')
            """,
            (data["workspace_id"],),
        )

    plan = client.get(
        "/api/security/retention/backups/expiry", headers=headers, params={"older_than_days": 30}
    )
    assert plan.status_code == 200, plan.text
    body = plan.json()
    assert body["delete_files"] is False
    assert body["removed_files"] == 0
    assert body["count"] >= 1
    assert any(item["id"] == "old-backup" for item in body["records"])
    assert "external storage" in body["note"].lower()


def test_audit_chain_detects_tampering(app, client):
    data = register_ok(client)
    headers = bearer(data["token"])
    assert client.get("/api/security/audit/verify", headers=headers).json()["valid"] is True

    with app.state.db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT id FROM security_events WHERE workspace_id = ? ORDER BY id ASC LIMIT 1",
            (data["workspace_id"],),
        )
        conn.execute(
            "UPDATE security_events SET message = 'tampered evidence' WHERE id = ?",
            (row["id"],),
        )

    result = client.get("/api/security/audit/verify", headers=headers).json()
    assert result["valid"] is False
    assert result["broken_at"] is not None


# ---------------------------------------------------------------------------
# Privacy export, deletion and legal holds
# ---------------------------------------------------------------------------


def _insert_lead(app, workspace_id: str, lead_id: str, email: str, name: str) -> None:
    with app.state.db.session() as conn:
        conn.execute(
            """
            INSERT INTO leads (id, workspace_id, name, contact_email, created_at, updated_at)
            VALUES (?, ?, ?, ?, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')
            """,
            (lead_id, workspace_id, name, email),
        )


def test_privacy_export_and_deletion_are_scoped_and_strip_secrets(app, client):
    workspace_a = register_ok(client, email="a@example.com", workspace_name="Alpha Co")
    workspace_b = register_ok(client, email="b@example.com", workspace_name="Beta Co")
    a = bearer(workspace_a["token"])
    subject = "subject@example.com"

    _insert_lead(app, workspace_a["workspace_id"], "lead-a", subject, "Alpha Subject")
    _insert_lead(app, workspace_b["workspace_id"], "lead-b", subject, "Beta Subject")

    export_request = client.post(
        "/api/security/privacy/requests",
        headers=a,
        json={"kind": "export", "subject_email": subject},
    )
    assert export_request.status_code == 201, export_request.text
    export_id = export_request.json()["id"]
    assert client.post(
        f"/api/security/privacy/requests/{export_id}/decision",
        headers=a,
        json={"decision": "approve"},
    ).status_code == 200

    exported = client.post(
        f"/api/security/privacy/requests/{export_id}/execute", headers=a
    )
    assert exported.status_code == 200, exported.text
    detail = client.get(f"/api/security/privacy/requests/{export_id}", headers=a).json()
    assert detail["status"] == "completed"
    assert detail["has_export"] is True
    assert detail["export"]["counts"]["leads"] == 1
    assert detail["export"]["sections"]["leads"][0]["id"] == "lead-a"
    serialized = str(detail["export"])
    assert "password_hash" not in serialized
    assert "token_hash" not in serialized
    assert "lead-b" not in serialized

    deletion = client.post(
        "/api/security/privacy/requests",
        headers=a,
        json={"kind": "deletion", "subject_email": subject},
    )
    assert deletion.status_code == 201, deletion.text
    deletion_id = deletion.json()["id"]
    assert client.post(
        f"/api/security/privacy/requests/{deletion_id}/decision",
        headers=a,
        json={"decision": "approve"},
    ).status_code == 200
    assert client.post(
        f"/api/security/privacy/requests/{deletion_id}/execute", headers=a
    ).status_code == 200

    with app.state.db.session() as conn:
        assert fetch_one(conn, "SELECT id FROM leads WHERE id = 'lead-a'") is None
        assert fetch_one(conn, "SELECT id FROM leads WHERE id = 'lead-b'") is not None

    history = client.get(f"/api/security/privacy/requests/{deletion_id}", headers=a).json()
    assert history["status"] == "completed"
    assert {event["event_type"] for event in history["events"]} >= {
        "created",
        "decision_approve",
        "deletion_completed",
    }
    assert client.get("/api/security/audit/verify", headers=a).json()["valid"] is True


def test_legal_hold_blocks_deletion_execution(client):
    data = register_ok(client)
    headers = bearer(data["token"])
    request = client.post(
        "/api/security/privacy/requests",
        headers=headers,
        json={
            "kind": "deletion",
            "subject_email": "held@example.com",
            "legal_hold": True,
        },
    )
    assert request.status_code == 201, request.text
    blocked = client.post(
        f"/api/security/privacy/requests/{request.json()['id']}/execute", headers=headers
    )
    assert blocked.status_code == 409
    assert "legal hold" in blocked.text.lower()


# ---------------------------------------------------------------------------
# Secrets, exposure detection and credential access auditing
# ---------------------------------------------------------------------------


def test_secret_values_are_never_returned_or_audited(app, client, monkeypatch):
    value = "SuperSecretValue123456"
    monkeypatch.setenv("PHASE10_SECRET_KEY", value)
    data = register_ok(client, email="secrets@example.com")
    headers = bearer(data["token"])

    created = client.post(
        "/api/security/secrets",
        headers=headers,
        json={"name": "Provider key", "reference": "PHASE10_SECRET_KEY", "kind": "provider"},
    )
    assert created.status_code == 201, created.text
    assert value not in created.text
    assert created.json()["masked_value"] == "••••••••"
    assert created.json()["configured"] is True

    listing = client.get("/api/security/secrets", headers=headers)
    assert listing.status_code == 200
    assert value not in listing.text

    # Store the real value in workspace text to prove the scanner reports a
    # count only, never the matched value.
    with app.state.db.session() as conn:
        conn.execute(
            """
            INSERT INTO activities (type, message, metadata, created_at, workspace_id)
            VALUES ('test.leak', ?, '{}', '2026-01-01T00:00:00+00:00', ?)
            """,
            (f"leaked {value}", data["workspace_id"]),
        )

    check = client.post(
        f"/api/security/secrets/{created.json()['id']}/exposure-check", headers=headers
    )
    assert check.status_code == 200, check.text
    assert check.json()["matches"] >= 1
    assert value not in check.text
    assert any(location["source"] == "activities" for location in check.json()["locations"])

    environment = client.get("/api/security/secrets/validate-env", headers=headers)
    assert environment.status_code == 200
    assert environment.json()["values_returned"] is False
    assert value not in environment.text

    with app.state.db.session() as conn:
        events = fetch_all(
            conn,
            "SELECT message, metadata_json FROM security_events WHERE workspace_id = ?",
            (data["workspace_id"],),
        )
    assert value not in str(events)


def test_integration_credentials_are_referenced_and_audited(client, monkeypatch):
    value = "IntegrationTokenValue789"
    monkeypatch.setenv("PHASE10_INTEGRATION_TOKEN", value)
    captured: dict = {}

    class FakeResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return None

        def get(self, url, headers=None):
            captured["url"] = url
            captured["headers"] = headers or {}
            return FakeResponse()

    monkeypatch.setattr(integrations_service.httpx, "Client", FakeClient)

    data = register_ok(client, email="integration@example.com")
    headers = bearer(data["token"])
    created = client.post(
        "/api/integrations",
        headers=headers,
        json={
            "name": "Audited webhook",
            "kind": "webhook",
            "config": {"health_url": "https://example.invalid/health"},
            "credential_env": "PHASE10_INTEGRATION_TOKEN",
        },
    )
    assert created.status_code == 201, created.text
    assert value not in created.text
    assert created.json()["credential_env"] == "PHASE10_INTEGRATION_TOKEN"

    checked = client.post(
        f"/api/integrations/{created.json()['id']}/check", headers=headers
    )
    assert checked.status_code == 200, checked.text
    assert captured["headers"]["Authorization"] == f"Bearer {value}"

    activity = client.get(
        "/api/security/secrets/credential-access", headers=headers
    ).json()["events"]
    assert activity
    entry = next(item for item in activity if item["reference"] == "PHASE10_INTEGRATION_TOKEN")
    assert entry["context"] == "integration.health_probe"
    assert entry["outcome"] == "used"
    assert entry["actor_user_id"] == data["user"]["id"]

    listing = client.get("/api/integrations", headers=headers)
    assert value not in listing.text


# ---------------------------------------------------------------------------
# Threat map, reports and worker authorization
# ---------------------------------------------------------------------------


def test_threat_updates_and_reports_stay_honest(client):
    data = register_ok(client)
    headers = bearer(data["token"])
    threats = client.get("/api/security/threats", headers=headers).json()["threats"]
    threat = next(item for item in threats if item["component"] == "login")

    updated = client.patch(
        f"/api/security/threats/{threat['id']}",
        headers=headers,
        json={
            "remediation_status": "in_progress",
            "remediation_notes": "MFA design drafted; not implemented.",
            "assessed": True,
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["remediation_status"] == "in_progress"
    assert updated.json()["test_status"] in {"not_tested", "partial", "tested"}

    report = client.post(
        "/api/security/reports", headers=headers, json={"report_type": "posture"}
    )
    assert report.status_code == 201, report.text
    summary = report.json()["summary"]
    assert summary["assessment_method"] == "automated_tests_only"
    assert summary["penetration_test_performed"] is False
    assert "score" not in summary
    assert summary["limitations"]

    rejected = client.post(
        "/api/security/reports", headers=headers, json={"report_type": "penetration"}
    )
    assert rejected.status_code == 422


def test_worker_registration_requires_platform_write(client):
    owner = register_ok(client, email="owner@example.com", workspace_name="Owner Co")
    viewer = register_ok(client, email="viewer@example.com", workspace_name="Viewer Co")
    joined = join_workspace(
        client,
        owner["token"],
        owner["workspace_id"],
        "viewer@example.com",
        viewer["token"],
        "viewer",
    )
    viewer_headers = bearer(joined["token"])

    assert client.get("/api/workers", headers=viewer_headers).status_code == 200
    assert client.post(
        "/api/workers", headers=viewer_headers, json={"name": "viewer-worker"}
    ).status_code == 403

    registered = client.post(
        "/api/workers", headers=bearer(owner["token"]), json={"name": "owner-worker"}
    )
    assert registered.status_code == 201, registered.text
    worker_id = registered.json()["id"]

    assert client.post(
        f"/api/workers/{worker_id}/status",
        headers=viewer_headers,
        json={"status": "offline"},
    ).status_code == 403
