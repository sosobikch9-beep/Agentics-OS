"""Phase 9: AI infrastructure timeouts, failover, quotas and cost limits.

The real network adapters are bypassed with a deterministic fake adapter, so
these tests verify routing/failover policy without contacting Ollama or any
OpenAI-compatible endpoint. The mock provider stays available for local use.
"""

from __future__ import annotations

import pytest

from backend.services import ai_router, ai_servers, providers
from backend.services.providers import ChatResult, HealthResult, ProviderCallError


def _owner(client) -> dict:
    response = client.post(
        "/api/auth/register",
        json={
            "email": "ai-phase9@example.com",
            "password": "Secret123",
            "name": "AI Owner",
            "workspace_name": "AI Phase 9 Co",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _provider(db, workspace_id: str, name: str, *, kind: str = "openai_compatible"):
    return providers.create_provider(
        db,
        workspace_id,
        name=name,
        kind=kind,
        base_url="http://fake-provider.invalid" if kind != "mock" else "",
        models=["test-model"],
        rate_limit_per_minute=0,
        cost_per_1k_input_cents=1.0,
        cost_per_1k_output_cents=1.0,
    )


def _online_server(db, workspace_id: str, provider_id: str, name: str, *, priority: int, max_concurrency: int = 2):
    server = ai_servers.register_server(
        db,
        workspace_id,
        provider_id=provider_id,
        name=name,
        models=["test-model"],
        capabilities=["chat"],
        priority=priority,
        max_concurrency=max_concurrency,
    )
    ai_servers.update_server(db, workspace_id, server["id"], status="online")
    return ai_servers.get_server(db, workspace_id, server["id"])


class FakeAdapter:
    """Deterministic adapter whose behaviour is chosen per provider id."""

    kind = "openai_compatible"

    def __init__(self, behaviour, calls: list[str]) -> None:
        self._behaviour = behaviour
        self.calls = calls

    def health(self, spec):  # noqa: ANN001
        return HealthResult(available=True, status="online", models=list(spec.models))

    def chat(self, spec, model, messages, *, json_mode=False, max_tokens=1024):  # noqa: ANN001
        self.calls.append(spec.id)
        return self._behaviour(spec)


def _install_fake(monkeypatch, behaviour, calls: list[str]) -> None:
    adapter = FakeAdapter(behaviour, calls)
    monkeypatch.setattr(ai_router, "adapter_for", lambda kind: adapter)


def test_retryable_timeout_fails_over_to_healthy_server(client, monkeypatch):
    owner = _owner(client)
    db = client.app.state.db
    ws = owner["workspace_id"]

    primary_provider = _provider(db, ws, "primary")
    fallback_provider = _provider(db, ws, "fallback")
    primary = _online_server(db, ws, primary_provider["id"], "primary-server", priority=10)
    fallback = _online_server(db, ws, fallback_provider["id"], "fallback-server", priority=20)

    calls: list[str] = []

    def behaviour(spec):  # noqa: ANN001
        if spec.id == primary_provider["id"]:
            raise ProviderCallError("timeout", "primary timed out")
        return ChatResult(content="fallback answer", prompt_tokens=10, completion_tokens=5)

    _install_fake(monkeypatch, behaviour, calls)

    result = ai_router.run_chat(
        db,
        ws,
        messages=[{"role": "user", "content": "hello"}],
        task_type="general",
        strategy="priority",
    )

    assert result["ok"] is True
    assert result["server_id"] == fallback["id"]
    assert result["content"] == "fallback answer"
    assert [attempt["status"] for attempt in result["attempts"]] == ["failed", "succeeded"]
    assert result["attempts"][0]["error_class"] == "timeout"
    assert calls == [primary_provider["id"], fallback_provider["id"]]

    with db.session() as conn:
        rows = conn.execute(
            "SELECT server_id, success, error_class FROM ai_usage WHERE workspace_id = ?",
            (ws,),
        ).fetchall()
    assert len(rows) == 2
    by_server = {row["server_id"]: row for row in rows}
    assert by_server[primary["id"]]["success"] == 0
    assert by_server[primary["id"]]["error_class"] == "timeout"
    assert by_server[fallback["id"]]["success"] == 1


def test_auth_error_stops_without_silent_model_switch(client, monkeypatch):
    owner = _owner(client)
    db = client.app.state.db
    ws = owner["workspace_id"]

    primary_provider = _provider(db, ws, "auth-primary")
    fallback_provider = _provider(db, ws, "auth-fallback")
    primary = _online_server(db, ws, primary_provider["id"], "auth-primary-server", priority=10)
    fallback = _online_server(db, ws, fallback_provider["id"], "auth-fallback-server", priority=20)

    calls: list[str] = []

    def behaviour(spec):  # noqa: ANN001
        if spec.id == primary_provider["id"]:
            raise ProviderCallError("auth", "invalid API key")
        return ChatResult(content="should not be used")

    _install_fake(monkeypatch, behaviour, calls)

    with pytest.raises(ai_router.RouteUnavailable) as exc:
        ai_router.run_chat(
            db,
            ws,
            messages=[{"role": "user", "content": "hello"}],
            strategy="priority",
        )
    assert exc.value.reason == "all_providers_failed"

    # Non-retryable auth failure must not try the fallback.
    assert calls == [primary_provider["id"]]

    with db.session() as conn:
        fallback_usage = conn.execute(
            "SELECT COUNT(*) AS c FROM ai_usage WHERE workspace_id = ? AND server_id = ?",
            (ws, fallback["id"]),
        ).fetchone()["c"]
    assert fallback_usage == 0
    assert primary["id"] != fallback["id"]


def test_saturated_concurrency_is_not_double_booked(client):
    owner = _owner(client)
    db = client.app.state.db
    ws = owner["workspace_id"]
    provider = _provider(db, ws, "concurrency")
    server = _online_server(db, ws, provider["id"], "single-slot", priority=10, max_concurrency=1)

    first = ai_router.decide(db, ws, task_type="general", reserve=True)
    assert first["server"]["id"] == server["id"]
    assert first["reserved"] is True

    with pytest.raises(ai_router.RouteUnavailable) as exc:
        ai_router.decide(db, ws, task_type="general", reserve=True)
    # A server already at capacity is filtered out as ineligible before a
    # reservation is attempted, so the reason is "no_eligible_server".
    assert exc.value.reason == "no_eligible_server"
    assert "concurrency" in str(exc.value)

    ai_servers.release_server(db, ws, server["id"])
    recovered = ai_router.decide(db, ws, task_type="general", reserve=False)
    assert recovered["server"]["id"] == server["id"]


def test_cost_limit_excludes_expensive_server(client):
    owner = _owner(client)
    db = client.app.state.db
    ws = owner["workspace_id"]
    provider = _provider(db, ws, "costly")
    server = _online_server(db, ws, provider["id"], "costly-server", priority=10)

    ai_router.record_ai_usage(
        db,
        ws,
        server_id=server["id"],
        provider_id=provider["id"],
        provider_kind="openai_compatible",
        model="test-model",
        task_type="general",
        success=True,
        latency_ms=5,
        error_class=None,
        cost_cents=100.0,
    )

    with pytest.raises(ai_router.RouteUnavailable) as exc:
        ai_router.decide(db, ws, task_type="general", cost_limit_cents=50.0)
    assert "cost_limit" in str(exc.value)


def test_monthly_ai_run_limit_blocks_routing(client):
    owner = _owner(client)
    db = client.app.state.db
    ws = owner["workspace_id"]
    provider = _provider(db, ws, "plan")
    _online_server(db, ws, provider["id"], "plan-server", priority=10)

    with db.session() as conn:
        plan = fetch_plan(conn, ws)
    assert plan == 200

    # Free plan allows 200 AI runs per month; consume the whole allowance.
    from backend.services.subscriptions import record_usage

    with db.session() as conn:
        record_usage(conn, ws, "ai_runs_month", 200)

    with pytest.raises(ai_router.RouteUnavailable) as exc:
        ai_router.decide(db, ws, task_type="general")
    assert exc.value.reason == "plan_limit"


def fetch_plan(conn, workspace_id: str) -> int:
    from backend.services.subscriptions import subscription_public

    return int(subscription_public(conn, workspace_id)["limits"]["ai_runs_month"])


def test_mock_provider_stays_available_and_simulated(client):
    owner = _owner(client)
    db = client.app.state.db
    ws = owner["workspace_id"]
    provider = _provider(db, ws, "local-mock", kind="mock")
    _online_server(db, ws, provider["id"], "mock-server", priority=10)

    result = ai_router.run_chat(db, ws, messages=[{"role": "user", "content": "hello"}])
    assert result["ok"] is True
    assert result["provider_kind"] == "mock"
    assert result["simulated"] is True
    assert result["content"].startswith("[SIMULATED ADI OUTPUT]")
    assert result["cost_cents"] == 0
