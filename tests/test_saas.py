"""Multi-tenant SaaS behaviour: auth, roles, plans, billing, isolation.

Every test uses the shared ``client`` fixture, which builds a fresh SQLite
database for each test. The default workspace is seeded with an unlimited
enterprise plan so legacy v0.1 behaviour is preserved; newly registered
customers start on the free plan.
"""

from __future__ import annotations

from backend.database import fetch_one
from backend.services.auth import verify_password


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register(
    client,
    *,
    email: str = "owner@example.com",
    password: str = "Secret123",
    name: str = "Owner",
    workspace_name: str = "Acme Corp",
):
    return client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": password,
            "name": name,
            "workspace_name": workspace_name,
        },
    )


def register_ok(client, **kwargs) -> dict:
    response = register(client, **kwargs)
    assert response.status_code == 201, response.text
    return response.json()


def login_ok(client, *, email: str, password: str, workspace_id: str | None = None) -> dict:
    payload = {"email": email, "password": password}
    if workspace_id:
        payload["workspace_id"] = workspace_id
    response = client.post("/api/auth/login", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------------
# Authentication and sessions
# ---------------------------------------------------------------------------


def test_registration_creates_user_workspace_and_session(client):
    data = register_ok(client, email="Owner@Example.COM")

    assert data["token"]
    assert data["user"]["email"] == "owner@example.com"
    assert data["workspace_id"] != "default"
    assert data["workspace"]["role"] == "owner"
    assert data["billing_mode"] == "simulated"

    me = client.get("/api/auth/me", headers=bearer(data["token"]))
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["authenticated"] is True
    assert body["role"] == "owner"
    assert body["workspace_id"] == data["workspace_id"]
    assert body["workspace_name"] == "Acme Corp"

    subscription = client.get("/api/billing/subscription", headers=bearer(data["token"]))
    assert subscription.status_code == 200, subscription.text
    assert subscription.json()["plan_id"] == "free"
    assert subscription.json()["simulated"] is True


def test_password_is_hashed_and_never_stored_in_plain_text(client):
    register_ok(client, password="Secret123")

    with client.app.state.db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT password_hash FROM users WHERE email = ?",
            ("owner@example.com",),
        )

    stored = row["password_hash"]
    assert stored.startswith("pbkdf2_sha256$")
    assert "Secret123" not in stored
    assert verify_password("Secret123", stored) is True
    assert verify_password("wrong-password", stored) is False


def test_duplicate_email_is_rejected(client):
    register_ok(client, email="owner@example.com")
    duplicate = register(client, email="OWNER@example.com")
    assert duplicate.status_code == 409


def test_login_logout_and_session_revocation(client):
    data = register_ok(client)

    wrong = client.post(
        "/api/auth/login",
        json={"email": "owner@example.com", "password": "WrongPass1"},
    )
    assert wrong.status_code == 401

    logged_in = login_ok(client, email="owner@example.com", password="Secret123")
    token = logged_in["token"]
    assert token != data["token"]

    assert client.get("/api/auth/me", headers=bearer(token)).status_code == 200

    logout = client.post("/api/auth/logout", headers=bearer(token))
    assert logout.status_code == 200
    assert logout.json()["logged_out"] is True

    # The revoked token must stop working while the original session survives.
    assert client.get("/api/auth/me", headers=bearer(token)).status_code == 401
    assert client.get("/api/auth/me", headers=bearer(data["token"])).status_code == 200


def test_registration_validation(client):
    short = register(client, password="short")
    assert short.status_code == 422

    invalid_email = register(client, email="not-an-email")
    assert invalid_email.status_code == 400

    weak = register(client, email="weak@example.com", password="alllowercase")
    assert weak.status_code == 400


