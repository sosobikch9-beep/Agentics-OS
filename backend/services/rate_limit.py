"""Rate limiting with selectable backends.

Two backends are supported:

* ``memory`` — a sliding-window limiter local to one process. Fast, dependency
  free, and the default for development and tests.
* ``database`` — a fixed-window counter stored in the ``rate_limits`` table. It
  is shared by every web instance that points at the same database, which is the
  correct choice when running behind a load balancer with PostgreSQL.

``auto`` (the default) uses the database backend for PostgreSQL and the memory
backend for SQLite, unless ``AGENTICS_RATE_LIMIT_BACKEND`` forces one.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from typing import Any, Deque

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_BUCKETS: dict[str, Deque[float]] = {}
_LAST_CLEANUP = 0.0


class RateLimitExceeded(RuntimeError):
    def __init__(self, retry_after: int) -> None:
        super().__init__("Too many requests. Please try again shortly.")
        self.retry_after = retry_after


def enabled() -> bool:
    return os.getenv("AGENTICS_RATE_LIMIT_ENABLED", "true").lower() not in ("0", "false", "no")


def default_limit() -> int:
    try:
        return max(1, int(os.getenv("AGENTICS_RATE_LIMIT_PER_MINUTE", "120")))
    except ValueError:
        return 120


def auth_limit() -> int:
    try:
        return max(1, int(os.getenv("AGENTICS_AUTH_RATE_LIMIT_PER_MINUTE", "10")))
    except ValueError:
        return 10


def resolve_backend(db: Any = None, backend: str | None = None) -> str:
    configured = (backend or os.getenv("AGENTICS_RATE_LIMIT_BACKEND", "auto")).strip().lower()
    if configured in ("memory", "database"):
        return configured
    # auto
    if db is not None and getattr(db, "is_postgres", False):
        return "database"
    return "memory"


def _check_memory(key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
    now = time.monotonic()
    cutoff = now - window_seconds
    with _LOCK:
        bucket = _BUCKETS.setdefault(key, deque())
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(window_seconds - (now - bucket[0])))
            return False, retry_after
        bucket.append(now)
        return True, 0


def _check_database(db: Any, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
    global _LAST_CLEANUP
    now = time.time()
    window_start = int(now // window_seconds) * window_seconds
    retry_after = max(1, int(window_start + window_seconds - now))
    try:
        with db.session() as conn:
            conn.execute(
                """
                INSERT INTO rate_limits (bucket_key, window_start, count)
                VALUES (?, ?, 1)
                ON CONFLICT(bucket_key, window_start) DO UPDATE SET count = count + 1
                """,
                (key, window_start),
            )
            row = conn.execute(
                "SELECT count FROM rate_limits WHERE bucket_key = ? AND window_start = ?",
                (key, window_start),
            ).fetchone()
            count = int((row or {}).get("count") or 1)
            # Opportunistic retention: keep only the current and previous windows.
            if now - _LAST_CLEANUP > 300:
                conn.execute(
                    "DELETE FROM rate_limits WHERE window_start < ?",
                    (window_start - window_seconds,),
                )
                _LAST_CLEANUP = now
        if count > limit:
            return False, retry_after
        return True, 0
    except Exception:  # noqa: BLE001 - never take auth down because a counter failed
        logger.warning("Database rate limiter unavailable; falling back to memory.", exc_info=True)
        return _check_memory(key, limit=limit, window_seconds=window_seconds)


def check(
    key: str,
    *,
    limit: int | None = None,
    window_seconds: int = 60,
    db: Any = None,
    backend: str | None = None,
) -> tuple[bool, int]:
    """Record a hit for ``key`` and report whether it is allowed.

    Returns ``(allowed, retry_after_seconds)``. ``retry_after`` is 0 when allowed.
    """

    limit = limit if limit is not None else default_limit()
    resolved = resolve_backend(db, backend)
    if resolved == "database" and db is not None:
        return _check_database(db, key, limit=limit, window_seconds=window_seconds)
    return _check_memory(key, limit=limit, window_seconds=window_seconds)


def status(db: Any = None, backend: str | None = None) -> dict[str, Any]:
    resolved = resolve_backend(db, backend)
    detail: dict[str, Any] = {"backend": resolved, "multi_instance": resolved == "database"}
    if resolved == "database" and db is not None:
        try:
            with db.session() as conn:
                row = conn.execute("SELECT COUNT(*) AS c FROM rate_limits").fetchone()
            detail["buckets"] = int((row or {}).get("c") or 0)
        except Exception:  # noqa: BLE001
            detail["buckets"] = None
    return detail


def reset(db: Any = None) -> None:
    """Clear memory buckets and, when provided, the database counters."""

    with _LOCK:
        _BUCKETS.clear()
    if db is not None:
        try:
            with db.session() as conn:
                conn.execute("DELETE FROM rate_limits")
        except Exception:  # noqa: BLE001 - table may not exist yet
            pass
