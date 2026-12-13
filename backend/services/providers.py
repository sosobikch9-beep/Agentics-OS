"""ADI provider abstraction (Phase B).

A provider is a *configuration reference* plus a small adapter. Secrets are
never stored: ``credential_env`` holds the name of an environment variable that
is read at call time. Providers are workspace-scoped so one tenant can never
observe or route to another tenant's infrastructure.

Adapters are synchronous so they can run inside FastAPI's threadpool and inside
worker processes without an event loop. The mock adapter never touches the
network and labels all output as simulated.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from ..database import fetch_all, fetch_one, utc_now

PROVIDER_KINDS = ("ollama", "openai_compatible", "mock")
ERROR_CLASSES = (
    "auth",
    "rate_limit",
    "timeout",
    "unavailable",
    "invalid_request",
    "server_error",
    "unknown",
)
CAPABILITIES = ("chat", "classification", "drafting", "planning", "vision", "embeddings")


class ProviderNotFound(LookupError):
    pass


class ProviderConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    workspace_id: str
    name: str
    kind: str
    base_url: str
    credential_env: str
    models: tuple[str, ...]
    timeout_seconds: int
    concurrency_limit: int
    rate_limit_per_minute: int
    cost_per_1k_input_cents: float
    cost_per_1k_output_cents: float
    enabled: bool


@dataclass
class HealthResult:
    available: bool
    status: str = "offline"
    latency_ms: int | None = None
    models: list[str] = field(default_factory=list)
    error_class: str | None = None
    message: str = ""


@dataclass
class ChatResult:
    content: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


def _json_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item).strip()]
    try:
        data = json.loads(value or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    return [str(item) for item in data if str(item).strip()] if isinstance(data, list) else []


def _spec(row: dict[str, Any]) -> ProviderSpec:
    return ProviderSpec(
        id=row["id"],
        workspace_id=row["workspace_id"],
        name=row["name"],
        kind=row["kind"],
        base_url=str(row.get("base_url") or "").rstrip("/"),
        credential_env=str(row.get("credential_env") or ""),
        models=tuple(_json_list(row.get("models_json"))),
        timeout_seconds=int(row.get("timeout_seconds") or 60),
        concurrency_limit=int(row.get("concurrency_limit") or 4),
        rate_limit_per_minute=int(row.get("rate_limit_per_minute") or 60),
        cost_per_1k_input_cents=float(row.get("cost_per_1k_input_cents") or 0),
        cost_per_1k_output_cents=float(row.get("cost_per_1k_output_cents") or 0),
        enabled=bool(row.get("enabled", 1)),
    )


def credential_configured(spec: ProviderSpec) -> bool:
    if spec.kind == "mock":
        return True
    if not spec.credential_env:
        return spec.kind == "ollama"  # local Ollama normally needs no key
    return bool(os.getenv(spec.credential_env, "").strip())


def _credential(spec: ProviderSpec) -> str:
    return os.getenv(spec.credential_env, "").strip() if spec.credential_env else ""


def classify_exception(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.ConnectError):
        return "unavailable"
    if isinstance(exc, httpx.HTTPStatusError):
        return classify_status(exc.response.status_code)
    if isinstance(exc, httpx.HTTPError):
        return "unavailable"
    return "unknown"


def classify_status(status_code: int) -> str:
    if status_code in (401, 403):
        return "auth"
    if status_code == 429:
        return "rate_limit"
    if status_code in (408, 504):
        return "timeout"
    if status_code in (502, 503):
        return "unavailable"
    if status_code >= 500:
        return "server_error"
    if 400 <= status_code < 500:
        return "invalid_request"
    return "unknown"


class ProviderAdapter(Protocol):
    kind: str

    def health(self, spec: ProviderSpec) -> HealthResult: ...

    def chat(
        self,
        spec: ProviderSpec,
        model: str,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        max_tokens: int = 1024,
    ) -> ChatResult: ...


class MockProviderAdapter:
    """Deterministic, network-free development adapter."""

    kind = "mock"

    def health(self, spec: ProviderSpec) -> HealthResult:
        models = list(spec.models) or ["mock-development"]
        return HealthResult(
            available=True,
            status="online",
            latency_ms=0,
            models=models,
            message="Mock provider is available. All output is SIMULATED.",
        )

    def chat(
        self,
        spec: ProviderSpec,
        model: str,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        max_tokens: int = 1024,
    ) -> ChatResult:
        if json_mode:
            content = json.dumps(
                {
                    "simulated": True,
                    "summary": "SIMULATED response from the ADI mock provider. No real model was called.",
                    "items": [],
                }
            )
        else:
            content = (
                "[SIMULATED ADI OUTPUT] The mock provider is active. "
                "No real AI model was called; this text is for interface testing only."
            )
        return ChatResult(content=content)


class OllamaProviderAdapter:
    kind = "ollama"

    def health(self, spec: ProviderSpec) -> HealthResult:
        if not spec.base_url:
            return HealthResult(available=False, error_class="invalid_request", message="Ollama base URL is not configured.")
        try:
            with httpx.Client(timeout=5.0) as client:
                response = client.get(f"{spec.base_url}/api/tags")
                response.raise_for_status()
                data = response.json()
        except Exception as exc:  # noqa: BLE001 - classified below
            return HealthResult(
                available=False,
                error_class=classify_exception(exc),
                message=f"Cannot reach Ollama at {spec.base_url}: {type(exc).__name__}.",
            )
        models = sorted(
            str(item.get("name")) for item in data.get("models", []) if item.get("name")
        )
        wanted = [model for model in spec.models if model]
        missing = [model for model in wanted if model not in models and f"{model}:latest" not in models]
        if missing:
            return HealthResult(
                available=False,
                status="degraded",
                models=models,
                error_class="invalid_request",
                message=f"Ollama is reachable but models are missing: {', '.join(missing)}.",
            )
        return HealthResult(available=True, status="online", models=models, message="Ollama is ready.")

    def chat(
        self,
        spec: ProviderSpec,
        model: str,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        max_tokens: int = 1024,
    ) -> ChatResult:
        payload: dict[str, Any] = {
            "model": model or (spec.models[0] if spec.models else ""),
            "messages": messages,
            "stream": False,
            "options": {"num_predict": max_tokens},
        }
        if json_mode:
            payload["format"] = "json"
        try:
            with httpx.Client(timeout=float(spec.timeout_seconds)) as client:
                response = client.post(f"{spec.base_url}/api/chat", json=payload)
                response.raise_for_status()
                data = response.json()
        except Exception as exc:  # noqa: BLE001
            raise ProviderCallError(classify_exception(exc), str(exc)) from exc
        content = (data.get("message") or {}).get("content", "")
        if not isinstance(content, str) or not content.strip():
            raise ProviderCallError("invalid_request", "Ollama returned an empty response.")
        return ChatResult(
            content=content.strip(),
            prompt_tokens=int(data.get("prompt_eval_count") or 0),
            completion_tokens=int(data.get("eval_count") or 0),
        )


class OpenAICompatibleAdapter:
    kind = "openai_compatible"

    def _headers(self, spec: ProviderSpec) -> dict[str, str]:
        key = _credential(spec)
        if not key:
            raise ProviderCallError(
                "auth",
                f"Credential environment variable '{spec.credential_env or '(none)'}' is not set.",
            )
        return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    def health(self, spec: ProviderSpec) -> HealthResult:
        if not spec.base_url or not credential_configured(spec):
            return HealthResult(
                available=False,
                status="offline",
                error_class="auth",
                message="Cloud provider URL or credential reference is not configured.",
            )
        try:
            with httpx.Client(timeout=8.0) as client:
                response = client.get(f"{spec.base_url}/models", headers=self._headers(spec))
                response.raise_for_status()
                data = response.json()
        except ProviderCallError as exc:
            return HealthResult(available=False, error_class=exc.error_class, message=str(exc))
        except Exception as exc:  # noqa: BLE001
            return HealthResult(
                available=False,
                error_class=classify_exception(exc),
                message=f"Cloud provider health check failed: {type(exc).__name__}.",
            )
        models = sorted(
            str(item.get("id")) for item in data.get("data", []) if item.get("id")
        )
        missing = [model for model in spec.models if model and model not in models]
        if missing:
            return HealthResult(
                available=False,
                status="degraded",
                models=models,
                error_class="invalid_request",
                message=f"Configured models are not listed by the provider: {', '.join(missing)}.",
            )
        return HealthResult(available=True, status="online", models=models, message="Cloud provider is reachable.")

    def chat(
        self,
        spec: ProviderSpec,
        model: str,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        max_tokens: int = 1024,
    ) -> ChatResult:
        payload: dict[str, Any] = {
            "model": model or (spec.models[0] if spec.models else ""),
            "messages": messages,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            with httpx.Client(timeout=float(spec.timeout_seconds)) as client:
                response = client.post(
                    f"{spec.base_url}/chat/completions",
                    json=payload,
                    headers=self._headers(spec),
                )
                response.raise_for_status()
                data = response.json()
        except ProviderCallError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ProviderCallError(classify_exception(exc), str(exc)) from exc
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderCallError("invalid_request", "Cloud provider returned an unexpected response.") from exc
        if not isinstance(content, str) or not content.strip():
            raise ProviderCallError("invalid_request", "Cloud provider returned an empty response.")
        usage = data.get("usage") or {}
        return ChatResult(
            content=content.strip(),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )


class ProviderCallError(RuntimeError):
    def __init__(self, error_class: str, message: str) -> None:
        super().__init__(message)
        self.error_class = error_class if error_class in ERROR_CLASSES else "unknown"


_ADAPTERS: dict[str, ProviderAdapter] = {
    "mock": MockProviderAdapter(),
    "ollama": OllamaProviderAdapter(),
    "openai_compatible": OpenAICompatibleAdapter(),
}


def adapter_for(kind: str) -> ProviderAdapter | None:
    return _ADAPTERS.get(kind)


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def _public(row: dict[str, Any]) -> dict[str, Any]:
    spec = _spec(row)
    return {
        "id": spec.id,
        "name": spec.name,
        "kind": spec.kind,
        "base_url": spec.base_url,
        "credential_env": spec.credential_env,
        "credential_configured": credential_configured(spec),
        "models": list(spec.models),
        "timeout_seconds": spec.timeout_seconds,
        "concurrency_limit": spec.concurrency_limit,
        "rate_limit_per_minute": spec.rate_limit_per_minute,
        "cost_per_1k_input_cents": spec.cost_per_1k_input_cents,
        "cost_per_1k_output_cents": spec.cost_per_1k_output_cents,
        "enabled": spec.enabled,
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def get_provider_spec(db, workspace_id: str, provider_id: str) -> ProviderSpec:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM ai_providers WHERE id = ? AND workspace_id = ?",
            (provider_id, workspace_id),
        )
    if not row:
        raise ProviderNotFound("Provider not found.")
    return _spec(row)


def list_providers(db, workspace_id: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM ai_providers WHERE workspace_id = ? ORDER BY created_at, name",
            (workspace_id,),
        )
    return [_public(row) for row in rows]


def create_provider(
    db,
    workspace_id: str,
    *,
    name: str,
    kind: str,
    base_url: str = "",
    credential_env: str = "",
    models: list[str] | None = None,
    timeout_seconds: int = 60,
    concurrency_limit: int = 4,
    rate_limit_per_minute: int = 60,
    cost_per_1k_input_cents: float = 0,
    cost_per_1k_output_cents: float = 0,
    enabled: bool = True,
) -> dict[str, Any]:
    import uuid

    cleaned = name.strip()
    if not cleaned:
        raise ProviderConflict("Provider name is required.")
    if kind not in PROVIDER_KINDS:
        raise ProviderConflict(f"Unknown provider kind '{kind}'.")
    if kind != "mock" and not base_url.strip():
        raise ProviderConflict("A base URL is required for this provider kind.")
    now = utc_now()
    provider_id = uuid.uuid4().hex
    with db.session() as conn:
        existing = fetch_one(
            conn,
            "SELECT id FROM ai_providers WHERE workspace_id = ? AND name = ?",
            (workspace_id, cleaned),
        )
        if existing:
            raise ProviderConflict("A provider with that name already exists in this workspace.")
        conn.execute(
            """
            INSERT INTO ai_providers
                (id, workspace_id, name, kind, base_url, credential_env, models_json,
                 timeout_seconds, concurrency_limit, rate_limit_per_minute,
                 cost_per_1k_input_cents, cost_per_1k_output_cents, enabled,
                 created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                provider_id,
                workspace_id,
                cleaned[:120],
                kind,
                base_url.strip().rstrip("/"),
                credential_env.strip(),
                json.dumps(list(models or [])),
                max(1, int(timeout_seconds)),
                max(1, int(concurrency_limit)),
                max(0, int(rate_limit_per_minute)),
                max(0.0, float(cost_per_1k_input_cents)),
                max(0.0, float(cost_per_1k_output_cents)),
                1 if enabled else 0,
                now,
                now,
            ),
        )
        row = fetch_one(conn, "SELECT * FROM ai_providers WHERE id = ?", (provider_id,))
    assert row is not None
    return _public(row)


