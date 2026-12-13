"""Workspace autonomy policies.

Autonomy controls what the execution layer may do automatically. It never
replaces human approval for high-impact actions; it only defines the default
operating envelope.
"""

from __future__ import annotations

from typing import Any

from ..database import fetch_one, utc_now

LEVELS = ("read_only", "draft_recommend", "execute_reversible", "execute_approved_workflows")

LEVEL_DEFAULTS: dict[str, dict[str, Any]] = {
    "read_only": {
        "allow_read_tools": 1,
        "allow_draft_tools": 0,
        "allow_reversible_tools": 0,
        "allow_external_tools": 0,
    },
    "draft_recommend": {
        "allow_read_tools": 1,
        "allow_draft_tools": 1,
        "allow_reversible_tools": 0,
        "allow_external_tools": 0,
    },
    "execute_reversible": {
        "allow_read_tools": 1,
        "allow_draft_tools": 1,
        "allow_reversible_tools": 1,
        "allow_external_tools": 0,
    },
    "execute_approved_workflows": {
        "allow_read_tools": 1,
        "allow_draft_tools": 1,
        "allow_reversible_tools": 1,
        "allow_external_tools": 1,
    },
}

HIGH_IMPACT_FLAGS = {
    "external_send": "require_approval_external_send",
    "deploy": "require_approval_deploy",
    "financial": "require_approval_financial",
    "contract": "require_approval_contract",
    "destructive": "require_approval_destructive",
    "account_change": "require_approval_account_change",
}


class AutonomyDenied(RuntimeError):
    pass


def _row_to_policy(row: dict[str, Any] | None, workspace_id: str) -> dict[str, Any]:
    if not row:
        return {
            "workspace_id": workspace_id,
            "level": "draft_recommend",
            **LEVEL_DEFAULTS["draft_recommend"],
            "require_approval_external_send": 1,
            "require_approval_deploy": 1,
            "require_approval_financial": 1,
            "require_approval_contract": 1,
            "require_approval_destructive": 1,
            "require_approval_account_change": 1,
            "max_auto_retries": 1,
            "model_routing": {},
            "updated_at": None,
        }
    data = dict(row)
    for key in (
        "allow_read_tools",
        "allow_draft_tools",
        "allow_reversible_tools",
        "allow_external_tools",
        "require_approval_external_send",
        "require_approval_deploy",
        "require_approval_financial",
        "require_approval_contract",
        "require_approval_destructive",
        "require_approval_account_change",
    ):
        data[key] = bool(data.get(key))
    data["max_auto_retries"] = int(data.get("max_auto_retries") or 0)
    raw = data.pop("model_routing_json", "{}") or "{}"
    try:
        import json

        data["model_routing"] = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except Exception:
        data["model_routing"] = {}
    return data


def ensure_policy(conn, workspace_id: str) -> dict[str, Any]:
    row = fetch_one(conn, "SELECT * FROM autonomy_policies WHERE workspace_id = ?", (workspace_id,))
    if row:
        return _row_to_policy(row, workspace_id)
    now = utc_now()
    defaults = LEVEL_DEFAULTS["draft_recommend"]
    conn.execute(
        """
        INSERT INTO autonomy_policies
            (workspace_id, level, allow_read_tools, allow_draft_tools, allow_reversible_tools,
             allow_external_tools, require_approval_external_send, require_approval_deploy,
             require_approval_financial, require_approval_contract, require_approval_destructive,
             require_approval_account_change, max_auto_retries, model_routing_json, updated_at)
        VALUES (?, 'draft_recommend', ?, ?, ?, ?, 1, 1, 1, 1, 1, 1, 1, '{}', ?)
        """,
        (
            workspace_id,
            defaults["allow_read_tools"],
            defaults["allow_draft_tools"],
            defaults["allow_reversible_tools"],
            defaults["allow_external_tools"],
            now,
        ),
    )
    return get_policy(conn, workspace_id)


def get_policy(conn, workspace_id: str) -> dict[str, Any]:
    row = fetch_one(conn, "SELECT * FROM autonomy_policies WHERE workspace_id = ?", (workspace_id,))
    if not row:
        return ensure_policy(conn, workspace_id)
    return _row_to_policy(row, workspace_id)