def test_profile_update_and_password_change(client):
    data = register_ok(client)
    headers = bearer(data["token"])

    profile = client.patch("/api/auth/me", headers=headers, json={"name": "New Owner"})
    assert profile.status_code == 200, profile.text
    assert profile.json()["user"]["name"] == "New Owner"

    changed = client.post(
        "/api/auth/password",
        headers=headers,
        json={"current_password": "Secret123", "new_password": "BrandNew456"},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["changed"] is True

    old_login = client.post(
        "/api/auth/login",
        json={"email": "owner@example.com", "password": "Secret123"},
    )
    assert old_login.status_code == 401
    login_ok(client, email="owner@example.com", password="BrandNew456")


# ---------------------------------------------------------------------------
# Workspaces, roles and permissions
# ---------------------------------------------------------------------------


def test_role_permission_matrix(client):
    data = register_ok(client)
    response = client.get("/api/workspaces/permissions", headers=bearer(data["token"]))
    assert response.status_code == 200, response.text

    payload = response.json()
    assert set(payload["roles"]) == {"owner", "admin", "member", "viewer", "client"}
    matrix = payload["permissions"]
    assert "lead.write" in matrix["owner"]
    assert "lead.write" in matrix["member"]
    assert "lead.write" not in matrix["viewer"]
    assert "billing.manage" in matrix["owner"]
    assert "billing.manage" not in matrix["member"]
    assert "member.invite" in matrix["admin"]
    assert "member.invite" not in matrix["member"]


def test_invite_role_change_and_viewer_write_denied(client):
    owner = register_ok(client, email="owner@example.com", workspace_name="Team Co")
    viewer = register_ok(
        client, email="viewer@example.com", name="Viewer", workspace_name="Viewer Co"
    )
    workspace_id = owner["workspace_id"]

    # A user cannot switch into a workspace they do not belong to.
    denied_switch = client.post(
        f"/api/workspaces/{workspace_id}/switch", headers=bearer(viewer["token"])
    )
    assert denied_switch.status_code == 404

    invite = client.post(
        f"/api/workspaces/{workspace_id}/members",
        headers=bearer(owner["token"]),
        json={"email": "viewer@example.com", "role": "viewer"},
    )
    assert invite.status_code == 201, invite.text
    member_id = invite.json()["id"]

    switched = client.post(
        f"/api/workspaces/{workspace_id}/switch", headers=bearer(viewer["token"])
    )
    assert switched.status_code == 200, switched.text
    viewer_token = switched.json()["token"]
    viewer_headers = bearer(viewer_token)

    me = client.get("/api/auth/me", headers=viewer_headers).json()
    assert me["workspace_id"] == workspace_id
    assert me["role"] == "viewer"

    assert client.get("/api/leads", headers=viewer_headers).status_code == 200
    blocked = client.post(
        "/api/leads", headers=viewer_headers, json={"name": "Blocked Co"}
    )
    assert blocked.status_code == 403, blocked.text

    promoted = client.patch(
        f"/api/workspaces/{workspace_id}/members/{member_id}",
        headers=bearer(owner["token"]),
        json={"role": "member"},
    )
    assert promoted.status_code == 200, promoted.text

    # The role is re-read per request, so no re-login is needed.
    allowed = client.post(
        "/api/leads", headers=viewer_headers, json={"name": "Allowed Co"}
    )
    assert allowed.status_code == 201, allowed.text


def test_workspace_must_keep_at_least_one_owner(client):
    owner = register_ok(client)
    workspace_id = owner["workspace_id"]
    headers = bearer(owner["token"])

    members = client.get(
        f"/api/workspaces/{workspace_id}/members", headers=headers
    ).json()["members"]
    owner_member = next(item for item in members if item["role"] == "owner")

    demote = client.patch(
        f"/api/workspaces/{workspace_id}/members/{owner_member['id']}",
        headers=headers,
        json={"role": "admin"},
    )
    assert demote.status_code == 409

    remove = client.delete(
        f"/api/workspaces/{workspace_id}/members/{owner_member['id']}",
        headers=headers,
    )
    assert remove.status_code == 409


def test_member_limit_enforced_on_free_plan(client):
    owner = register_ok(client, email="owner@example.com", workspace_name="Limit Co")
    workspace_id = owner["workspace_id"]
    headers = bearer(owner["token"])

    emails = ["one@example.com", "two@example.com", "three@example.com"]
    for email in emails:
        register_ok(client, email=email, workspace_name=f"{email} Co")

    for email in emails[:2]:
        response = client.post(
            f"/api/workspaces/{workspace_id}/members",
            headers=headers,
            json={"email": email, "role": "member"},
        )
        assert response.status_code == 201, response.text

    over_limit = client.post(
        f"/api/workspaces/{workspace_id}/members",
        headers=headers,
        json={"email": emails[2], "role": "member"},
    )
    assert over_limit.status_code == 402, over_limit.text
    detail = over_limit.json()["detail"]
    assert detail["metric"] == "members"
    assert detail["limit"] == 3


def test_workspace_creation_and_switching(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])

    second = client.post("/api/workspaces", headers=headers, json={"name": "Second Studio"})
    assert second.status_code == 201, second.text
    second_id = second.json()["id"]

    listing = client.get("/api/workspaces", headers=headers).json()
    assert listing["total"] == 2
    assert {item["id"] for item in listing["workspaces"]} == {owner["workspace_id"], second_id}

    switched = client.post(f"/api/workspaces/{second_id}/switch", headers=headers)
    assert switched.status_code == 200, switched.text
    new_headers = bearer(switched.json()["token"])

    me = client.get("/api/auth/me", headers=new_headers).json()
    assert me["workspace_id"] == second_id

    settings = client.get("/api/settings", headers=new_headers).json()
    assert settings["workspace_id"] == second_id
    assert settings["settings"]["company_name"] == "Second Studio"


