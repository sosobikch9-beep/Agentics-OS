"""Settings and model-provider status endpoints."""

from __future__ import annotations

from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request

from ..models import SettingsUpdate
from ..services.activity import log_activity
from ..services.llm import LLMError, disabled_status
from ..services.settings import get_settings, update_settings
from ..tenancy import get_workspace_id, require_permission
from .deps import get_db, get_provider

router = APIRouter(tags=["settings"])


@router.get("/settings")
def read_settings(request: Request):
    workspace_id = get_workspace_id(request)
    with get_db(request).session() as conn:
        return {"settings": get_settings(conn, workspace_id), "workspace_id": workspace_id}


@router.put("/settings")
def save_settings(payload: SettingsUpdate, request: Request):
    updates = payload.model_dump(exclude_unset=True, exclude_none=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No settings to update.")
    if "ollama_url" in updates:
        parsed = urlparse(updates["ollama_url"])
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise HTTPException(status_code=422, detail="Ollama URL must be a valid http(s) URL.")
        updates["ollama_url"] = updates["ollama_url"].rstrip("/")
    workspace_id = require_permission(request, "settings.write")
    db = get_db(request)
    with db.session() as conn:
        result = update_settings(conn, updates, workspace_id)
        log_activity(
            conn,
            "settings.updated",
            "Workspace settings were updated.",
            metadata={"changed": sorted(updates.keys())},
            workspace_id=workspace_id,
        )
    return {"settings": result, "message": "Settings saved.", "workspace_id": workspace_id}


@router.get("/llm/status")
async def llm_status(request: Request):
    provider = get_provider(request)
    workspace_id = get_workspace_id(request)
    with get_db(request).session() as conn:
        settings = get_settings(conn, workspace_id)
    if provider is None:
        return await disabled_status(settings)
    try:
        return await provider.status()
    except LLMError as exc:
        return {
            "provider": settings.get("llm_provider"),
            "configured_model": settings.get("model"),
            "base_url": settings.get("ollama_url"),
            "reachable": False,
            "available": False,
            "model_available": False,
            "models": [],
            "message": str(exc),
        }