def update_provider(db, workspace_id: str, provider_id: str, **fields: Any) -> dict[str, Any]:
    allowed = {
        "name",
        "base_url",
        "credential_env",
        "timeout_seconds",
        "concurrency_limit",
        "rate_limit_per_minute",
        "cost_per_1k_input_cents",
        "cost_per_1k_output_cents",
        "enabled",
        "models",
    }
    updates = {key: value for key, value in fields.items() if key in allowed and value is not None}
    if not updates:
        raise ProviderConflict("No provider fields to update.")
    now = utc_now()
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM ai_providers WHERE id = ? AND workspace_id = ?",
            (provider_id, workspace_id),
        )
        if not row:
            raise ProviderNotFound("Provider not found.")
        assignments: list[str] = []
        params: list[Any] = []
        if "name" in updates:
            cleaned = str(updates["name"]).strip()
            if not cleaned:
                raise ProviderConflict("Provider name is required.")
            assignments.append("name = ?")
            params.append(cleaned[:120])
        for key in ("base_url", "credential_env"):
            if key in updates:
                assignments.append(f"{key} = ?")
                params.append(str(updates[key]).strip())
        if "models" in updates:
            assignments.append("models_json = ?")
            params.append(json.dumps(list(updates["models"] or [])))
        if "enabled" in updates:
            assignments.append("enabled = ?")
            params.append(1 if updates["enabled"] else 0)
        for key in (
            "timeout_seconds",
            "concurrency_limit",
            "rate_limit_per_minute",
        ):
            if key in updates:
                assignments.append(f"{key} = ?")
                params.append(max(1, int(updates[key])))
        for key in ("cost_per_1k_input_cents", "cost_per_1k_output_cents"):
            if key in updates:
                assignments.append(f"{key} = ?")
                params.append(max(0.0, float(updates[key])))
        assignments.append("updated_at = ?")
        params.append(now)
        params.extend([provider_id, workspace_id])
        conn.execute(
            f"UPDATE ai_providers SET {', '.join(assignments)} WHERE id = ? AND workspace_id = ?",
            tuple(params),
        )
        updated = fetch_one(conn, "SELECT * FROM ai_providers WHERE id = ?", (provider_id,))
    assert updated is not None
    return _public(updated)


