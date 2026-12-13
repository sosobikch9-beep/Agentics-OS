"""Local-first LLM provider abstraction.

Only Ollama is implemented in v0.1. The provider interface is intentionally
small so a future cloud provider can be added without changing planner or
executor code. A missing model is treated as unavailable; tasks are then
marked failed with an honest error instead of fabricating output.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import httpx


class LLMError(RuntimeError):
    """Raised when the configured model provider cannot produce a response."""


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    base_url: str
    model: str
    temperature: float
    max_tokens: int
    timeout: int
    cloud_base_url: str = ""
    cloud_model: str = ""
    cloud_api_key_env: str = "AGENTICS_CLOUD_API_KEY"
    routing_mode: str = "manual"


class LLMProvider(ABC):
    @abstractmethod
    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        max_tokens: int | None = None,
    ) -> str:
        ...

    @abstractmethod
    async def status(self) -> dict[str, Any]:
        ...


def config_from_settings(settings: dict[str, Any]) -> LLMConfig:
    return LLMConfig(
        provider=str(settings.get("llm_provider", "ollama")),
        base_url=str(settings.get("ollama_url", "http://127.0.0.1:11434")).rstrip("/"),
        model=str(settings.get("model", "qwen3.5:4b")),
        temperature=float(settings.get("temperature", 0.2)),
        max_tokens=int(settings.get("max_tokens", 1400)),
        timeout=int(settings.get("request_timeout", 120)),
        cloud_base_url=str(settings.get("llm_cloud_base_url", "")).rstrip("/"),
        cloud_model=str(settings.get("llm_cloud_model", "")),
        cloud_api_key_env=str(settings.get("llm_cloud_api_key_env", "AGENTICS_CLOUD_API_KEY")),
        routing_mode=str(settings.get("llm_routing_mode", "manual")),
    )


class OllamaProvider(LLMProvider):
    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        max_tokens: int | None = None,
    ) -> str:
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": self.config.temperature,
                "num_predict": max_tokens or self.config.max_tokens,
            },
        }
        if json_mode:
            payload["format"] = "json"
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(self.config.timeout)) as client:
                response = await client.post(f"{self.config.base_url}/api/chat", json=payload)
        except httpx.ConnectError as exc:
            raise LLMError(
                f"Cannot reach Ollama at {self.config.base_url}. "
                "Start it with `ollama serve` and make sure the model is pulled."
            ) from exc
        except httpx.TimeoutException as exc:
            raise LLMError(
                f"Ollama did not respond within {self.config.timeout}s. "
                "The model may still be loading; try again."
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"Ollama request failed: {exc}") from exc

        if response.status_code == 404:
            raise LLMError(
                f"Model `{self.config.model}` is not available in Ollama. "
                f"Run `ollama pull {self.config.model}`."
            )
        if response.status_code >= 400:
            detail = response.text.strip()[:400]
            raise LLMError(f"Ollama returned HTTP {response.status_code}: {detail}")

        try:
            data = response.json()
        except ValueError as exc:
            raise LLMError("Ollama returned a non-JSON response.") from exc
        content = (data.get("message") or {}).get("content", "")
        if not isinstance(content, str) or not content.strip():
            raise LLMError("Ollama returned an empty response.")
        return content.strip()

    async def status(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "provider": "ollama",
            "configured_model": self.config.model,
            "base_url": self.config.base_url,
            "reachable": False,
            "available": False,
            "model_available": False,
            "models": [],
            "message": "",
        }
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
                response = await client.get(f"{self.config.base_url}/api/tags")
            response.raise_for_status()
            names = [m.get("name", "") for m in response.json().get("models", []) if m.get("name")]
        except httpx.HTTPError as exc:
            result["message"] = (
                f"Cannot reach Ollama at {self.config.base_url}. "
                "Start it with `ollama serve`. "
                f"({type(exc).__name__})"
            )
            return result

        result["reachable"] = True
        result["models"] = sorted(names)
        wanted = self.config.model
        available = wanted in names or f"{wanted}:latest" in names
        if not available:
            base = wanted.split(":")[0]
            available = any(name.split(":")[0] == base for name in names)
        result["model_available"] = available
        result["available"] = available
        result["message"] = (
            f"Ollama is ready with `{wanted}`."
            if available
            else f"Ollama is running but `{wanted}` is not installed. Run `ollama pull {wanted}`."
        )
        return result


MOCK_QUALIFICATION = {
    "summary": "SIMULATED qualification generated by the development mock provider. This is not an assessment of a real business.",
    "categories": [
        {
            "key": "industry_relevance",
            "score": 17,
            "max": 25,
            "rationale": "SIMULATED: the mock provider rewards a supplied industry label. Not a real assessment.",
        },
        {
            "key": "potential_need",
            "score": 14,
            "max": 25,
            "rationale": "SIMULATED: signals are invented by the mock provider. This is not evidence of purchase intent.",
        },
        {
            "key": "business_activity",
            "score": 12,
            "max": 20,
            "rationale": "SIMULATED: mock estimate based on the presence of public fields.",
        },
        {
            "key": "service_compatibility",
            "score": 13,
            "max": 20,
            "rationale": "SIMULATED: mock overlap between the supplied service description and industry.",
        },
        {
            "key": "information_completeness",
            "score": 6,
            "max": 10,
            "rationale": "SIMULATED: mock estimate of how many public fields are present.",
        },
    ],
}


class CloudOpenAICompatibleProvider(LLMProvider):
    """Configurable cloud adapter (OpenAI-compatible chat completions).

    This provider never assumes credentials or free usage. If configuration or
    API key is missing, it fails honestly.
    """

    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def _api_key(self) -> str:
        import os
        env_name = (self.config.cloud_api_key_env or "AGENTICS_CLOUD_API_KEY").strip()
        return os.getenv(env_name, "").strip()

    def _configured(self) -> tuple[bool, str]:
        if not self.config.cloud_base_url:
            return False, "Cloud provider base URL is not configured."
        if not self.config.cloud_model:
            return False, "Cloud provider model is not configured."
        if not self._api_key():
            return False, f"Cloud provider API key env var '{self.config.cloud_api_key_env}' is not set."
        return True, "Cloud provider is configured."

    async def chat(self, messages: list[dict[str, str]], *, json_mode: bool = False, max_tokens: int | None = None) -> str:
        ok, message = self._configured()
        if not ok:
            raise LLMError(message)
        payload: dict[str, Any] = {
            "model": self.config.cloud_model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": max_tokens or self.config.max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self._api_key()}", "Content-Type": "application/json"}
        url = f"{self.config.cloud_base_url}/chat/completions"
        try:
            async with httpx.AsyncClient(timeout=self.config.timeout) as client:
                response = await client.post(url, json=payload, headers=headers)
        except httpx.RequestError as exc:
            raise LLMError(f"Cannot reach configured cloud provider at {self.config.cloud_base_url}: {exc}") from exc
        if response.status_code >= 400:
            raise LLMError(f"Cloud provider request failed ({response.status_code}): {response.text[:500]}")
        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        except Exception as exc:
            raise LLMError(f"Cloud provider returned an unexpected response: {exc}") from exc
        if not isinstance(content, str) or not content.strip():
            raise LLMError("Cloud provider returned an empty response.")
        return content

    async def status(self) -> dict[str, Any]:
        ok, message = self._configured()
        return {
            "provider": "cloud_openai_compatible",
            "configured_model": self.config.cloud_model or "(not configured)",
            "base_url": self.config.cloud_base_url,
            "reachable": ok,
            "available": ok,
            "model_available": ok,
            "models": [self.config.cloud_model] if self.config.cloud_model else [],
            "message": message,
        }


class MockLLMProvider(LLMProvider):
    """Clearly labelled development provider.

    It never contacts a network and never claims to be a real model. Every
    response begins with ``SIMULATED`` so mock output cannot be mistaken for
    real research or real outreach.
    """

    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        max_tokens: int | None = None,
    ) -> str:
        joined = " ".join(str(message.get("content", "")) for message in messages).lower()
        if json_mode:
            if "customer support drafting" in joined:
                return json.dumps(
                    {
                        "suggested_response": (
                            "SIMULATED response draft produced by the mock provider. "
                            "It is grounded only in the approved knowledge passed to the "
                            "prompt and must be reviewed by a human before any use."
                        ),
                        "detected_intent": "general_question",
                        "confidence": 0.6,
                        "missing_information": [],
                        "escalation_reason": None,
                        "knowledge_ids_used": [],
                    }
                )
            if "lead qualification" in joined or "qualification scoring" in joined:
                return json.dumps(MOCK_QUALIFICATION)
            if "outreach" in joined:
                return json.dumps(
                    {
                        "subject": "SIMULATED outreach subject",
                        "body": "SIMULATED draft body produced by the mock provider. Replace it before any real use.",
                    }
                )
            return json.dumps(
                {
                    "summary": "SIMULATED plan produced by the mock development provider. No real AI model was used.",
                    "tasks": [
                        {
                            "title": "SIMULATED planning task",
                            "description": "A mock task created by the development provider. Replace the provider with Ollama for real planning.",
                            "agent_id": "ceo",
                            "priority": "low",
                            "approval_required": False,
                        }
                    ],
                }
            )
        if "outreach" in joined:
            return (
                "[SIMULATED DRAFT]\n\n"
                "This is a mock outreach draft generated by the development provider. "
                "It contains no real business research and must not be sent. "
                "Enable Ollama for a locally generated draft."
            )
        return (
            "[SIMULATED OUTPUT]\n\n"
            "The mock development provider is active. No real AI model was called. "
            "This output is for interface testing only and is not a real deliverable."
        )

    async def status(self) -> dict[str, Any]:
        return {
            "provider": "mock",
            "configured_model": "mock-development",
            "base_url": "",
            "reachable": True,
            "available": True,
            "model_available": True,
            "models": ["mock-development"],
            "message": (
                "The mock development provider is active. All generated content is "
                "clearly labelled SIMULATED. Switch to Ollama for real local generation."
            ),
        }


def build_provider(settings: dict[str, Any]) -> LLMProvider | None:
    config = config_from_settings(settings)
    if config.provider == "ollama":
        return OllamaProvider(config)
    if config.provider == "mock":
        return MockLLMProvider(config)
    if config.provider == "cloud_openai_compatible":
        return CloudOpenAICompatibleProvider(config)
    if config.provider in {"disabled", "none"}:
        return None
    return None


def select_provider_for_task(settings: dict[str, Any], *, task_kind: str = "general", complexity: str = "normal") -> LLMProvider | None:
    """Select a provider using manual config or conservative auto routing.

    Auto mode prefers local Ollama for cost/privacy. It only selects a cloud
    adapter for high-complexity work when that adapter is explicitly configured;
    it never assumes free or unlimited usage.
    """
    config = config_from_settings(settings)
    if config.routing_mode != "auto":
        return build_provider(settings)
    if complexity in {"high", "critical"} and config.cloud_base_url and config.cloud_model:
        cloud_settings = dict(settings)
        cloud_settings["llm_provider"] = "cloud_openai_compatible"
        return build_provider(cloud_settings)
    local_settings = dict(settings)
    local_settings["llm_provider"] = "ollama"
    return build_provider(local_settings)


async def disabled_status(settings: dict[str, Any]) -> dict[str, Any]:
    config = config_from_settings(settings)
    return {
        "provider": config.provider,
        "configured_model": config.model,
        "base_url": config.base_url,
        "reachable": False,
        "available": False,
        "model_available": False,
        "models": [],
        "message": "The model provider is disabled in Settings.",
    }
