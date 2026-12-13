"""Shared test fixtures.

The suite never talks to a real model. FakeLLM implements the same async
interface as the Ollama provider, so the API, planner, executor, approval gate,
and report code paths are exercised with deterministic responses.
"""

from __future__ import annotations

import json
import os
from typing import Any

import pytest
from fastapi.testclient import TestClient

# Tests exercise auth repeatedly from a single client address. Rate limiting is
# production behaviour verified separately with an explicit override.
os.environ.setdefault("AGENTICS_RATE_LIMIT_ENABLED", "false")

from backend.main import create_app
from backend.services.llm import LLMError


DEFAULT_PLAN = {
    "summary": "Fake CEO plan for deterministic tests.",
    "tasks": [
        {
            "title": "Draft the technical approach",
            "description": "Produce a concrete technical approach with components, risks, and verification steps.",
            "agent_id": "cto",
            "priority": "high",
            "approval_required": False,
        },
        {
            "title": "Outline the budget assumptions",
            "description": "Produce a transparent budget outline with assumptions and base-case calculations.",
            "agent_id": "cfo",
            "priority": "medium",
            "approval_required": False,
        },
    ],
}


class FakeLLM:
    def __init__(
        self,
        *,
        plan: dict[str, Any] | None = None,
        plan_raw: str | None = None,
        plan_error: Exception | None = None,
        output: str | Any = "## Deliverable\n\nA real fake output for testing.",
        chat_error: Exception | None = None,
        status_data: dict[str, Any] | None = None,
    ) -> None:
        self.plan = plan if plan is not None else DEFAULT_PLAN
        self.plan_raw = plan_raw
        self.plan_error = plan_error
        self.output = output
        self.chat_error = chat_error
        self.status_data = status_data
        self.calls: list[dict[str, Any]] = []

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        max_tokens: int | None = None,
    ) -> str:
        self.calls.append(
            {"messages": messages, "json_mode": json_mode, "max_tokens": max_tokens}
        )
        if json_mode:
            if self.plan_error:
                raise self.plan_error
            if self.plan_raw is not None:
                return self.plan_raw
            return json.dumps(self.plan)
        if self.chat_error:
            raise self.chat_error
        if callable(self.output):
            return self.output(messages)
        return str(self.output)

    async def status(self) -> dict[str, Any]:
        if self.status_data is not None:
            return self.status_data
        return {
            "provider": "ollama",
            "configured_model": "qwen3.5:4b",
            "base_url": "http://127.0.0.1:11434",
            "reachable": True,
            "available": True,
            "model_available": True,
            "models": ["qwen3.5:4b"],
            "message": "Ollama is ready with qwen3.5:4b.",
        }


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def app(tmp_path, fake_llm):
    return create_app(db_path=tmp_path / "agentics-test.db", llm=fake_llm)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def make_objective(client):
    def _make(title: str = "Launch a local newsletter", description: str = "") -> dict[str, Any]:
        response = client.post(
            "/api/objectives",
            json={"title": title, "description": description},
        )
        assert response.status_code == 201, response.text
        return response.json()

    return _make


@pytest.fixture
def plan_objective(client):
    def _plan(objective_id: str, use_ai: bool = True) -> dict[str, Any]:
        response = client.post(
            f"/api/objectives/{objective_id}/plan",
            json={"use_ai": use_ai},
        )
        assert response.status_code == 200, response.text
        return response.json()

    return _plan


@pytest.fixture
def make_task(client):
    def _make(
        title: str = "Draft a technical approach",
        agent_id: str = "cto",
        *,
        description: str = "Produce a concrete technical approach for the product.",
        priority: str = "medium",
        approval_required: bool = False,
        approval_reason: str | None = None,
        objective_id: str | None = None,
    ) -> dict[str, Any]:
        response = client.post(
            "/api/tasks",
            json={
                "title": title,
                "description": description,
                "agent_id": agent_id,
                "priority": priority,
                "approval_required": approval_required,
                "approval_reason": approval_reason,
                "objective_id": objective_id,
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    return _make


__all__ = ["FakeLLM", "DEFAULT_PLAN", "LLMError"]
