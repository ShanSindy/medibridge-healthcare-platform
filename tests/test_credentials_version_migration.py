"""
Revision 0002: users.credentials_version (P5-M2A).

Every upgrade runs in a new disposable database created and dropped through the harness.
The session database is only read (its expected schemas are built in rolled-back scratch
schemas, as in test_alembic_baseline.py). Lock-holding sessions have a server-side bound
(idle_in_transaction_session_timeout) and are always released.
"""

from pathlib import Path

import alembic.op
import psycopg
import pytest
from alembic.config import Config

import db_schema
import schema_inspection as si
from alembic import command
from tests import db_safety
from tests.disposable_database import DisposableDatabase
from tests.pg_helpers import verified_connection, verified_engine

ROOT = Path(__file__).resolve().parents[1]
HEAD = db_schema.HEAD_REVISION
BASELINE = db_schema.BASELINE_REVISION
SCRATCH_HEAD = "schema_expected_head_0002"


@pytest.fixture
def fresh_db(test_database_config):
    database = DisposableDatabase(test_database_config, db_safety.new_database_name())
    try:
        database.create()
        yield database
    finally:
        database.drop()
        assert database.dropped


@pytest.fixture(scope="session")
def expected_head(disposable_database):
    with session_transaction(disposable_database) as conn:
        si.materialize_expected(conn, db_schema.head_metadata, SCRATCH_HEAD)
        return si.snapshot(conn, SCRATCH_HEAD)


@pytest.fixture(scope="session")
def expected_baseline(disposable_database):
    with session_transaction(disposable_database) as conn:
        si.materialize_expected(conn, db_schema.metadata, "schema_expected_baseline_0002")
        return si.snapshot(conn, "schema_expected_baseline_0002")


def session_transaction(database):
    from contextlib import contextmanager

    @contextmanager
    def ctx():
        with verified_connection(database) as conn:
            conn.autocommit = False
            try:
                conn.execute("SET LOCAL lock_timeout = '5s'")
                yield conn
            finally:
                conn.rollback()

    return ctx()


def upgrade(database, revision=HEAD, *, database_name=None):
    """`alembic upgrade REVISION` on `database`, through an identity-verified engine."""
    config = Config(str(ROOT / "alembic.ini"))
    with verified_engine(database, DB_NAME=database.name) as engine:
        with engine.connect() as connection:
            connection.commit()
            config.attributes["connection"] = connection
            config.attributes["database_name"] = database_name or database.name
            command.upgrade(config, revision)
            connection.commit()


def run(database, statement, params=None):
    with verified_connection(database) as conn:
        conn.execute(statement, params)


def query(database, statement, params=None):
    with verified_connection(database) as conn:
        return conn.execute(statement, params).fetchall()


def classify(database, expected, expected_head):
    with verified_connection(database) as conn:
        conn.autocommit = False
        try:
            conn.execute("SET TRANSACTION READ ONLY")
            return si.inspect_migration_state(
                conn, database_name=database.name, expected=expected, expected_head=expected_head
            )
        finally:
            conn.rollback()


def versions(database):
    return [row[0] for row in query(database, "SELECT version_num FROM alembic_version")]


def public_schema(database):
    with verified_connection(database) as conn:
        conn.autocommit = False
        try:
            conn.execute("SET TRANSACTION READ ONLY")
            return si.snapshot(conn, "public", (si.ALEMBIC_TABLE,))
        finally:
            conn.rollback()


# --- fresh installation and supported upgrade paths ----------------------------------


def test_a_fresh_database_upgrades_to_head_and_matches_the_head_metadata(fresh_db, expected_head):
    upgrade(fresh_db)

    assert versions(fresh_db) == [HEAD]
    assert si.differences(expected_head, public_schema(fresh_db)) == []


def test_a_fresh_head_database_is_classified_as_head(fresh_db, expected_baseline, expected_head):
    upgrade(fresh_db)

    assert classify(fresh_db, expected_baseline, expected_head) == si.MigrationState(
        si.ALEMBIC_HEAD_STATE, ()
    )


