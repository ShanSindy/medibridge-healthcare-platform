"""Synthetic accounts, namespaces, interfaces and messages for the identity tests."""

import identity_service
import user_service
from db_schema import UNSCOPED_MRN_SYSTEM
from tests.pg_helpers import verified_connection

NORTH = "https://medibridge.example.org/mrn/north"
SOUTH = "https://medibridge.example.org/mrn/south"


def account(username: str, role: str = "clinician") -> dict:
    return user_service.create_user(
        username, f"{username}@example.org", "synthetic-password-123", role
    )


def two_sources() -> tuple[dict, dict]:
    """The north and south feeds: separate accounts, facilities and namespaces."""
    north, south = account("north.feed"), account("south.feed")
    identity_service.add_namespace("north", NORTH)
    identity_service.add_namespace("south", SOUTH)
    for user, facility, namespace in ((north, "NORTH", "north"), (south, "SOUTH", "south")):
        identity_service.add_interface(
            application="APP",
            facility=facility,
            username=user["username"],
            namespace=namespace,
            assigning_authority=facility,
        )
    return north, south


def message(
    facility="NORTH",
    control_id="C1",
    kind="ADT^A04",
    mrn="1001",
    authority="NORTH",
    given="Avery",
    application="APP",
):
    return (
        f"MSH|^~\\&|{application}|{facility}|MB|MB|20261227||{kind}|{control_id}|P|2.5\r"
        f"PID|1||{mrn}^^^{authority}^MR||Fixture^{given}||19800101|F"
    )


def rows(disposable_database, query, *params):
    with verified_connection(disposable_database) as conn:
        return conn.execute(query, params or None).fetchall()


def legacy_patient(disposable_database, value="1001", given="Legacy") -> tuple[int, int]:
    """A patient whose identifier predates namespaces: (patient id, identifier id)."""
    with verified_connection(disposable_database) as conn:
        patient_id = conn.execute(
            "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
            "VALUES (%s, 'Fixture', '1980-01-01', 'female') RETURNING id",
            (given,),
        ).fetchone()[0]
        identifier_id = conn.execute(
            "INSERT INTO patient_identifiers (patient_id, system, value) "
            "VALUES (%s, %s, %s) RETURNING id",
            (patient_id, UNSCOPED_MRN_SYSTEM, value),
        ).fetchone()[0]
    return patient_id, identifier_id
