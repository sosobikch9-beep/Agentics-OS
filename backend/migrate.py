"""Database migration CLI.

Examples::

    .venv/bin/python -m backend.migrate --check
    .venv/bin/python -m backend.migrate            # backup + apply forward
    .venv/bin/python -m backend.migrate --down 017_v0.9_production_hardening.sql

Forward migrations are applied automatically at application startup. This CLI
exists for operators who want an explicit pre-migration backup, a dry run
(``--check``) or a reversible step (``--down``) during a rollback.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import get_config
from .database import (
    Database,
    PostgresDatabase,
    create_database,
    down_migration_for,
    fetch_all,
    migration_files,
    split_sql_statements,
    translate_ddl,
    utc_now,
)


def _open(db_path: str, url: str) -> Database | PostgresDatabase:
    if db_path:
        return Database(db_path)
    config = get_config()
    return create_database(url=url or config.database_url or None, default_path=config.db_path)


def _applied(database) -> set[str]:
    with database.session() as conn:
        return {row["name"] for row in fetch_all(conn, "SELECT name FROM schema_migrations")}


def _pending(database) -> list[Path]:
    applied = _applied(database)
    return [path for path in migration_files() if path.name not in applied]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply or inspect Agentics OS migrations.")
    parser.add_argument("--db", default="", help="SQLite database path (overrides config).")
    parser.add_argument("--url", default="", help="PostgreSQL URL (overrides config).")
    parser.add_argument("--check", action="store_true", help="Report pending migrations and exit.")
    parser.add_argument("--down", default="", help="Roll back a single migration by file name.")
    parser.add_argument("--no-backup", action="store_true", help="Skip the pre-migration SQLite backup.")
    parser.add_argument("--json", action="store_true", help="Emit a JSON summary.")
    args = parser.parse_args(argv)

    database = _open(args.db, args.url)

    if args.down:
        if not args.down.endswith(".sql"):
            parser.error("--down expects a forward migration file name ending in .sql")
        down = down_migration_for(args.down)
        if down is None:
            print(f"No down migration found for {args.down}", file=sys.stderr)
            return 2
        script = translate_ddl(down.read_text(encoding="utf-8"))
        with database.session() as conn:
            if database.is_postgres:
                for statement in split_sql_statements(script):
                    conn.execute(statement)
            else:
                conn.executescript(script)
            conn.execute("DELETE FROM schema_migrations WHERE name = ?", (args.down,))
        print(json.dumps({"rolled_back": args.down, "at": utc_now()}) if args.json else f"Rolled back {args.down}")
        return 0

    if args.check:
        # A check must never create or mutate a database. A brand-new SQLite
        # path (or one without schema_migrations) simply has every migration
        # pending; a PostgreSQL connection error is a real failure.
        if not isinstance(database, PostgresDatabase) and not Path(database.path).exists():
            pending = migration_files()
        else:
            try:
                pending = _pending(database)
            except Exception as exc:  # noqa: BLE001
                if isinstance(database, PostgresDatabase):
                    print(f"Could not inspect PostgreSQL migrations: {exc}", file=sys.stderr)
                    return 1
                pending = migration_files()
        payload = {"pending": [path.name for path in pending], "database": getattr(database, "dialect", "sqlite")}
        if args.json:
            print(json.dumps(payload))
        else:
            print("pending: " + (", ".join(payload["pending"]) or "none"))
        return 0

    pending = _pending(database) if not isinstance(database, PostgresDatabase) else []
    backup_path = None
    if not args.no_backup and database.is_postgres:
        print(
            "PostgreSQL pre-migration backups are taken with backend.backup (pg_dump); "
            "run it before applying migrations.",
            file=sys.stderr,
        )
    database.init(backup_before_migration=not args.no_backup)
    applied = sorted(_applied(database))
    payload = {
        "database": getattr(database, "dialect", "sqlite"),
        "applied": len(applied),
        "backup": str(backup_path) if backup_path else None,
        "migrations": applied,
    }
    if args.json:
        print(json.dumps(payload))
    else:
        print(f"{payload['database']}: {len(applied)} migrations applied.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