def update_policy(conn, workspace_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    current = ensure_policy(conn, workspace_id)
    level = updates.get("level", current["level"])
    if level not in LEVELS:
        raise ValueError(f"Unknown autonomy level: {level}")

    merged = dict(current)
    merged.update({k: v for k, v in updates.items() if v is not None})
    # If level changed but explicit flags were not provided, apply level defaults.
    if "level" in updates:
        for key, value in LEVEL_DEFAULTS[level].items():
            if key not in updates:
                merged[key] = bool(value)
    merged["level"] = level
    merged["max_auto_retries"] = max(0, min(int(merged.get("max_auto_retries", 1)), 5))

    import json

    conn.execute(
        """
        INSERT INTO autonomy_policies
            (workspace_id, level, allow_read_tools, allow_draft_tools, allow_reversible_tools,
             allow_external_tools, require_approval_external_send, require_approval_deploy,
             require_approval_financial, require_approval_contract, require_approval_destructive,
             require_approval_account_change, max_auto_retries, model_routing_json, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(workspace_id) DO UPDATE SET
            level=excluded.level,
            allow_read_tools=excluded.allow_read_tools,
            allow_draft_tools=excluded.allow_draft_tools,
            allow_reversible_tools=excluded.allow_reversible_tools,
            allow_external_tools=excluded.allow_external_tools,
            require_approval_external_send=excluded.require_approval_external_send,
            require_approval_deploy=excluded.require_approval_deploy,
            require_approval_financial=excluded.require_approval_financial,
            require_approval_contract=excluded.require_approval_contract,
            require_approval_destructive=excluded.require_approval_destructive,
            require_approval_account_change=excluded.require_approval_account_change,
            max_auto_retries=excluded.max_auto_retries,
            model_routing_json=excluded.model_routing_json,
            updated_at=excluded.updated_at
        """,
        (
            workspace_id,
            merged["level"],
            1 if merged["allow_read_tools"] else 0,
            1 if merged["allow_draft_tools"] else 0,
            1 if merged["allow_reversible_tools"] else 0,
            1 if merged["allow_external_tools"] else 0,
            1 if merged["require_approval_external_send"] else 0,
            1 if merged["require_approval_deploy"] else 0,
            1 if merged["require_approval_financial"] else 0,
            1 if merged["require_approval_contract"] else 0,
            1 if merged["require_approval_destructive"] else 0,
            1 if merged["require_approval_account_change"] else 0,
            merged["max_auto_retries"],
            json.dumps(merged.get("model_routing") or {}),
            utc_now(),
        ),
    )
    return get_policy(conn, workspace_id)


def evaluate_tool(policy: dict[str, Any], tool: dict[str, Any], *, approved: bool = False) -> dict[str, Any]:
    """Return an execution decision for a tool.

    The decision is advisory/authoritative for the execution layer. It never
    marks an action as completed; it only says whether it may proceed now.
    """
    category = tool.get("category", "read")
    risk = tool.get("risk_level", "low")
    reversible = bool(tool.get("reversible", False))
    impact = tool.get("impact", "none")

    if category == "read" and not policy.get("allow_read_tools", True):
        return {"allowed": False, "reason": "Read tools are disabled by workspace autonomy policy."}
    if category == "draft" and not policy.get("allow_draft_tools", True):
        return {"allowed": False, "reason": "Draft tools are disabled by workspace autonomy policy."}
    if category == "reversible":
        if not policy.get("allow_reversible_tools", False):
            return {"allowed": False, "reason": "Reversible execution is disabled by workspace autonomy policy."}
        if not reversible:
            return {"allowed": False, "reason": "Tool is not marked reversible; it cannot run as a reversible action."}
    if category == "external":
        if not policy.get("allow_external_tools", False):
            return {
                "allowed": False,
                "reason": "External tool execution is disabled by workspace autonomy policy.",
                "requires_approval": True,
            }

    requires_approval = False
    if impact in HIGH_IMPACT_FLAGS and policy.get(HIGH_IMPACT_FLAGS[impact], True):
        requires_approval = True
    if risk in ("high", "critical"):
        requires_approval = True
    if category == "external":
        requires_approval = True

    if requires_approval and not approved:
        return {
            "allowed": False,
            "requires_approval": True,
            "reason": "This action requires explicit human approval under workspace autonomy policy.",
        }

    return {"allowed": True, "requires_approval": requires_approval, "reason": None}