def test_a_baseline_database_upgrades_to_head_and_keeps_its_rows(
    fresh_db, expected_baseline, expected_head
):
    upgrade(fresh_db, BASELINE)
    run(
        fresh_db,
        """
        INSERT INTO users (username, email, password_hash, role, is_active)
        VALUES ('synthetic.one', 'one@example.org', 'synthetic-hash-1', 'viewer', TRUE),
               ('synthetic.two', 'two@example.org', 'synthetic-hash-2', 'admin', FALSE)
        """,
    )
    assert classify(fresh_db, expected_baseline, expected_head).state == si.ALEMBIC_BASELINE_STATE

    upgrade(fresh_db, HEAD)

    assert versions(fresh_db) == [HEAD]
    rows = query(
        fresh_db,
        "SELECT username, email, role, is_active, credentials_version FROM users ORDER BY username",
    )
    assert rows == [
        ("synthetic.one", "one@example.org", "viewer", True, 1),
        ("synthetic.two", "two@example.org", "admin", False, 1),
    ]
    assert classify(fresh_db, expected_baseline, expected_head).state == si.ALEMBIC_HEAD_STATE


def test_new_users_receive_version_one_by_default(fresh_db):
    upgrade(fresh_db)
    run(
        fresh_db,
        "INSERT INTO users (username, email, password_hash) "
        "VALUES ('synthetic.new', 'n@example.org', 'h')",
    )

    assert query(fresh_db, "SELECT credentials_version FROM users") == [(1,)]


def test_repeated_head_upgrade_changes_nothing(fresh_db):
    upgrade(fresh_db)
    run(
        fresh_db,
        "INSERT INTO users (username, email, password_hash) VALUES ('s', 's@example.org', 'h')",
    )
    before = query(fresh_db, "SELECT id, credentials_version FROM users")

    upgrade(fresh_db)

    assert versions(fresh_db) == [HEAD]
    assert query(fresh_db, "SELECT id, credentials_version FROM users") == before


# --- constraints -----------------------------------------------------------------------


@pytest.fixture
def head_db(fresh_db):
    upgrade(fresh_db)
    run(
        fresh_db,
        "INSERT INTO users (username, email, password_hash) VALUES ('s', 's@example.org', 'h')",
    )
    return fresh_db


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE users SET credentials_version = NULL",
        "UPDATE users SET credentials_version = 0",
        "UPDATE users SET credentials_version = -1",
    ],
)
def test_null_zero_and_negative_versions_are_rejected(head_db, statement):
    with pytest.raises(psycopg.Error) as caught:
        run(head_db, statement)

    assert caught.value.sqlstate in ("23502", "23514")  # not-null or check violation


def test_a_zero_version_cannot_be_inserted(head_db):
    with pytest.raises(psycopg.errors.CheckViolation):
        run(
            head_db,
            run(
                head_db,
                "INSERT INTO users (username, email, password_hash, credentials_version) "
                "VALUES ('t', 't@example.org', 'h', 0)",
            ),
        )


def test_an_increment_past_the_integer_maximum_fails_and_never_wraps(head_db):
    run(head_db, "UPDATE users SET credentials_version = 2147483647")

    with pytest.raises(psycopg.errors.NumericValueOutOfRange):
        run(head_db, "UPDATE users SET credentials_version = credentials_version + 1")
    assert query(head_db, "SELECT credentials_version FROM users") == [(2147483647,)]


# --- refusals --------------------------------------------------------------------------


def test_a_drifted_head_database_is_refused_and_classified(
    fresh_db, expected_baseline, expected_head
):
    upgrade(fresh_db)
    run(fresh_db, "ALTER TABLE users DROP CONSTRAINT users_credentials_version_positive")

    state = classify(fresh_db, expected_baseline, expected_head)

    assert state.state == si.SCHEMA_DRIFT
    assert state.reasons


