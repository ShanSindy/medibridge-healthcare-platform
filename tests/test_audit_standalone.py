"""
audit.log_audit_event in its three modes, against this session's disposable database.

The contract tests have fixed expectations and were run against the previous
database.get_connection() implementation of the standalone mode before the change: the
persisted row read back on an independent connection, None returned, validation before any
database work, native psycopg errors (no SQLAlchemy wrapper, no chained cause) with nothing
persisted, and the caller's transaction left entirely to the caller (native psycopg or
SQLAlchemy connection: nothing committed, rolled back or closed, no second connection). The
remaining tests cover what the move adds: the standalone event in one managed read-write
transaction on the shared engine with a clean pool afterwards, and no application module
using the legacy connection helper.
"""

import ast
import json
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest
from psycopg import errors

import audit
import database
import db_engine
from tests.pg_helpers import verified_connection, verified_engine

ROOT = Path(__file__).resolve().parent.parent
EVENT = {
    "action": "synthetic.check",
    "resource_type": "system",
    "outcome": "success",
    "resource_id": "SYN-M13-1",
    "details": {"source": "test"},
}


@pytest.fixture
def direct(disposable_database):
    with verified_connection(disposable_database) as conn:
        yield conn


@pytest.fixture
def actor(direct):
    return direct.execute(
        "INSERT INTO users (username, email, password_hash, role) "
        "VALUES ('synthetic.auditor', 'auditor@example.org', 'not-a-real-hash', 'admin') "
        "RETURNING id"
    ).fetchone()[0]


def audit_rows(direct):
    return direct.execute(
        "SELECT user_id, action, resource_type, resource_id, outcome, details "
        "FROM audit_logs ORDER BY id"
    ).fetchall()


@contextmanager
def no_other_connections(monkeypatch):
    """Fails the test if anything opens a legacy connection or a shared-engine connection."""

    def refuse(*args, **kwargs):
        raise AssertionError("a second connection was opened")

    monkeypatch.setattr(database, "get_connection", refuse)
    monkeypatch.setattr(db_engine, "get_engine", refuse)
    yield


# --- contract: the standalone mode ---------------------------------------------------------


def test_a_standalone_event_is_committed_with_its_fields(direct, actor):
    assert audit.log_audit_event(user_id=actor, **EVENT) is None

    assert audit_rows(direct) == [
        (actor, "synthetic.check", "system", "SYN-M13-1", "success", {"source": "test"})
    ]


def test_a_standalone_event_without_optional_fields(direct):
    audit.log_audit_event(action="synthetic.check", resource_type="system", outcome="failure")

    assert audit_rows(direct) == [(None, "synthetic.check", "system", None, "failure", None)]


@pytest.mark.parametrize("outcome", ["pending", "", "SUCCESS"])
def test_an_invalid_outcome_is_refused_before_any_database_work(monkeypatch, direct, outcome):
    with no_other_connections(monkeypatch), pytest.raises(ValueError, match="Audit outcome"):
        audit.log_audit_event(action="synthetic.check", resource_type="system", outcome=outcome)

    assert audit_rows(direct) == []


@pytest.mark.parametrize(
    ("overrides", "native"),
    [
        ({"user_id": 999_999}, errors.ForeignKeyViolation),  # not a user
        ({"action": None}, errors.NotNullViolation),
    ],
    ids=["foreign-key", "not-null"],
)
def test_a_failing_standalone_event_raises_the_native_error_and_persists_nothing(
    direct, overrides, native
):
    with pytest.raises(psycopg.Error) as raised:
        audit.log_audit_event(**{**EVENT, **overrides})

    assert type(raised.value) is native
    assert raised.value.__cause__ is None
    assert audit_rows(direct) == []
    audit.log_audit_event(**EVENT)  # the next event is written normally
    assert len(audit_rows(direct)) == 1


# --- contract: caller-owned connections -----------------------------------------------------


