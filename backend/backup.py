"""Database backup CLI.

SQLite uses the online backup API (safe while the application is running).
PostgreSQL uses ``pg_dump`` and therefore requires the client binary and a
reachable server.

Examples::

    .venv/bin/python -m backend.backup
    .venv/bin/python -m backend.backup --db data/agentics.db --label manual
    AGENTICS_DATABASE_URL=postgresql://... .venv/bin/python -m backend.backup
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .config import get_config
from .database import Database, create_database


def _redact(url: str) -> str:
    if "@" not in url:
        return url
    scheme, rest = url.split("://", 1) if "://" in url else ("", url)
    credentials, host = rest.rsplit("@", 1)
    user = credentials.split(":", 1)[0]
    return f"{scheme}://{user}:***@{host}" if scheme else f"{user}:***@{host}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Back up the Agentics OS database.")
    parser.add_argument("--db", default="", help="SQLite database path.")
    parser.add_argument("--url", default="", help="PostgreSQL URL.")
    parser.add_argument("--output-dir", default="", help="Directory for the backup file.")
    parser.add_argument("--label", default="manual", help="Label included in the file name.")
    parser.add_argument("--json", action="store_true", help="Emit a JSON summary.")
    args = parser.parse_args(argv)

    config = get_config()

    if args.db:
        database = Database(args.db)
    else:
        database = create_database(url=args.url or config.database_url or None, default_path=config.db_path)

    if database.is_postgres:
        output_dir = Path(args.output_dir or config.data_dir) / "backups"
        output_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = output_dir / f"agentics-{args.label}-{stamp}.sql"
        try:
            subprocess.run(
                ["pg_dump", "--no-owner", "--no-privileges", "--file", str(target), database.url],
                check=True,
                timeout=600,
            )
        except FileNotFoundError:
            print("pg_dump is not installed; install the PostgreSQL client tools.", file=sys.stderr)
            return 2
        except subprocess.CalledProcessError as exc:
            print(f"pg_dump failed with exit code {exc.returncode}.", file=sys.stderr)
            return 1
        size = target.stat().st_size
        payload = {"database": "postgresql", "url": _redact(database.url or ""), "path": str(target), "size_bytes": size}
    else:
        path = Path(args.db) if args.db else Path(config.db_path)
        source = Database(path)
        if args.output_dir:
            # The snapshot helper writes next to the database; move it if the
            # operator asked for a different directory.
            saved = source.snapshot(label=args.label)
            if saved is None:
                print("Database file does not exist or is empty; nothing to back up.", file=sys.stderr)
                return 2
            output_dir = Path(args.output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)
            target = output_dir / saved.name
            saved.replace(target)
        else:
            target = source.snapshot(label=args.label)
            if target is None:
                print("Database file does not exist or is empty; nothing to back up.", file=sys.stderr)
                return 2
        payload = {"database": "sqlite", "path": str(target), "size_bytes": target.stat().st_size}

    if args.json:
        print(json.dumps(payload))
    else:
        print(f"Backed up {payload['database']} to {payload['path']} ({payload['size_bytes']} bytes).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