def test_a_head_database_missing_the_column_is_refused_and_classified(
    fresh_db, expected_baseline, expected_head
):
    upgrade(fresh_db)
    run(fresh_db, "ALTER TABLE users DROP COLUMN credentials_version")

    assert classify(fresh_db, expected_baseline, expected_head).state == si.SCHEMA_DRIFT


def test_an_unknown_alembic_revision_is_refused_before_any_change(
    fresh_db, expected_baseline, expected_head
):
    upgrade(fresh_db, BASELINE)
    run(fresh_db, "UPDATE alembic_version SET version_num = 'bogus_revision'")

    assert classify(fresh_db, expected_baseline, expected_head).state == si.UNSUPPORTED
    with pytest.raises(Exception, match="not empty and not at the Alembic baseline"):
        upgrade(fresh_db, HEAD)
    assert versions(fresh_db) == ["bogus_revision"]


def test_the_wrong_database_is_refused_for_head(fresh_db):
    with pytest.raises(Exception, match=r"expected database|not attached"):
        upgrade(fresh_db, HEAD, database_name="medibridge_test_0000000000000000")
    assert versions_or_none(fresh_db) is None


def versions_or_none(database):
    rows = query(database, "SELECT to_regclass('public.alembic_version') IS NOT NULL")
    return versions(database) if rows[0][0] else None


def test_an_advisory_lock_held_elsewhere_refuses_the_head_upgrade(fresh_db):
    holder = psycopg.connect(**fresh_db.config.connect_kwargs(fresh_db.name))
    try:
        holder.execute("SET idle_in_transaction_session_timeout = '60s'")
        holder.execute("SELECT pg_advisory_lock(%s)", (si.MIGRATION_LOCK_KEY,))
        with pytest.raises(Exception, match="migration lock"):
            upgrade(fresh_db)
    finally:
        holder.close()


def test_a_lock_held_on_users_fails_the_upgrade_within_the_timeout(
    fresh_db, expected_baseline, expected_head
):
    upgrade(fresh_db, BASELINE)
    holder = psycopg.connect(**fresh_db.config.connect_kwargs(fresh_db.name))
    try:
        holder.execute("SET idle_in_transaction_session_timeout = '60s'")
        holder.execute("BEGIN")
        holder.execute("LOCK TABLE users IN ACCESS SHARE MODE")
        with pytest.raises(Exception, match="lock timeout") as caught:
            upgrade(fresh_db, HEAD)
        chain, error = [], caught.value
        while error is not None:
            chain.append(error)
            error = error.__cause__ or error.__context__
        assert any(isinstance(e, psycopg.errors.LockNotAvailable) for e in chain)
    finally:
        holder.rollback()
        holder.close()
    assert versions(fresh_db) == [BASELINE]
    assert classify(fresh_db, expected_baseline, expected_head).state == si.ALEMBIC_BASELINE_STATE


def test_a_failing_head_migration_rolls_everything_back(
    fresh_db, expected_baseline, expected_head, monkeypatch
):
    upgrade(fresh_db, BASELINE)

    def failing(*args, **kwargs):
        raise RuntimeError("controlled failure after the column was added")

    monkeypatch.setattr(alembic.op, "create_check_constraint", failing)
    with pytest.raises(Exception, match="controlled failure"):
        upgrade(fresh_db, HEAD)

    assert versions(fresh_db) == [BASELINE]
    assert classify(fresh_db, expected_baseline, expected_head).state == si.ALEMBIC_BASELINE_STATE


def test_the_head_cannot_be_downgraded_by_this_codebase(fresh_db):
    upgrade(fresh_db)
    config = Config(str(ROOT / "alembic.ini"))
    with verified_engine(fresh_db, DB_NAME=fresh_db.name) as engine:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            config.attributes["database_name"] = fresh_db.name
            with pytest.raises(NotImplementedError, match="not supported"):
                command.downgrade(config, BASELINE)
