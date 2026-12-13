"""Phase G: integration intelligence and data trust."""

from __future__ import annotations

from backend.database import fetch_one


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register_ok(client, *, email="owner@example.com", workspace_name="Integrations Co") -> dict:
    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": "Secret123", "name": "Owner", "workspace_name": workspace_name},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_integration_manual_probe_stays_unknown_and_never_fakes_health(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])

    created = client.post(
        "/api/integrations",
        headers=headers,
        json={"name": "Manual CRM", "kind": "manual", "provider": "internal", "config": {"note": "x"}},
    )
    assert created.status_code == 201, created.text
    integration = created.json()
    assert integration["status"] == "configured"
    assert integration["health_status"] == "unknown"
    assert integration["credential_configured"] is False

    checked = client.post(f"/api/integrations/{integration['id']}/check", headers=headers)
    assert checked.status_code == 200, checked.text
    body = checked.json()
    # Manual has no adapter: status must remain unknown, never healthy.
    assert body["health_status"] == "unknown"
    assert body["status"] == "configured"
    assert "no health probe adapter" in body["last_error"].lower()

    events = client.get(f"/api/integrations/{integration['id']}/events", headers=headers)
    assert events.status_code == 200
    ev = events.json()["events"]
    assert len(ev) == 1
    assert ev[0]["status"] == "unknown"

    summary = client.get("/api/integrations", headers=headers).json()
    assert summary["total"] == 1
    assert summary["unknown_health"] == 1
    assert summary["connected"] == 0


def test_integration_missing_probe_target_is_reported_not_assumed_healthy(client):
    owner = register_ok(client, email="web@example.com", workspace_name="Webhook Co")
    headers = bearer(owner["token"])
    created = client.post(
        "/api/integrations",
        headers=headers,
        json={"name": "Outbound hook", "kind": "webhook", "config": {}},
    )
    assert created.status_code == 201
    checked = client.post(f"/api/integrations/{created.json()['id']}/check", headers=headers)
    assert checked.status_code == 200
    assert checked.json()["health_status"] == "unknown"
    assert "No probe target" in checked.json()["last_error"]


def test_integration_credentials_are_referenced_not_stored(client):
    owner = register_ok(client, email="cred@example.com", workspace_name="Cred Co")
    headers = bearer(owner["token"])
    created = client.post(
        "/api/integrations",
        headers=headers,
        json={"name": "Cloud", "kind": "openai_compatible", "credential_env": "ACME_CLOUD_KEY"},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["credential_env"] == "ACME_CLOUD_KEY"
    # The value is never returned and is not present.
    assert "api_key" not in body
    assert body["credential_configured"] is False

    bad = client.post(
        "/api/integrations",
        headers=headers,
        json={"name": "Bad", "kind": "manual", "credential_env": "not a name!"},
    )
    assert bad.status_code == 409


def test_data_trust_sources_issues_and_summary(client):
    owner = register_ok(client, email="data@example.com", workspace_name="Data Co")
    headers = bearer(owner["token"])

    created = client.post(
        "/api/data-sources",
        headers=headers,
        json={
            "name": "CRM export",
            "kind": "crm",
            "owner": "ops@example.com",
            "freshness_seconds": 3600,
            "verified": False,
            "confidence": 0.6,
        },
    )
    assert created.status_code == 201, created.text
    source = created.json()
    assert source["last_synced_at"] is None
    assert source["age_seconds"] is None
    assert source["stale"] is None

    issue = client.post(
        "/api/data-quality",
        headers=headers,
        json={"source_id": source["id"], "issue_type": "duplicate", "severity": "critical", "description": "Dup rows"},
    )
    assert issue.status_code == 201, issue.text
    issue_body = issue.json()
    assert issue_body["status"] == "open"
    assert issue_body["severity"] == "critical"

    summary = client.get("/api/data-quality", headers=headers)
    assert summary.status_code == 200
    body = summary.json()
    assert body["summary"]["sources_total"] == 1
    assert body["summary"]["sources_never_synced"] == 1
    assert body["summary"]["sources_verified"] == 0
    assert body["summary"]["open_issues"] == 1
    assert body["summary"]["average_confidence"] == 0.6
    assert body["summary"]["issues_by_severity"]["critical"] == 1
    assert len(body["issues"]) == 1

    resolved = client.post(f"/api/data-quality/{issue_body['id']}/resolve", headers=headers)
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"

    after = client.get("/api/data-quality", headers=headers).json()
    assert after["summary"]["open_issues"] == 0
    assert after["summary"]["resolved_issues"] == 1

    # Mark synced makes freshness computable and non-stale immediately.
    synced = client.patch(
        f"/api/data-sources/{source['id']}",
        headers=headers,
        json={"mark_synced": True, "verified": True, "confidence": 0.9},
    )
    assert synced.status_code == 200, synced.text
    assert synced.json()["last_synced_at"] is not None
    assert synced.json()["age_seconds"] is not None
    assert synced.json()["stale"] is False
    assert synced.json()["verified"] is True


def test_integrations_and_data_trust_isolation(client):
    a = register_ok(client, email="a@example.com", workspace_name="A Int")
    b = register_ok(client, email="b@example.com", workspace_name="B Int")
    a_headers = bearer(a["token"])
    b_headers = bearer(b["token"])

    integration = client.post(
        "/api/integrations", headers=a_headers, json={"name": "A CRM", "kind": "manual"}
    ).json()
    source = client.post(
        "/api/data-sources", headers=a_headers, json={"name": "A source", "kind": "manual"}
    ).json()

    assert client.get("/api/integrations", headers=b_headers).json()["total"] == 0
    assert client.get("/api/data-sources", headers=b_headers).json()["sources_total"] == 0

    assert client.get(f"/api/integrations/{integration['id']}", headers=b_headers).status_code == 404
    assert client.get(f"/api/data-sources/{source['id']}", headers=b_headers).status_code == 404

    assert client.delete(f"/api/integrations/{integration['id']}", headers=b_headers).status_code == 404
    assert client.delete(f"/api/data-sources/{source['id']}", headers=b_headers).status_code == 404

    # Confirm A can still see them (no cross-tenant side effect).
    assert client.get("/api/integrations", headers=a_headers).json()["total"] == 1
    assert client.get("/api/data-sources", headers=a_headers).json()["sources_total"] == 1