def test_workspace_update_requires_active_workspace(client):
    first = register_ok(client, email="first@example.com", workspace_name="First Co")
    second = register_ok(client, email="second@example.com", workspace_name="Second Co")

    # A token for First cannot mutate Second by guessing its id.
    blocked = client.patch(
        f"/api/workspaces/{second['workspace_id']}",
        headers=bearer(first["token"]),
        json={"name": "Hijacked"},
    )
    assert blocked.status_code == 403

    renamed = client.patch(
        f"/api/workspaces/{first['workspace_id']}",
        headers=bearer(first["token"]),
        json={"name": "First Renamed"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "First Renamed"

    # A foreign user cannot read another workspace either.
    foreign = client.get(
        f"/api/workspaces/{first['workspace_id']}", headers=bearer(second["token"])
    )
    assert foreign.status_code in (403, 404)


# ---------------------------------------------------------------------------
# Plans, usage and simulated billing
# ---------------------------------------------------------------------------


def test_plan_limits_and_usage_counters(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])

    for index in range(3):
        created = client.post(
            "/api/campaigns", headers=headers, json={"name": f"Campaign {index}"}
        )
        assert created.status_code == 201, created.text

    fourth = client.post("/api/campaigns", headers=headers, json={"name": "Campaign 4"})
    assert fourth.status_code == 402, fourth.text

    usage = client.get("/api/billing/usage", headers=headers)
    assert usage.status_code == 200, usage.text
    campaigns = usage.json()["metrics"]["campaigns"]
    assert campaigns["used"] == 3
    assert campaigns["limit"] == 3
    assert campaigns["remaining"] == 0

    task = client.post(
        "/api/tasks",
        headers=headers,
        json={
            "title": "Draft a technical approach",
            "description": "Produce a concrete technical approach for the product.",
            "agent_id": "cto",
        },
    )
    assert task.status_code == 201, task.text

    usage_after = client.get("/api/billing/usage", headers=headers).json()
    assert usage_after["metrics"]["tasks_month"]["used"] >= 1


def test_simulated_billing_status_plans_and_events(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])

    status = client.get("/api/billing/status").json()
    assert status["simulated"] is True
    assert status["provider"] == "simulated"

    plans = client.get("/api/billing/plans", headers=headers)
    assert plans.status_code == 200, plans.text
    plan_ids = {plan["id"] for plan in plans.json()["plans"]}
    assert {"free", "starter", "growth", "enterprise"} <= plan_ids
    assert plans.json()["billing"]["simulated"] is True

    changed = client.post(
        "/api/billing/subscribe", headers=headers, json={"plan_id": "starter"}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["plan_id"] == "starter"
    assert changed.json()["simulated"] is True

    events = client.get("/api/billing/events", headers=headers).json()["events"]
    assert events
    assert any(event["event_type"] == "subscription.changed" for event in events)
    assert all(event["simulated"] is True for event in events)

    unknown = client.post(
        "/api/billing/subscribe", headers=headers, json={"plan_id": "does-not-exist"}
    )
    assert unknown.status_code == 404


def test_default_workspace_has_unlimited_enterprise_plan(client):
    response = client.get("/api/billing/subscription")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["workspace_id"] == "default"
    assert data["plan_id"] == "enterprise"
    assert data["limits"]["leads"] == -1
    assert data["limits"]["campaigns"] == -1


# ---------------------------------------------------------------------------
# Onboarding
# ---------------------------------------------------------------------------


def test_onboarding_progress_marks_workspace_complete(client):
    owner = register_ok(client)
    headers = bearer(owner["token"])
    workspace_id = owner["workspace_id"]

    initial = client.get(
        f"/api/workspaces/{workspace_id}/onboarding", headers=headers
    )
    assert initial.status_code == 200, initial.text
    assert initial.json()["completed"] is False
    assert initial.json()["next_step"] == "profile"

    result = None
    for step in ("profile", "workspace", "plan", "first_objective"):
        response = client.post(
            f"/api/workspaces/{workspace_id}/onboarding",
            headers=headers,
            json={"step": step, "value": True},
        )
        assert response.status_code == 200, response.text
        result = response.json()

    assert result["completed"] is True
    assert result["next_step"] is None
    assert all(result["steps"].values())

    invalid = client.post(
        f"/api/workspaces/{workspace_id}/onboarding",
        headers=headers,
        json={"step": "bogus", "value": True},
    )
    assert invalid.status_code == 422


# ---------------------------------------------------------------------------
# Isolation
# ---------------------------------------------------------------------------


def test_settings_are_isolated_per_workspace(client):
    alpha = register_ok(client, email="alpha@example.com", workspace_name="Alpha")
    beta = register_ok(client, email="beta@example.com", workspace_name="Beta")

    saved_alpha = client.put(
        "/api/settings",
        headers=bearer(alpha["token"]),
        json={"company_name": "Alpha Co"},
    )
    assert saved_alpha.status_code == 200, saved_alpha.text

    saved_beta = client.put(
        "/api/settings",
        headers=bearer(beta["token"]),
        json={"company_name": "Beta Co"},
    )
    assert saved_beta.status_code == 200, saved_beta.text

    read_alpha = client.get("/api/settings", headers=bearer(alpha["token"])).json()
    read_beta = client.get("/api/settings", headers=bearer(beta["token"])).json()
    assert read_alpha["workspace_id"] == alpha["workspace_id"]
    assert read_beta["workspace_id"] == beta["workspace_id"]
    assert read_alpha["settings"]["company_name"] == "Alpha Co"
    assert read_beta["settings"]["company_name"] == "Beta Co"

    overview_alpha = client.get("/api/overview", headers=bearer(alpha["token"])).json()
    overview_beta = client.get("/api/overview", headers=bearer(beta["token"])).json()
    assert overview_alpha["company"]["name"] == "Alpha Co"
    assert overview_beta["company"]["name"] == "Beta Co"


def test_cross_workspace_records_are_invisible(client):
    alpha = register_ok(client, email="alpha@example.com", workspace_name="Alpha")
    beta = register_ok(client, email="beta@example.com", workspace_name="Beta")
    alpha_headers = bearer(alpha["token"])
    beta_headers = bearer(beta["token"])

    lead = client.post(
        "/api/leads",
        headers=alpha_headers,
        json={"name": "Alpha Lead", "domain": "alpha.example"},
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]

    objective = client.post(
        "/api/objectives", headers=alpha_headers, json={"title": "Alpha objective"}
    )
    assert objective.status_code == 201, objective.text
    objective_id = objective.json()["id"]

    beta_leads = client.get("/api/leads", headers=beta_headers).json()
    assert beta_leads["total"] == 0
    beta_objectives = client.get("/api/objectives", headers=beta_headers).json()
    assert beta_objectives["total"] == 0

    assert (
        client.get(f"/api/leads/{lead_id}", headers=beta_headers).status_code == 404
    )
    assert (
        client.get(f"/api/objectives/{objective_id}", headers=beta_headers).status_code
        == 404
    )

    beta_lead = client.post(
        "/api/leads", headers=beta_headers, json={"name": "Beta Lead"}
    )
    assert beta_lead.status_code == 201, beta_lead.text
    beta_listing = client.get("/api/leads", headers=beta_headers).json()
    assert [item["name"] for item in beta_listing["leads"]] == ["Beta Lead"]


def test_anonymous_legacy_access_uses_default_workspace(client):
    overview = client.get("/api/overview")
    assert overview.status_code == 200, overview.text
    assert overview.json()["company"]["workspace_id"] == "default"

    me = client.get("/api/auth/me")
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["authenticated"] is False
    assert body["workspace_id"] == "default"
    assert body["role"] == "legacy"

    workspace = client.get("/api/workspaces/default")
    assert workspace.status_code == 200, workspace.text
    assert workspace.json()["role"] == "legacy"
    assert workspace.json()["subscription"]["plan_id"] == "enterprise"


def test_invalid_token_is_rejected(client):
    response = client.get("/api/overview", headers=bearer("not-a-real-token"))
    assert response.status_code == 401