@pytest.mark.parametrize("ending", ["commit", "rollback"])
def test_a_native_caller_connection_keeps_its_transaction(
    monkeypatch, disposable_database, direct, actor, ending
):
    with verified_connection(disposable_database) as caller:
        caller.autocommit = False
        with no_other_connections(monkeypatch):
            audit.log_audit_event(user_id=actor, connection=caller, **EVENT)
        assert caller.info.transaction_status == psycopg.pq.TransactionStatus.INTRANS
        assert not caller.closed
        assert audit_rows(direct) == []  # not committed by the audit call
        getattr(caller, ending)()

    expected = [(actor, "synthetic.check", "system", "SYN-M13-1", "success", {"source": "test"})]
    assert audit_rows(direct) == (expected if ending == "commit" else [])


@pytest.mark.parametrize("ending", ["commit", "rollback"])
def test_a_sqlalchemy_caller_connection_keeps_its_transaction(
    monkeypatch, disposable_database, direct, actor, ending
):
    with verified_engine(disposable_database) as engine, engine.connect() as caller:
        transaction = caller.begin()
        with no_other_connections(monkeypatch):
            audit.log_audit_event(user_id=actor, connection=caller, **EVENT)
        assert caller.in_transaction()
        assert not caller.closed
        assert audit_rows(direct) == []
        getattr(transaction, ending)()

    assert len(audit_rows(direct)) == (1 if ending == "commit" else 0)


# --- the move: the standalone event in a managed transaction ------------------------------


@pytest.fixture
def engine(disposable_database, monkeypatch):
    with verified_engine(
        disposable_database,
        DB_POOL_SIZE="1",
        DB_POOL_MAX_OVERFLOW="0",
        DB_POOL_TIMEOUT_SECONDS="5",
        DB_STATEMENT_TIMEOUT_SECONDS="2",
        DB_LOCK_TIMEOUT_SECONDS="1",
    ) as test_engine:
        monkeypatch.setattr(db_engine, "_engine", test_engine)
        yield test_engine


def test_a_standalone_event_uses_one_managed_transaction(monkeypatch, engine, direct):
    real = audit.write_transaction
    blocks = []

    @contextmanager
    def observed():
        with real() as conn:
            blocks.append(
                tuple(
                    conn.exec_driver_sql(f"SHOW {s}").scalar_one()
                    for s in ("transaction_read_only", "statement_timeout", "lock_timeout")
                )
            )
            yield conn

    def refuse_legacy_connection():
        raise AssertionError("the standalone audit event opened a legacy connection")

    monkeypatch.setattr(audit, "write_transaction", observed)
    monkeypatch.setattr(database, "get_connection", refuse_legacy_connection)

    audit.log_audit_event(**EVENT)
    with pytest.raises(errors.ForeignKeyViolation):
        audit.log_audit_event(**{**EVENT, "user_id": 999_999})

    assert blocks == [("off", "2s", "1s")] * 2
    assert [row[1] for row in audit_rows(direct)] == ["synthetic.check"]
    assert engine.pool.checkedout() == 0


def test_no_application_module_uses_the_legacy_connection_helper():
    """Only migrate.py (historical migrations) may use database.get_connection()."""
    skipped = {"tests", "frontend", "node_modules", "venv", "build", "dist"}
    users = set()
    for path in ROOT.rglob("*.py"):
        parts = path.relative_to(ROOT).parts
        if any(part in skipped or part.startswith(".") for part in parts[:-1]):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name | ast.Attribute):
                name = getattr(node, "id", None) or getattr(node, "attr", None)
            elif isinstance(node, ast.alias):  # from database import get_connection [as x]
                name = node.name
            elif isinstance(node, ast.Constant):  # getattr(database, "get_connection")
                name = node.value
            else:
                continue
            if name == "get_connection":
                users.add("/".join(parts))
    assert users == {"migrate.py"}


def test_json_details_are_stored_as_given(direct):
    details = {"nested": {"count": 2}, "list": [1, "two"], "text": "ünïcode"}
    audit.log_audit_event(
        action="synthetic.check", resource_type="system", outcome="success", details=details
    )

    assert audit_rows(direct)[0][5] == json.loads(json.dumps(details))