def delete_provider(db, workspace_id: str, provider_id: str) -> dict[str, Any]:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT id FROM ai_providers WHERE id = ? AND workspace_id = ?",
            (provider_id, workspace_id),
        )
        if not row:
            raise ProviderNotFound("Provider not found.")
        linked = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM ai_servers WHERE workspace_id = ? AND provider_id = ?",
            (workspace_id, provider_id),
        )
        if int((linked or {}).get("c") or 0) > 0:
            raise ProviderConflict("Remove or reassign the provider's servers before deleting it.")
        conn.execute(
            "DELETE FROM ai_providers WHERE id = ? AND workspace_id = ?",
            (provider_id, workspace_id),
        )
    return {"deleted": True, "id": provider_id}


def check_provider(db, workspace_id: str, provider_id: str, *, actor_user_id: str | None = None) -> dict[str, Any]:
    spec = get_provider_spec(db, workspace_id, provider_id)
    if spec.credential_env:
        from .security import record_credential_access

        record_credential_access(
            db,
            workspace_id,
            reference=spec.credential_env,
            context="provider.health_check",
            actor_user_id=actor_user_id,
            outcome="used" if os.getenv(spec.credential_env, "").strip() else "missing",
        )
    adapter = adapter_for(spec.kind)
    if adapter is None:
        return {
            "provider_id": provider_id,
            "available": False,
            "status": "offline",
            "error_class": "invalid_request",
            "message": f"Unsupported provider kind '{spec.kind}'.",
        }
    result = adapter.health(spec)
    return {
        "provider_id": provider_id,
        "available": result.available,
        "status": result.status,
        "latency_ms": result.latency_ms,
        "models": result.models,
        "error_class": result.error_class,
        "message": result.message,
        "credential_configured": credential_configured(spec),
    }


def estimate_cost_cents(spec: ProviderSpec, prompt_tokens: int, completion_tokens: int) -> float:
    return round(
        (max(0, prompt_tokens) / 1000.0) * spec.cost_per_1k_input_cents
        + (max(0, completion_tokens) / 1000.0) * spec.cost_per_1k_output_cents,
        6,
    )
