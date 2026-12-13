"""Durable queue worker CLI (Phase D).

Run one or more worker processes against the same database (SQLite locally or
PostgreSQL in a managed deployment)::

    .venv/bin/python -m backend.worker --name worker-1 --queues default --once
    .venv/bin/python -m backend.worker --name worker-1  # uses AGENTICS_DATABASE_URL

The worker is intentionally separate from the web process. Nothing starts it
automatically, and nothing here pretends that multiple workers are running:
capacity numbers are read from the ``workers`` table, which this process updates
via its own heartbeats.

Handlers receive only the job payload and its workspace id. They never receive
an HTTP session, so they cannot bypass workspace permissions.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import socket
import threading
import time
from typing import Any, Callable

from .config import get_config
from .database import Database, PostgresDatabase, create_database
from .services import jobs, workers

logger = logging.getLogger("agentics.worker")

Handler = Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]


# ---------------------------------------------------------------------------
# Built-in handlers
# ---------------------------------------------------------------------------


def _handle_noop(payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "handled": "noop"}


def _handle_echo(payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "echo": payload}


HANDLERS: dict[str, Handler] = {
    "noop": _handle_noop,
    "echo": _handle_echo,
}


def register_handler(job_type: str, handler: Handler) -> None:
    """Register an additional job handler (used by tests and extensions)."""

    HANDLERS[job_type] = handler


class Worker:
    def __init__(
        self,
        db: Database | PostgresDatabase,
        *,
        name: str,
        queues: list[str] | None = None,
        workspace_id: str | None = None,
        kind: str = "worker",
        concurrency_limit: int = 1,
        lease_seconds: int = 60,
        poll_seconds: float = 2.0,
        max_jobs: int | None = None,
        once: bool = False,
    ) -> None:
        self.db = db
        self.name = name
        self.queues = queues or None
        self.workspace_id = workspace_id or None
        self.kind = kind
        self.concurrency_limit = concurrency_limit
        self.lease_seconds = lease_seconds
        self.poll_seconds = poll_seconds
        self.max_jobs = max_jobs
        self.once = once
        self.worker_id: str | None = None
        self.stop_event = threading.Event()
        self.processed = 0

    # -- lifecycle ---------------------------------------------------------

    def register(self) -> dict[str, Any]:
        record = workers.register_worker(
            self.db,
            name=self.name,
            kind=self.kind,
            concurrency_limit=self.concurrency_limit,
            hostname=socket.gethostname(),
            version=os.getenv("AGENTICS_WORKER_VERSION", ""),
            registered_by_workspace_id=self.workspace_id,
            metadata={"queues": self.queues or ["*"], "pid": os.getpid()},
        )
        self.worker_id = record["id"]
        logger.info("Worker %s registered as %s", self.name, self.worker_id)
        return record

    def request_stop(self, signum=None, frame=None) -> None:  # noqa: ANN001
        logger.info("Stop requested; finishing the current job.")
        self.stop_event.set()

    def shutdown(self) -> None:
        if not self.worker_id:
            return
        try:
            workers.set_worker_status(self.db, self.worker_id, "offline")
        except Exception:  # noqa: BLE001 - shutdown must never raise
            logger.exception("Could not mark worker offline")

    # -- execution ---------------------------------------------------------

    def _run_job(self, job: dict[str, Any]) -> None:
        assert self.worker_id is not None
        job_type = job["job_type"]
        handler = HANDLERS.get(job_type)
        if handler is None:
            jobs.fail(
                self.db,
                self.worker_id,
                job["id"],
                error=f"No handler registered for job type '{job_type}'.",
                error_class="no_handler",
                retryable=False,
            )
            logger.warning("No handler for %s; job %s parked in dead-letter.", job_type, job["id"])
            return

        jobs.mark_running(self.db, self.worker_id, job["id"])
        try:
            result = handler(
                dict(job.get("payload") or {}),
                {"worker_id": self.worker_id, "workspace_id": job["workspace_id"]},
            )
        except Exception as exc:  # noqa: BLE001 - handler failures are data
            logger.exception("Job %s failed", job["id"])
            jobs.fail(
                self.db,
                self.worker_id,
                job["id"],
                error=f"{type(exc).__name__}: {exc}",
                error_class="handler_error",
                retryable=True,
            )
            return
        jobs.complete(self.db, self.worker_id, job["id"], result=result)
        logger.info("Job %s (%s) completed", job["id"], job_type)

    def run(self) -> int:
        if not self.worker_id:
            self.register()

        while not self.stop_event.is_set():
            if self.max_jobs is not None and self.processed >= self.max_jobs:
                break
            job = jobs.claim_next(
                self.db,
                self.worker_id or "",
                queues=self.queues,
                workspace_id=self.workspace_id,
                lease_seconds=self.lease_seconds,
            )
            if job is None:
                if self.once or (self.max_jobs is not None and self.processed >= self.max_jobs):
                    break
                self.stop_event.wait(self.poll_seconds)
                continue

            # Keep the lease alive while long handlers run.
            lease_stop = threading.Event()

            def _renew() -> None:
                while not lease_stop.wait(max(1.0, self.lease_seconds / 3)):
                    try:
                        jobs.heartbeat(self.db, self.worker_id or "", job["id"], self.lease_seconds)
                    except Exception:  # noqa: BLE001
                        logger.exception("Lease renewal failed for %s", job["id"])
                        return

            renewer = threading.Thread(target=_renew, daemon=True)
            renewer.start()
            try:
                self._run_job(job)
            finally:
                lease_stop.set()
                renewer.join(timeout=2)
            self.processed += 1

            try:
                workers.heartbeat_worker(self.db, self.worker_id or "", active_jobs=0)
            except Exception:  # noqa: BLE001
                logger.exception("Worker heartbeat failed")

        logger.info("Worker processed %s job(s).", self.processed)
        return self.processed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run an Agentics OS background worker.")
    parser.add_argument("--name", default=f"worker-{socket.gethostname()}", help="Worker name.")
    parser.add_argument("--queues", default="", help="Comma-separated queues (default: all).")
    parser.add_argument("--workspace", default="", help="Restrict to a single workspace id.")
    parser.add_argument("--kind", default="worker", choices=["worker", "ai", "automation", "scheduler", "monitor"])
    parser.add_argument("--concurrency", type=int, default=1, help="Advertised concurrency limit.")
    parser.add_argument("--lease-seconds", type=int, default=60)
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    parser.add_argument("--max-jobs", type=int, default=None, help="Stop after N jobs.")
    parser.add_argument("--once", action="store_true", help="Drain at most one batch then exit.")
    parser.add_argument("--db", default="", help="Override the SQLite database path.")
    parser.add_argument("--url", default="", help="PostgreSQL URL (overrides AGENTICS_DATABASE_URL).")
    parser.add_argument("--log-level", default="INFO")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    config = get_config()
    if args.db:
        db = Database(args.db)
    else:
        db = create_database(
            url=args.url or config.database_url or None,
            default_path=config.db_path,
        )
    db.init()

    queues = [item.strip() for item in args.queues.split(",") if item.strip()]
    worker = Worker(
        db,
        name=args.name,
        queues=queues,
        workspace_id=args.workspace,
        kind=args.kind,
        concurrency_limit=max(1, args.concurrency),
        lease_seconds=max(5, args.lease_seconds),
        poll_seconds=max(0.2, args.poll_seconds),
        max_jobs=args.max_jobs,
        once=args.once,
    )
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, worker.request_stop)
        except (ValueError, OSError):  # not on the main thread
            pass
    try:
        worker.register()
        worker.run()
    finally:
        worker.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
