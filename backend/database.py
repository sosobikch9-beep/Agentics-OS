"""Database access layer.

SQLite remains the default for local development and the test suite. An optional
PostgreSQL backend is selected when ``AGENTICS_DATABASE_URL`` (or an explicit
URL) starts with ``postgres://`` or ``postgresql://``.

The rest of the application keeps using the small ``conn.execute(...)`` /
``fetch_one(...)`` / ``fetch_all(...)`` surface. The PostgreSQL wrapper translates
the handful of SQLite idioms the codebase uses (``?`` placeholders,
``INSERT OR IGNORE``, ``last_insert_rowid()``, ``GROUP_CONCAT``,
``MAX(0, ...)``, ``datetime('now', ...)`` and ``COLLATE NOCASE``) into their
PostgreSQL equivalents so services do not need a second SQL dialect.

PostgreSQL support is intentionally lazy: importing this module never requires a
driver. Install one of ``psycopg[binary]`` or ``psycopg2-binary`` to use it.
Tests exercise the translation layer with a fake driver when no real server is
available; an actual PostgreSQL server is still required for a true integration
test (documented in docs/DEPLOYMENT.md).
"""

from __future__ import annotations

import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA_PATH = Path(__file__).resolve().parent / "db" / "schema.sql"
MIGRATIONS_DIR = SCHEMA_PATH.parent / "migrations"


class DatabaseError(RuntimeError):
    """Raised when a database backend cannot be initialised."""


class IntegrityError(DatabaseError):
    """Backend-neutral integrity violation (unique, foreign key, ...).

    SQLite raises ``sqlite3.IntegrityError`` while psycopg raises its own
    subclass hierarchy. Services that need to handle duplicates catch this type
    instead of importing a driver.
    """


def _normalise_driver_error(exc: Exception) -> Exception:
    """Translate a driver integrity error into :class:`IntegrityError`."""

    for cls in type(exc).__mro__:
        if cls.__name__ == "IntegrityError":
            return IntegrityError(str(exc))
    return exc


# ---------------------------------------------------------------------------
# SQL helpers shared by both backends
# ---------------------------------------------------------------------------


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def migration_files() -> list[Path]:
    """Return forward migration files only (``*.down.sql`` is excluded)."""

    return [
        path
        for path in sorted(MIGRATIONS_DIR.glob("*.sql"))
        if not path.name.endswith(".down.sql")
    ]


def down_migration_for(name: str) -> Path | None:
    stem = name[:-4] if name.endswith(".sql") else name
    candidate = MIGRATIONS_DIR / f"{stem}.down.sql"
    return candidate if candidate.is_file() else None


def _translate_placeholders(sql: str, *, escape_percent: bool = True) -> str:
    """Replace ``?`` with ``%s`` outside single/double quoted literals.

    When parameters are supplied, percent signs are escaped so psycopg does not
    treat them as format specifiers. The placeholder sentinel is restored after
    escaping so ``%s`` itself is never doubled.
    """

    out: list[str] = []
    quote: str | None = None
    index = 0
    length = len(sql)
    while index < length:
        char = sql[index]
        if quote:
            if char == quote:
                if index + 1 < length and sql[index + 1] == quote:
                    out.append(char)
                    out.append(sql[index + 1])
                    index += 2
                    continue
                quote = None
            if char == "%" and escape_percent:
                out.append("%%")
                index += 1
                continue
            out.append(char)
            index += 1
            continue
        if char in ("'", '"'):
            quote = char
            out.append(char)
            index += 1
            continue
        if char == "?":
            out.append("\x00PARAM\x00")
            index += 1
            continue
        if char == "%" and escape_percent:
            out.append("%%")
            index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out).replace("\x00PARAM\x00", "%s")


