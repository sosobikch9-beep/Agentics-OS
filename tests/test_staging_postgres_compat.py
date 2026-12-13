"""Staging-focused checks for PostgreSQL compatibility and safe verification.

These tests do not require a PostgreSQL server. They exercise the dialect
branches, the read-only staging verifier helpers and the worker's backend
selection with fakes. A real Supabase connection remains an external step.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from backend.agents.department_registry import _department_columns
from backend.database import (
    SCHEMA_PATH,
    Database,
    IntegrityError as DatabaseIntegrityError,
    _PgCursor,
    migration_files,
    translate_ddl,
)
from backend.services.monitoring import _database_integrity
from backend.verify_staging import _scrub, redact_url


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _FakePostgresConn:
    def __init__(self, rows=None, *, fail: bool = False):
        self.rows = rows or []
        self.fail = fail
        self.statements: list[str] = []

    def execute(self, sql, params=()):
        self.statements.append(sql)
        if self.fail:
            raise RuntimeError("connection refused")
        return _Rows(self.rows)


def test_department_columns_uses_information_schema_on_postgres():
    conn = _FakePostgresConn(rows=[{"column_name": "id"}, {"column_name": "instructions"}])
    db = SimpleNamespace(is_postgres=True)

    columns = _department_columns(db, conn)

    assert columns == {"id", "instructions"}
    assert "information_schema.columns" in conn.statements[0]
    assert "PRAGMA" not in conn.statements[0]


def test_department_columns_reads_sqlite_pragma(tmp_path):
    db = Database(tmp_path / "departments.db")
    db.init()

    with db.session() as conn:
        columns = _department_columns(db, conn)

    assert {"id", "instructions", "agents"}.issubset(columns)


def test_postgres_integrity_probe_is_labeled_and_read_only():
    class _OneRowConn:
        def __init__(self):
            self.statements: list[str] = []

        def execute(self, sql, params=()):
            self.statements.append(sql)
            return type("Cursor", (), {"fetchone": lambda self: {"ok": 1}})()

    conn = _OneRowConn()
    value, ok, scope = _database_integrity(SimpleNamespace(is_postgres=True), conn)

    assert (value, ok, scope) == ("connectivity_ok", True, "postgresql_connectivity")
    assert conn.statements == ["SELECT 1 AS ok"]


def test_postgres_integrity_probe_reports_failure_without_claiming_ok():
    value, ok, scope = _database_integrity(
        SimpleNamespace(is_postgres=True), _FakePostgresConn(fail=True)
    )

    assert value.startswith("connectivity_probe_failed")
    assert ok is False
    assert scope == "postgresql_connectivity"


def test_sqlite_integrity_still_uses_pragma(tmp_path):
    db = Database(tmp_path / "health.db")
    db.init()

    with db.session() as conn:
        value, ok, scope = _database_integrity(db, conn)

    assert value == "ok"
    assert ok is True
    assert scope == "sqlite_integrity_check"


def _strip_sql_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", "", sql, flags=re.DOTALL)
    return re.sub(r"--[^\n]*", "", sql)


def test_schema_and_all_migrations_have_no_sqlite_only_ddl():
    files = [SCHEMA_PATH, *migration_files()]
    assert len(migration_files()) == 18

    for path in files:
        executable = _strip_sql_comments(path.read_text(encoding="utf-8"))
        translated = translate_ddl(executable).upper()
        assert "AUTOINCREMENT" not in translated, path.name
        assert "PRAGMA" not in translated, path.name
        assert "WITHOUT ROWID" not in translated, path.name
        assert "INSERT OR REPLACE" not in translated, path.name


def test_url_redaction_never_exposes_password_or_query():
    url = "postgresql://agentics:s3cret@db.example.com:5432/postgres?sslmode=require"

    redacted = redact_url(url)

    assert "s3cret" not in redacted
    assert "sslmode" not in redacted
    assert redacted == "postgresql://agentics:***@db.example.com:5432/postgres"


def test_error_scrubbing_removes_password_and_full_url():
    url = "postgresql://agentics:s3cret@db.example.com:5432/postgres"
    message = f"could not connect to {url} using password s3cret"

    cleaned = _scrub(message, url)

    assert "s3cret" not in cleaned
    assert url not in cleaned
    assert "agentics:***@" in cleaned


def test_worker_uses_postgres_backend_when_url_is_given(monkeypatch, tmp_path):
    import backend.worker as worker_mod

    recorded = {}

    class _FakeDb:
        is_postgres = True

        def init(self):
            recorded["init"] = True

    class _FakeWorker:
        def __init__(self, db, **kwargs):
            recorded["db"] = db

        def request_stop(self, signum=None, frame=None):
            return None

        def register(self):
            recorded["registered"] = True

        def run(self):
            recorded["ran"] = True

        def shutdown(self):
            recorded["shutdown"] = True

    def _fake_create_database(*, url=None, default_path=None):
        recorded["url"] = url
        recorded["default_path"] = default_path
        return _FakeDb()

    monkeypatch.setattr(worker_mod, "create_database", _fake_create_database)
    monkeypatch.setattr(worker_mod, "Worker", _FakeWorker)
    monkeypatch.setattr(
        worker_mod,
        "get_config",
        lambda: SimpleNamespace(database_url="", db_path=tmp_path / "local.db"),
    )

    code = worker_mod.main(["--url", "postgresql://u:s3cret@db.example.com/postgres", "--once"])

    assert code == 0
    assert recorded["url"] == "postgresql://u:s3cret@db.example.com/postgres"
    assert recorded["init"] is True
    assert recorded["registered"] is True
    assert recorded["ran"] is True
    assert recorded["shutdown"] is True


_DriverIntegrityError = type("IntegrityError", (Exception,), {})
_DriverUniqueViolation = type("UniqueViolation", (_DriverIntegrityError,), {})


class _RaisingCursor:
    def __init__(self, exc: Exception):
        self.exc = exc

    def execute(self, *args, **kwargs):
        raise self.exc

    def executemany(self, *args, **kwargs):
        raise self.exc


def test_postgres_driver_integrity_error_is_normalised():
    cursor = _PgCursor(_RaisingCursor(_DriverUniqueViolation("duplicate key")))

    with pytest.raises(DatabaseIntegrityError):
        cursor.execute("INSERT INTO t (id) VALUES (?)", ("x",))


def test_postgres_non_integrity_errors_are_not_masked():
    class BoomError(Exception):
        pass

    cursor = _PgCursor(_RaisingCursor(BoomError("boom")))

    with pytest.raises(BoomError):
        cursor.execute("SELECT 1")


def test_automation_duplicate_path_accepts_postgres_integrity_error(monkeypatch):
    import backend.leadflow.template_runner as runner

    template = SimpleNamespace(template_id="lead_capture", version=1, name="Lead capture", steps=[])
    monkeypatch.setattr(runner, "get_template", lambda template_id: template)
    monkeypatch.setattr(
        runner,
        "parse_payload",
        lambda template_id, input_data, config: ({"idempotency_key": "once"}, {}),
    )
    calls = {"find": 0}

    def _find(db, workspace_id, template_id, key):
        calls["find"] += 1
        return None if calls["find"] == 1 else {"id": "existing-run"}

    def _boom(*args, **kwargs):
        raise DatabaseIntegrityError("duplicate key value violates unique constraint")

    monkeypatch.setattr(runner, "find_run_by_idempotency", _find)
    monkeypatch.setattr(runner, "create_workflow_run", _boom)
    monkeypatch.setattr(
        runner,
        "get_workflow_run",
        lambda db, workspace_id, run_id: {"id": run_id},
    )

    result = runner.create_automation_run(object(), "ws", "lead_capture", idempotency_key="once")

    assert result == {"id": "existing-run", "duplicate": True, "duplicate_prevented": True}
    assert calls["find"] == 2
