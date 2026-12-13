"""Shared API dependencies."""

from __future__ import annotations

from typing import Any

from fastapi import Request

from ..database import Database
from ..services.llm import LLMProvider, build_provider, select_provider_for_task
from ..services.settings import get_settings
from ..tenancy import get_workspace_id


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_runtime_settings(request: Request) -> dict[str, Any]:
    workspace_id = get_workspace_id(request)
    with get_db(request).session() as conn:
        return get_settings(conn, workspace_id)


def get_provider(request: Request, *, task_kind: str = "general", complexity: str = "normal") -> LLMProvider | None:
    override = getattr(request.app.state, "llm_override", None)
    if override is not None:
        return override
    return select_provider_for_task(get_runtime_settings(request), task_kind=task_kind, complexity=complexity)