def translate_sql(sql: str, *, escape_percent: bool = True) -> str:
    """Translate SQLite-flavoured SQL into PostgreSQL-flavoured SQL."""

    translated = sql
    # INSERT OR IGNORE -> INSERT ... ON CONFLICT DO NOTHING
    if re.match(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b", translated, flags=re.IGNORECASE):
        translated = re.sub(
            r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b",
            "INSERT INTO",
            translated,
            count=1,
            flags=re.IGNORECASE,
        )
        stripped = translated.rstrip().rstrip(";")
        translated = f"{stripped} ON CONFLICT DO NOTHING"

    translated = re.sub(
        r"\blast_insert_rowid\s*\(\s*\)",
        "LASTVAL()",
        translated,
        flags=re.IGNORECASE,
    )
    translated = re.sub(
        r"GROUP_CONCAT\s*\(([^,()]+),\s*CHAR\s*\(\s*31\s*\)\s*\)",
        r"STRING_AGG(\1, CHR(31))",
        translated,
        flags=re.IGNORECASE,
    )
    translated = re.sub(
        r"\bMAX\s*\(\s*0\s*,",
        "GREATEST(0,",
        translated,
        flags=re.IGNORECASE,
    )
    translated = re.sub(
        r"\b([A-Za-z_][\w.]*)\s+COLLATE\s+NOCASE\b",
        r"LOWER(\1)",
        translated,
        flags=re.IGNORECASE,
    )

    def _datetime_second(match: re.Match[str]) -> str:
        seconds = int(match.group(1) or 0)
        interval = f"INTERVAL '{seconds} seconds'"
        return (
            "(to_char((NOW() AT TIME ZONE 'UTC') + "
            f"{interval}, 'YYYY-MM-DD\"T\"HH24:MI:SS') || '+00:00')"
        )

    translated = re.sub(
        r"\bdatetime\s*\(\s*'now'\s*,\s*'([+-]?\d+)\s+seconds?'\s*\)",
        _datetime_second,
        translated,
        flags=re.IGNORECASE,
    )
    translated = re.sub(
        r"\bdatetime\s*\(\s*'now'\s*\)",
        "(to_char((NOW() AT TIME ZONE 'UTC'), 'YYYY-MM-DD\"T\"HH24:MI:SS') || '+00:00')",
        translated,
        flags=re.IGNORECASE,
    )

    return _translate_placeholders(translated, escape_percent=escape_percent)


def translate_ddl(sql: str) -> str:
    """Translate SQLite DDL used by ``schema.sql`` / migrations."""

    translated = re.sub(
        r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT",
        "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY",
        sql,
        flags=re.IGNORECASE,
    )
    return translated


def split_sql_statements(script: str) -> list[str]:
    """Split a SQL script on top-level semicolons.

    Handles single/double quotes and both ``--`` and ``/* */`` comments so
    migrations can be executed one statement at a time on drivers that do not
    accept multi-statement ``execute``.
    """

    statements: list[str] = []
    buffer: list[str] = []
    quote: str | None = None
    index = 0
    length = len(script)
    while index < length:
        char = script[index]
        nxt = script[index + 1] if index + 1 < length else ""
        if quote:
            buffer.append(char)
            if char == quote:
                if nxt == quote:
                    buffer.append(nxt)
                    index += 2
                    continue
                quote = None
            index += 1
            continue
        if char in ("'", '"'):
            quote = char
            buffer.append(char)
            index += 1
            continue
        if char == "-" and nxt == "-":
            end = script.find("\n", index)
            if end == -1:
                break
            buffer.append(script[index:end])
            index = end
            continue
        if char == "/" and nxt == "*":
            end = script.find("*/", index + 2)
            if end == -1:
                break
            buffer.append(script[index : end + 2])
            index = end + 2
            continue
        if char == ";":
            statement = "".join(buffer).strip()
            if statement:
                statements.append(statement)
            buffer = []
            index += 1
            continue
        buffer.append(char)
        index += 1
    tail = "".join(buffer).strip()
    if tail:
        statements.append(tail)
    return statements


# ---------------------------------------------------------------------------
# SQLite backend (default)
# ---------------------------------------------------------------------------


class Database:
    """SQLite backend. One short-lived connection per unit of work."""

    dialect = "sqlite"
    is_postgres = False

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.url: str | None = None

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 15000")
        return conn

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def close(self) -> None:  # parity with the PostgreSQL backend
        return None

    def _applied(self, conn) -> set[str]:
        return {row["name"] for row in fetch_all(conn, "SELECT name FROM schema_migrations")}

    def snapshot(self, *, label: str = "pre-migration") -> Path | None:
        """Create an online SQLite backup and return its path."""

        if not self.path.exists() or self.path.stat().st_size == 0:
            return None
        backup_dir = self.path.parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = backup_dir / f"agentics-{label}-{stamp}.db"
        counter = 1
        while target.exists():
            target = backup_dir / f"agentics-{label}-{stamp}-{counter}.db"
            counter += 1
        source = sqlite3.connect(str(self.path), timeout=15)
        try:
            destination = sqlite3.connect(str(target), timeout=15)
            try:
                source.backup(destination)
            finally:
                destination.close()
        finally:
            source.close()
        return target

    def init(self, *, backup_before_migration: bool = False) -> None:
        schema = SCHEMA_PATH.read_text(encoding="utf-8")
        with self.session() as conn:
            conn.executescript(schema)

        with self.session() as conn:
            pending = [path for path in migration_files() if path.name not in self._applied(conn)]

        if backup_before_migration and pending:
            self.snapshot()

        with self.session() as conn:
            conn.executescript(schema)
            applied = self._applied(conn)
            for path in migration_files():
                if path.name in applied:
                    continue
                conn.executescript(path.read_text(encoding="utf-8"))
                conn.execute(
                    "INSERT INTO schema_migrations (name, applied_at) VALUES (?, ?)",
                    (path.name, utc_now()),
                )


# ---------------------------------------------------------------------------
# PostgreSQL backend (optional)
# ---------------------------------------------------------------------------


class _PgCursor:
    def __init__(self, cursor: Any, *, translate: bool = True) -> None:
        self._cursor = cursor
        self._translate = translate

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> "_PgCursor":
        statement = translate_sql(sql, escape_percent=bool(params)) if self._translate else sql
        try:
            if params:
                self._cursor.execute(statement, tuple(params))
            else:
                self._cursor.execute(statement)
        except Exception as exc:  # noqa: BLE001 - normalised, then re-raised
            translated = _normalise_driver_error(exc)
            if translated is exc:
                raise
            raise translated from exc
        return self

    def executemany(self, sql: str, rows: Any) -> "_PgCursor":
        statement = translate_sql(sql, escape_percent=True) if self._translate else sql
        try:
            self._cursor.executemany(statement, rows)
        except Exception as exc:  # noqa: BLE001 - normalised, then re-raised
            translated = _normalise_driver_error(exc)
            if translated is exc:
                raise
            raise translated from exc
        return self

    @property
    def rowcount(self) -> int:
        return int(self._cursor.rowcount)

    @property
    def lastrowid(self) -> int | None:
        return getattr(self._cursor, "lastrowid", None)

    @property
    def description(self):
        return self._cursor.description

    def _row(self, row: Any) -> dict[str, Any] | None:
        if row is None:
            return None
        if isinstance(row, dict):
            return dict(row)
        columns = [column[0] for column in (self._cursor.description or [])]
        return dict(zip(columns, row))

    def fetchone(self) -> dict[str, Any] | None:
        return self._row(self._cursor.fetchone())

    def fetchall(self) -> list[dict[str, Any]]:
        return [dict(item) for item in (self._row(row) for row in self._cursor.fetchall()) if item is not None]

    def __iter__(self):
        for row in self._cursor:
            yield self._row(row)

    def close(self) -> None:
        self._cursor.close()


class _PgConnection:
    def __init__(self, raw: Any) -> None:
        self._raw = raw

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> _PgCursor:
        cursor = _PgCursor(self._raw.cursor())
        return cursor.execute(sql, params)

    def executemany(self, sql: str, rows: Any) -> _PgCursor:
        cursor = _PgCursor(self._raw.cursor())
        return cursor.executemany(sql, rows)

    def cursor(self) -> _PgCursor:
        return _PgCursor(self._raw.cursor())

    def commit(self) -> None:
        self._raw.commit()

    def rollback(self) -> None:
        self._raw.rollback()

    def close(self) -> None:
        self._raw.close()


class PostgresDatabase:
    """PostgreSQL backend. Requires ``psycopg`` or ``psycopg2``."""

    dialect = "postgresql"
    is_postgres = True

    def __init__(self, url: str) -> None:
        self.url = url.strip()
        if not self.url:
            raise DatabaseError("A PostgreSQL URL is required.")
        self.path: Path | None = None

    @staticmethod
    def _import_driver():
        try:
            import psycopg  # type: ignore

            return "psycopg", psycopg
        except ImportError:
            pass
        try:
            import psycopg2  # type: ignore

            return "psycopg2", psycopg2
        except ImportError as exc:
            raise DatabaseError(
                "PostgreSQL support requires psycopg or psycopg2. "
                "Install requirements-postgres.txt."
            ) from exc

    def connect(self) -> _PgConnection:
        driver_name, driver = self._import_driver()
        raw = driver.connect(self.url)
        if driver_name == "psycopg2":
            raw.autocommit = False
        try:
            # A statement timeout protects every request/worker connection from
            # a stuck query. It is safe on both drivers.
            cursor = raw.cursor()
            cursor.execute("SET statement_timeout = 30000")
            cursor.close()
            raw.commit()
        except Exception:  # noqa: BLE001 - non-fatal for drivers/pools
            try:
                raw.rollback()
            except Exception:  # noqa: BLE001
                pass
        return _PgConnection(raw)

    @contextmanager
    def session(self) -> Iterator[_PgConnection]:
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def close(self) -> None:
        return None

    def _applied(self, conn) -> set[str]:
        return {row["name"] for row in fetch_all(conn, "SELECT name FROM schema_migrations")}

    def snapshot(self, *, label: str = "pre-migration") -> Path | None:
        """PostgreSQL backups are taken with ``pg_dump`` by ``backend/backup.py``."""

        return None

    def init(self, *, backup_before_migration: bool = False) -> None:
        schema = translate_ddl(SCHEMA_PATH.read_text(encoding="utf-8"))
        with self.session() as conn:
            for statement in split_sql_statements(schema):
                conn.execute(statement)

        with self.session() as conn:
            applied = self._applied(conn)
            pending = [path for path in migration_files() if path.name not in applied]

        if backup_before_migration and pending:
            # Automatic pg_dump is intentionally not attempted here; use the
            # migrate CLI which performs an explicit dump first.
            pass

        with self.session() as conn:
            applied = self._applied(conn)
            for path in migration_files():
                if path.name in applied:
                    continue
                script = translate_ddl(path.read_text(encoding="utf-8"))
                for statement in split_sql_statements(script):
                    conn.execute(statement)
                conn.execute(
                    "INSERT INTO schema_migrations (name, applied_at) VALUES (?, ?)",
                    (path.name, utc_now()),
                )


# ---------------------------------------------------------------------------
# Factory and row helpers
# ---------------------------------------------------------------------------


def create_database(
    path: str | Path | None = None,
    *,
    url: str | None = None,
    default_path: str | Path | None = None,
) -> "Database | PostgresDatabase":
    """Return a database backend.

    Resolution order: explicit ``url``, ``AGENTICS_DATABASE_URL``, then SQLite at
    ``path``/``default_path``. A PostgreSQL URL always wins; an empty SQLite path
    falls back to ``default_path`` or the current directory.
    """

    database_url = (url if url is not None else os.getenv("AGENTICS_DATABASE_URL", "")).strip()
    if database_url.lower().startswith(("postgres://", "postgresql://")):
        return PostgresDatabase(database_url)
    if database_url:
        raise DatabaseError(
            "Unsupported AGENTICS_DATABASE_URL scheme. Use postgresql:// or postgres:// "
            "for PostgreSQL, or leave it empty for SQLite."
        )
    target = path or default_path or Path("data") / "agentics.db"
    return Database(target)


def fetch_one(conn: Any, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> dict[str, Any] | None:
    row = conn.execute(sql, params).fetchone()
    if row is None:
        return None
    if isinstance(row, dict):
        return dict(row)
    return dict(row)


def fetch_all(conn: Any, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[dict[str, Any]]:
    rows = conn.execute(sql, params).fetchall()
    return [dict(row) if not isinstance(row, dict) else dict(row) for row in rows]


__all__ = [
    "Database",
    "PostgresDatabase",
    "DatabaseError",
    "IntegrityError",
    "create_database",
    "fetch_one",
    "fetch_all",
    "utc_now",
    "translate_sql",
    "translate_ddl",
    "split_sql_statements",
    "migration_files",
    "down_migration_for",
    "SCHEMA_PATH",
    "MIGRATIONS_DIR",
]
