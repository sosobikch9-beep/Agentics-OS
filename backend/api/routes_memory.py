"""Company memory endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Query, Request

from ..database import fetch_all, fetch_one, utc_now
from ..models import MemoryCreate
from ..serializers import memory_public
from ..services.activity import log_activity
from ..tenancy import get_workspace_id, require_permission
from .deps import get_db

router = APIRouter(prefix="/memory", tags=["memory"])


@router.get("")
def list_memory(
    request: Request,
    q: str | None = Query(default=None, max_length=120),
    category: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=100, ge=1, le=300),
    offset: int = Query(default=0, ge=0),
):
    db = get_db(request)
    workspace_id = get_workspace_id(request)
    where: list[str] = ["m.workspace_id = ?"]
    params: list = [workspace_id]
    if q:
        where.append("(m.title LIKE ? OR m.content LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%"])
    if category:
        where.append("m.category = ?")
        params.append(category)
    sql = """
        SELECT m.*, a.name AS agent_name
        FROM memories m LEFT JOIN agents a ON a.id = m.agent_id
        WHERE """ + " AND ".join(where)
    sql += " ORDER BY m.created_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    with db.session() as conn:
        rows = fetch_all(conn, sql, tuple(params))
    return {"memories": [memory_public(row) for row in rows], "total": len(rows)}


@router.post("", status_code=201)
def create_memory(payload: MemoryCreate, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "memory.write")
    memory_id = uuid.uuid4().hex
    now = utc_now()
    with db.session() as conn:
        if payload.agent_id and not fetch_one(conn, "SELECT id FROM agents WHERE id = ?", (payload.agent_id,)):
            raise HTTPException(status_code=422, detail="Unknown agent.")
        conn.execute(
            """
            INSERT INTO memories (id, workspace_id, title, content, category, source, agent_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                memory_id,
                workspace_id,
                payload.title,
                payload.content,
                payload.category,
                payload.source,
                payload.agent_id,
                now,
            ),
        )
        log_activity(
            conn,
            "memory.created",
            f"Company memory updated: “{payload.title}”.",
            agent_id=payload.agent_id,
            metadata={"memory_id": memory_id, "category": payload.category},
            workspace_id=workspace_id,
        )
        row = fetch_one(
            conn,
            """
            SELECT m.*, a.name AS agent_name FROM memories m
            LEFT JOIN agents a ON a.id = m.agent_id
            WHERE m.id = ? AND m.workspace_id = ?
            """,
            (memory_id, workspace_id),
        )
    return memory_public(row)  # type: ignore[arg-type]


@router.delete("/{memory_id}")
def delete_memory(memory_id: str, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "memory.write")
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM memories WHERE id = ? AND workspace_id = ?",
            (memory_id, workspace_id),
        )
        if not row:
            raise HTTPException(status_code=404, detail="Memory not found.")
        conn.execute("DELETE FROM memories WHERE id = ? AND workspace_id = ?", (memory_id, workspace_id))
        log_activity(
            conn,
            "memory.deleted",
            f"Company memory deleted: “{row['title']}”.",
            metadata={"memory_id": memory_id},
            workspace_id=workspace_id,
        )
    return {"deleted": True, "id": memory_id}
