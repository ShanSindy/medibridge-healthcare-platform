"""Upgrades across the identity and interface credential revisions keep every existing row."""

import db_schema
import schema_inspection as si
from tests.pg_helpers import verified_connection
from tests.test_hl7_control_id_conflict import (  # noqa: F401 - fresh_db is a fixture
    classify,
    fresh_db,
    query,
    snapshot_of,
    upgrade,
)

ROWS = (
    "SELECT p.first_name, i.system, i.value FROM patients p "
    "JOIN patient_identifiers i ON i.patient_id = p.id"
)


def test_a_0004_database_upgrades_keeping_identifiers_unscoped(
    fresh_db,  # noqa: F811
    disposable_database,
):
    upgrade(fresh_db, db_schema.DIGEST_REVISION)
    with verified_connection(fresh_db) as conn:
        conn.execute(
            "WITH p AS (INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
            "VALUES ('Legacy', 'Fixture', '1980-01-01', 'female') RETURNING id) "
            "INSERT INTO patient_identifiers (patient_id, system, value) "
            "SELECT id, %s, '1001' FROM p",
            (db_schema.UNSCOPED_MRN_SYSTEM,),
        )
    before = query(fresh_db, ROWS)

    upgrade(fresh_db, "head")
    upgrade(fresh_db, "head")  # a second run is a no-op, not a refusal

    assert query(fresh_db, ROWS) == before
    assert query(fresh_db, "SELECT count(*) FROM identifier_namespaces") == [(0,)]
    assert classify(fresh_db, disposable_database) == si.MigrationState(si.ALEMBIC_HEAD_STATE, ())


def test_a_0004_database_is_classified_as_upgradable(fresh_db, disposable_database):  # noqa: F811
    upgrade(fresh_db, db_schema.DIGEST_REVISION)

    with verified_connection(fresh_db) as conn:
        state = si.inspect_migration_state(
            conn,
            database_name=fresh_db.name,
            expected=snapshot_of(disposable_database, db_schema.metadata),
            expected_head=snapshot_of(disposable_database, db_schema.head_metadata),
            expected_digest=snapshot_of(disposable_database, db_schema.digest_metadata),
        )

    assert state == si.MigrationState(si.ALEMBIC_DIGEST_STATE, ())


def test_a_0006_database_upgrades_leaving_interfaces_open_to_account_tokens(
    fresh_db,  # noqa: F811
    disposable_database,
):
    upgrade(fresh_db, db_schema.STORE_REVISION)
    with verified_connection(fresh_db) as conn:
        conn.execute(
            "WITH u AS (INSERT INTO users (username, email, password_hash, role) "
            "VALUES ('feed', 'feed@example.org', 'x', 'clinician') RETURNING id), "
            "n AS (INSERT INTO identifier_namespaces (code, system) "
            "VALUES ('north', 'urn:synthetic:north') RETURNING id) "
            "INSERT INTO hl7_interfaces (sending_application, sending_facility, user_id, "
            "namespace_id, allow_missing_authority) SELECT 'APP', 'NORTH', u.id, n.id, TRUE "
            "FROM u, n"
        )

    with verified_connection(fresh_db) as conn:
        state = si.inspect_migration_state(
            conn,
            database_name=fresh_db.name,
            expected=snapshot_of(disposable_database, db_schema.metadata),
            expected_head=snapshot_of(disposable_database, db_schema.head_metadata),
            expected_store=snapshot_of(disposable_database, db_schema.store_metadata),
        )
    assert state == si.MigrationState(si.ALEMBIC_STORE_STATE, ())

    upgrade(fresh_db, "head")

    assert query(fresh_db, "SELECT requires_credential FROM hl7_interfaces") == [(False,)]
    assert classify(fresh_db, disposable_database) == si.MigrationState(si.ALEMBIC_HEAD_STATE, ())


def test_a_0007_database_upgrades_to_an_empty_payload_store(
    fresh_db,  # noqa: F811
    disposable_database,
):
    upgrade(fresh_db, db_schema.CREDENTIAL_REVISION)
    with verified_connection(fresh_db) as conn:
        state = si.inspect_migration_state(
            conn,
            database_name=fresh_db.name,
            expected=snapshot_of(disposable_database, db_schema.metadata),
            expected_head=snapshot_of(disposable_database, db_schema.head_metadata),
            expected_credential=snapshot_of(disposable_database, db_schema.credential_metadata),
        )
    assert state == si.MigrationState(si.ALEMBIC_CREDENTIAL_STATE, ())

    upgrade(fresh_db, "head")

    assert query(fresh_db, "SELECT count(*) FROM hl7_inbound_payloads") == [(0,)]
    assert classify(fresh_db, disposable_database) == si.MigrationState(si.ALEMBIC_HEAD_STATE, ())


def test_a_0008_database_upgrades_with_ordering_off(
    fresh_db,  # noqa: F811
    disposable_database,
):
    upgrade(fresh_db, db_schema.PAYLOAD_REVISION)
    with verified_connection(fresh_db) as conn:
        state = si.inspect_migration_state(
            conn,
            database_name=fresh_db.name,
            expected=snapshot_of(disposable_database, db_schema.metadata),
            expected_head=snapshot_of(disposable_database, db_schema.head_metadata),
            expected_payload=snapshot_of(disposable_database, db_schema.payload_metadata),
        )
    assert state == si.MigrationState(si.ALEMBIC_PAYLOAD_STATE, ())

    upgrade(fresh_db, "head")

    assert query(fresh_db, "SELECT count(*) FROM hl7_event_watermarks") == [(0,)]
    assert classify(fresh_db, disposable_database) == si.MigrationState(si.ALEMBIC_HEAD_STATE, ())
