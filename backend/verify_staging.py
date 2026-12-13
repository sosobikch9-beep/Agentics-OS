"""Read-only staging database verification CLI.

Use this after creating a Supabase project and before/after deploying the web
service. It never applies migrations, writes rows, or prints credentials::

    export AGENTICS_DATABASE_URL='postgresql://...'
    .venv/bin/python -m backend.verify_staging
    .venv/bin/python -m backend.verify_staging --url "$AGENTICS_DATABASE_URL" --json

Exit codes:

* ``0`` — connection, driver, schema and migrations all look ready.
* ``1`` — connection or query failure (driver missing, bad URL, paused DB).
* ``2`` — no PostgreSQL URL supplied.
* ``3`` — the database is reachable but migrations are pending.

The command only reads ``information_schema``, ``pg_stat_user_tables`` and
``schema_migrations``. It is intentionally separate from ``backend.migrate`` so
verification can never mutate a database by accident.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from importlib.util import find_spec
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .database import PostgresDatabase, create_database, fetch_all, fetch_one, migration_files


def redact_url(url: str) -> str:
    """Render a PostgreSQL URL with the password and query string removed."""

    try:
        parts = urlsplit(url)
    except ValueError:
        return "<redacted>"
    if not parts.scheme or not parts.hostname:
        return "<redacted>"
    user = parts.username or ""
    auth = f"{user}:***@" if user else ""
    port = f":{parts.port}" if parts.port else ""
    return urlunsplit((parts.scheme, f"{auth}{parts.hostname}{port}", parts.path or "/", "", ""))


def _scrub(text: str, url: str) -> str:
    """Remove a URL and its password from an error message before printing."""

    cleaned = str(text)
    try:
        password = urlsplit(url).password
    except ValueError:
        password = None
    if password:
        cleaned = cleaned.replace(password, "***")
    if url:
        cleaned = cleaned.replace(url, redact_url(url))
    return cleaned


def _driver() -> str | None:
    for name in ("psycopg", "psycopg2"):
        if find_spec(name) is not None:
            return name
    return None


def verify(url: str) -> dict[str, Any]:
    """Inspect a PostgreSQL database without mutating it."""

    report: dict[str, Any] = {
        "target": redact_url(url),
        "driver": _driver(),
        "connected": False,
        "database": None,
        "user": None,
        "server_version": None,
        "tables": 0,
        "estimated_rows": 0,
        "migrations_applied": 0,
        "pending": [],
        "problems": [],
    }
    if report["driver"] is None:
        report["problems"].append(
            "No PostgreSQL driver found. Install requirements-postgres.txt "
            "(psycopg[binary])."
        )
        return report

    database = create_database(url=url)
    if not isinstance(database, PostgresDatabase):
        report["problems"].append("The supplied URL is not a postgres:// or postgresql:// URL.")
        return report

    try:
        with database.session() as conn:
            identity = fetch_one(
                conn,
                "SELECT current_database() AS database, current_user AS username, "
                "version() AS server_version",
            )
            report["connected"] = True
            if identity:
                report["database"] = identity.get("database")
                report["user"] = identity.get("username")
                report["server_version"] = identity.get("server_version")

            tables = fetch_all(
                conn,
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'
                """,
            )
            report["tables"] = len(tables)

            stats = fetch_one(
                conn,
                "SELECT COALESCE(SUM(n_live_tup), 0) AS estimated_rows FROM pg_stat_user_tables",
            )
            if stats:
                report["estimated_rows"] = int(stats["estimated_rows"] or 0)

            try:
                applied = {
                    row["name"]
                    for row in fetch_all(conn, "SELECT name FROM schema_migrations")
                }
            except Exception:  # noqa: BLE001 - a fresh database has no table yet
                applied = set()
            expected = [path.name for path in migration_files()]
            report["migrations_applied"] = len(applied)
            report["pending"] = [name for name in expected if name not in applied]
    except Exception as exc:  # noqa: BLE001 - reported with credentials scrubbed
        report["problems"].append(f"Connection failed: {_scrub(exc, url)}")
        return report

    if report["tables"] == 0:
        report["problems"].append("No tables found; migrations have not been applied.")
    if report["pending"]:
        report["problems"].append(
            f"{len(report['pending'])} migration(s) pending; run backend.migrate."
        )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Agentics OS staging database check.")
    parser.add_argument("--url", default="", help="PostgreSQL URL (defaults to AGENTICS_DATABASE_URL).")
    parser.add_argument("--json", action="store_true", help="Emit a JSON report.")
    args = parser.parse_args(argv)

    url = (args.url or os.getenv("AGENTICS_DATABASE_URL", "")).strip()
    if not url.lower().startswith(("postgres://", "postgresql://")):
        print(
            "A PostgreSQL URL is required. Set AGENTICS_DATABASE_URL or pass --url. "
            "No SQLite fallback is attempted by this staging check.",
            file=sys.stderr,
        )
        return 2

    report = verify(url)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"target:            {report['target']}")
        print(f"driver:            {report['driver'] or 'missing'}")
        print(f"connected:         {report['connected']}")
        if report["connected"]:
            print(f"database:          {report['database']}")
            print(f"user:              {report['user']}")
            print(f"tables:            {report['tables']}")
            print(f"estimated rows:    {report['estimated_rows']}")
            print(f"migrations:        {report['migrations_applied']} applied")
            print("pending:           " + (", ".join(report["pending"]) or "none"))
        for problem in report["problems"]:
            print(f"problem:           {problem}", file=sys.stderr)
        if report["problems"]:
            print("status:            NOT READY", file=sys.stderr)
        else:
            print("status:            READY")

    if not report["connected"]:
        return 1
    if report["pending"] or report["tables"] == 0:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
