"""
Revision 0003: appointments.version (Phase 6.5).

Every upgrade runs in a new disposable database created and dropped through the harness.
The session database is only read (its expected schemas are built in rolled-back scratch
schemas, as in test_credentials_version_migration.py). Lock-holding sessions have a
server-side bound (idle_in_transaction_session_timeout) and are always released.
"""

from contextlib import contextmanager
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
PREVIOUS = db_schema.CREDENTIALS_REVISION
BASELINE = db_schema.BASELINE_REVISION

INSERT_APPOINTMENT = (
    "INSERT INTO appointments (patient_id, provider_id, starts_at, ends_at, status, reason) "
    "SELECT p.id, r.id, %s, %s, %s, %s FROM patients p, providers r"
)


@pytest.fixture
def fresh_db(test_database_config):
    database = DisposableDatabase(test_database_config, db_safety.new_database_name())
    try:
        database.create()
        yield database
    finally:
        database.drop()
        assert database.dropped


@contextmanager
def _scratch(database, metadata, schema):
    with verified_connection(database) as conn:
        conn.autocommit = False
        try:
            conn.execute("SET LOCAL lock_timeout = '5s'")
            si.materialize_expected(conn, metadata, schema)
            yield si.snapshot(conn, schema)
        finally:
            conn.rollback()


@pytest.fixture(scope="session")
def expected_head(disposable_database):
    with _scratch(disposable_database, db_schema.head_metadata, "schema_expected_head_0003") as s:
        return s


@pytest.fixture(scope="session")
def expected_previous(disposable_database):
    with _scratch(
        disposable_database, db_schema.credentials_metadata, "schema_expected_previous_0003"
    ) as s:
        return s


@pytest.fixture(scope="session")
def expected_baseline(disposable_database):
    with _scratch(disposable_database, db_schema.metadata, "schema_expected_baseline_0003") as s:
        return s


def upgrade(database, revision=HEAD):
    config = Config(str(ROOT / "alembic.ini"))
    with verified_engine(database, DB_NAME=database.name) as engine:
        with engine.connect() as connection:
            connection.commit()
            config.attributes["connection"] = connection
            config.attributes["database_name"] = database.name
            command.upgrade(config, revision)
            connection.commit()


def run(database, statement, params=None):
    with verified_connection(database) as conn:
        conn.execute(statement, params)


def query(database, statement, params=None):
    with verified_connection(database) as conn:
        return conn.execute(statement, params).fetchall()


def classify(database, expected_baseline, expected_head, expected_previous=None):
    with verified_connection(database) as conn:
        conn.autocommit = False
        try:
            conn.execute("SET TRANSACTION READ ONLY")
            return si.inspect_migration_state(
                conn,
                database_name=database.name,
                expected=expected_baseline,
                expected_head=expected_head,
                expected_credentials=expected_previous,
            )
        finally:
            conn.rollback()


def versions(database):
    return [row[0] for row in query(database, "SELECT version_num FROM alembic_version")]


def seed_people_and_appointments(database):
    run(
        database,
        "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
        "VALUES ('Ada', 'Synthetic', '1990-01-01', 'unknown')",
    )
    run(
        database,
        "INSERT INTO providers (first_name, last_name, specialty) "
        "VALUES ('Cy', 'Synthetic', 'Testing')",
    )
    for hour, status in ((9, "scheduled"), (11, "completed"), (13, "cancelled")):
        run(
            database,
            INSERT_APPOINTMENT,
            (f"2031-06-02T{hour:02d}:00:00+00", f"2031-06-02T{hour:02d}:30:00+00", status, "Kept"),
        )


# --- upgrade paths ---------------------------------------------------------------------


def test_revision_0003_follows_0002_and_precedes_the_head():
    assert PREVIOUS == "0002_credentials_version"
    assert db_schema.REVISIONS[:3] == (BASELINE, PREVIOUS, "0003_appointment_version")
    assert db_schema.REVISIONS[-1] == HEAD


def test_a_fresh_database_reaches_head_with_the_version_column(fresh_db, expected_head):
    upgrade(fresh_db)

    assert versions(fresh_db) == [HEAD]
    with verified_connection(fresh_db) as conn:
        conn.autocommit = False
        try:
            conn.execute("SET TRANSACTION READ ONLY")
            found = si.differences(expected_head, si.snapshot(conn, "public", (si.ALEMBIC_TABLE,)))
        finally:
            conn.rollback()
    assert found == []
    columns = query(
        fresh_db,
        "SELECT is_nullable, column_default FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = 'appointments' AND column_name = 'version'",
    )
    assert columns == [("NO", "1")]


def test_a_0002_database_is_classified_and_upgrades_keeping_every_row(
    fresh_db, expected_baseline, expected_previous, expected_head
):
    upgrade(fresh_db, PREVIOUS)
    seed_people_and_appointments(fresh_db)
    before = query(
        fresh_db,
        "SELECT id, patient_id, provider_id, starts_at, ends_at, status, reason, created_at "
        "FROM appointments ORDER BY id",
    )
    assert classify(fresh_db, expected_baseline, expected_head, expected_previous) == (
        si.MigrationState(si.ALEMBIC_CREDENTIALS_STATE, ())
    )

    upgrade(fresh_db)

    assert versions(fresh_db) == [HEAD]
    after = query(
        fresh_db,
        "SELECT id, patient_id, provider_id, starts_at, ends_at, status, reason, created_at, "
        "version FROM appointments ORDER BY id",
    )
    assert [row[:-1] for row in after] == before
    assert [row[-1] for row in after] == [1, 1, 1]  # existing rows start at version 1
    assert classify(fresh_db, expected_baseline, expected_head, expected_previous) == (
        si.MigrationState(si.ALEMBIC_HEAD_STATE, ())
    )


