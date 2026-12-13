"""Application configuration.

Values come from environment variables so that secrets and machine-specific
settings never live in source code. A local `.env` file is loaded if present
(see `.env.example`); real environment variables always win.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader (no extra dependency)."""
    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(BASE_DIR / ".env")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off")


def _env_list(name: str) -> tuple[str, ...]:
    raw = os.getenv(name, "")
    return tuple(item.strip() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class AppConfig:
    base_dir: Path
    frontend_dir: Path
    data_dir: Path
    db_path: Path
    company_name: str
    host: str
    port: int
    ollama_url: str
    ollama_model: str
    request_timeout: int
    allow_anonymous_default: bool
    billing_mode: str
    environment: str = "development"
    database_url: str = ""
    cors_origins: tuple[str, ...] = ()
    trust_proxy_headers: bool = False
    cookie_name: str = "agentics_session"
    cookie_secure: bool = False
    cookie_samesite: str = "lax"
    hsts_seconds: int = 0
    log_format: str = "text"
    rate_limit_backend: str = "memory"
    backup_before_migration: bool = False
    version: str = "0.5.0"

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() in ("production", "prod")


@lru_cache(maxsize=1)
def get_config() -> AppConfig:
    data_dir = Path(os.getenv("AGENTICS_DATA_DIR", str(BASE_DIR / "data"))).expanduser()
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = Path(os.getenv("AGENTICS_DB_PATH", str(data_dir / "agentics.db"))).expanduser()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    environment = os.getenv("AGENTICS_ENV", "development").strip() or "development"
    is_production = environment.lower() in ("production", "prod")
    # Production must never fall back to the anonymous legacy workspace, even if
    # the operator forgets to set the flag. This is deliberately fail-closed.
    allow_anonymous = _env_bool("AGENTICS_ALLOW_ANONYMOUS_DEFAULT", not is_production)
    if is_production:
        allow_anonymous = False

    return AppConfig(
        base_dir=BASE_DIR,
        frontend_dir=FRONTEND_DIR,
        data_dir=data_dir,
        db_path=db_path,
        company_name=os.getenv("AGENTICS_COMPANY_NAME", "Agentics OS"),
        host=os.getenv("AGENTICS_HOST", "127.0.0.1"),
        port=_env_int("AGENTICS_PORT", 8000),
        ollama_url=os.getenv("AGENTICS_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"),
        ollama_model=os.getenv("AGENTICS_OLLAMA_MODEL", "qwen3.5:4b"),
        request_timeout=_env_int("AGENTICS_REQUEST_TIMEOUT", 120),
        allow_anonymous_default=allow_anonymous,
        billing_mode=os.getenv("AGENTICS_BILLING_MODE", "simulated"),
        environment=environment,
        database_url=os.getenv("AGENTICS_DATABASE_URL", "").strip(),
        cors_origins=_env_list("AGENTICS_CORS_ORIGINS"),
        trust_proxy_headers=_env_bool("AGENTICS_TRUST_PROXY_HEADERS", is_production),
        cookie_name=os.getenv("AGENTICS_SESSION_COOKIE", "agentics_session"),
        cookie_secure=_env_bool("AGENTICS_COOKIE_SECURE", is_production),
        cookie_samesite=os.getenv("AGENTICS_COOKIE_SAMESITE", "lax").lower(),
        hsts_seconds=_env_int("AGENTICS_HSTS_SECONDS", 31536000 if is_production else 0),
        log_format=os.getenv("AGENTICS_LOG_FORMAT", "json" if is_production else "text").lower(),
        rate_limit_backend=os.getenv("AGENTICS_RATE_LIMIT_BACKEND", "auto").lower(),
        backup_before_migration=_env_bool("AGENTICS_BACKUP_BEFORE_MIGRATION", is_production),
    )
