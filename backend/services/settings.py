"""Runtime settings stored in SQLite.

Security note: no API keys are required for the local Ollama provider, and no
secrets are stored in source. If a cloud provider is added later, credentials
must come from environment variables, not from this table.
"""

from __future__ import annotations

import json
from typing import Any

from ..config import get_config
from ..database import fetch_all, utc_now
from ..tenancy import DEFAULT_WORKSPACE_ID

DEFAULT_KEYS = (
    "company_name",
    "llm_provider",
    "ollama_url",
    "model",
    "temperature",
    "max_tokens",
    "request_timeout",
    "planner_max_tasks",
    "lead_score_threshold",
    "lead_web_research",
    "llm_routing_mode",
    "llm_cloud_base_url",
    "llm_cloud_model",
    "llm_cloud_api_key_env",
)


def default_settings() -> dict[str, Any]:
    config = get_config()
    return {
        "company_name": config.company_name,
        "llm_provider": "ollama",
        "ollama_url": config.ollama_url,
        "model": config.ollama_model,
        "temperature": 0.2,
        "max_tokens": 1400,
        "request_timeout": config.request_timeout,
        "planner_max_tasks": 6,
        "lead_score_threshold": 60,
        "lead_web_research": True,
        "llm_routing_mode": "manual",
        "llm_cloud_base_url": "",
        "llm_cloud_model": "",
        "llm_cloud_api_key_env": "AGENTICS_CLOUD_API_KEY",
    }


def seed_settings(conn) -> None:
    now = utc_now()
    for key, value in default_settings().items():
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
            (key, json.dumps(value), now),
        )


def get_settings(conn, workspace_id: str = DEFAULT_WORKSPACE_ID) -> dict[str, Any]:
    values = default_settings()
    if workspace_id == DEFAULT_WORKSPACE_ID:
        rows = fetch_all(conn, "SELECT key, value FROM settings")
    else:
        rows = fetch_all(
            conn,
            "SELECT key, value FROM workspace_settings WHERE workspace_id = ?",
            (workspace_id,),
        )
    for row in rows:
        try:
            values[row["key"]] = json.loads(row["value"])
        except (TypeError, json.JSONDecodeError):
            values[row["key"]] = row["value"]
    return {key: values[key] for key in DEFAULT_KEYS}


def update_settings(
    conn,
    updates: dict[str, Any],
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> dict[str, Any]:
    now = utc_now()
    for key, value in updates.items():
        if key not in DEFAULT_KEYS or value is None:
            continue
        if workspace_id == DEFAULT_WORKSPACE_ID:
            conn.execute(
                """
                INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, json.dumps(value), now),
            )
        else:
            conn.execute(
                """
                INSERT INTO workspace_settings (workspace_id, key, value, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(workspace_id, key) DO UPDATE SET
                    value = excluded.value, updated_at = excluded.updated_at
                """,
                (workspace_id, key, json.dumps(value), now),
            )
    return get_settings(conn, workspace_id)