def test_a_baseline_database_upgrades_through_0002_to_head(fresh_db):
    upgrade(fresh_db, BASELINE)

    upgrade(fresh_db)

    assert versions(fresh_db) == [HEAD]
    assert query(fresh_db, "SELECT count(*) FROM appointments") == [(0,)]


def test_a_0002_database_is_unsupported_for_a_caller_without_its_reference(
    fresh_db, expected_baseline, expected_head
):
    upgrade(fresh_db, PREVIOUS)

    assert classify(fresh_db, expected_baseline, expected_head).state == si.UNSUPPORTED


def test_repeated_head_upgrade_changes_nothing(fresh_db):
    upgrade(fresh_db)
    seed_people_and_appointments(fresh_db)
    run(fresh_db, "UPDATE appointments SET version = 5")

    upgrade(fresh_db)

    assert versions(fresh_db) == [HEAD]
    assert query(fresh_db, "SELECT DISTINCT version FROM appointments") == [(5,)]


def test_new_appointments_receive_version_one_by_default(fresh_db):
    upgrade(fresh_db)
    seed_people_and_appointments(fresh_db)

    assert query(fresh_db, "SELECT DISTINCT version FROM appointments") == [(1,)]


# --- constraints -----------------------------------------------------------------------


@pytest.fixture
def head_db(fresh_db):
    upgrade(fresh_db)
    seed_people_and_appointments(fresh_db)
    return fresh_db


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE appointments SET version = NULL",
        "UPDATE appointments SET version = 0",
        "UPDATE appointments SET version = -1",
    ],
)
def test_null_zero_and_negative_versions_are_rejected(head_db, statement):
    with pytest.raises(psycopg.Error) as caught:
        run(head_db, statement)

    assert caught.value.sqlstate in ("23502", "23514")


def test_an_increment_past_the_integer_maximum_fails_and_never_wraps(head_db):
    run(head_db, "UPDATE appointments SET version = 2147483647")

    with pytest.raises(psycopg.errors.NumericValueOutOfRange):
        run(head_db, "UPDATE appointments SET version = version + 1")
    assert query(head_db, "SELECT DISTINCT version FROM appointments") == [(2147483647,)]


# --- refusals and failure --------------------------------------------------------------


def test_a_head_database_missing_the_column_or_constraint_is_drift(
    fresh_db, expected_baseline, expected_head, expected_previous
):
    upgrade(fresh_db)
    run(fresh_db, "ALTER TABLE appointments DROP CONSTRAINT appointments_version_positive")
    assert (
        classify(fresh_db, expected_baseline, expected_head, expected_previous).state
        == si.SCHEMA_DRIFT
    )

    run(fresh_db, "ALTER TABLE appointments DROP COLUMN version")
    assert (
        classify(fresh_db, expected_baseline, expected_head, expected_previous).state
        == si.SCHEMA_DRIFT
    )


def test_a_lock_held_on_appointments_fails_the_upgrade_within_the_timeout(
    fresh_db, expected_baseline, expected_head, expected_previous
):
    upgrade(fresh_db, PREVIOUS)
    holder = psycopg.connect(**fresh_db.config.connect_kwargs(fresh_db.name))
    try:
        holder.execute("SET idle_in_transaction_session_timeout = '60s'")
        holder.execute("BEGIN")
        holder.execute("LOCK TABLE appointments IN ACCESS SHARE MODE")
        with pytest.raises(Exception, match="lock timeout") as caught:
            upgrade(fresh_db)
        chain, error = [], caught.value
        while error is not None:
            chain.append(error)
            error = error.__cause__ or error.__context__
        assert any(isinstance(e, psycopg.errors.LockNotAvailable) for e in chain)
    finally:
        holder.rollback()
        holder.close()
    assert versions(fresh_db) == [PREVIOUS]
    assert (
        classify(fresh_db, expected_baseline, expected_head, expected_previous).state
        == si.ALEMBIC_CREDENTIALS_STATE
    )


def test_a_failing_0003_migration_rolls_everything_back(
    fresh_db, expected_baseline, expected_head, expected_previous, monkeypatch
):
    upgrade(fresh_db, PREVIOUS)

    def failing(*args, **kwargs):
        raise RuntimeError("controlled failure after the column was added")

    monkeypatch.setattr(alembic.op, "create_check_constraint", failing)
    with pytest.raises(Exception, match="controlled failure"):
        upgrade(fresh_db)

    assert versions(fresh_db) == [PREVIOUS]
    assert (
        classify(fresh_db, expected_baseline, expected_head, expected_previous).state
        == si.ALEMBIC_CREDENTIALS_STATE
    )


def test_0003_cannot_be_downgraded_by_this_codebase(fresh_db):
    upgrade(fresh_db, db_schema.APPOINTMENT_REVISION)
    config = Config(str(ROOT / "alembic.ini"))
    with verified_engine(fresh_db, DB_NAME=fresh_db.name) as engine:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            config.attributes["database_name"] = fresh_db.name
            with pytest.raises(NotImplementedError, match="not supported"):
                command.downgrade(config, PREVIOUS)
