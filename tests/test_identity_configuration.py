"""The operator tool that declares namespaces and interfaces. Synthetic data only."""

import os

import pytest

import hl7_sources
from identity_service import ConfigurationRefused, add_interface, add_namespace
from tests.identity_helpers import NORTH, account, rows
from tests.pg_helpers import verified_connection


def run(*arguments):
    return hl7_sources.main(["--database", os.environ["DB_NAME"], *arguments])


def test_the_tool_configures_lists_and_toggles(disposable_database, capsys):
    account("north.feed")
    sender = ["--application", "APP", "--facility", "NORTH"]

    assert run("add-namespace", "--code", "north", "--system", NORTH) == 0
    assert (
        run(
            "add-interface",
            *sender,
            "--username",
            "north.feed",
            "--namespace",
            "north",
            "--assigning-authority",
            "NORTH",
        )
        == 0
    )
    assert run("deactivate-interface", *sender) == 0
    capsys.readouterr()
    assert run("list") == 0
    output = capsys.readouterr().out
    assert "namespace 'north'" in output
    assert "is_active=False" in output
    assert run("activate-interface", *sender) == 0
    assert [
        row[0] for row in rows(disposable_database, "SELECT action FROM audit_logs ORDER BY id")
    ] == [
        "identity.namespace_create",
        "identity.interface_create",
        "identity.interface_deactivate",
        "identity.interface_activate",
    ]


def test_the_tool_refuses_another_database(disposable_database):
    assert hl7_sources.main(["--database", "somewhere_else", "list"]) == 3


def test_the_tool_reports_a_refusal(disposable_database, capsys):
    assert run("deactivate-interface", "--application", "A", "--facility", "B") == 2
    assert "No such interface" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("code", "system"),
    [
        ("North", NORTH),
        ("north", "not a uri"),
        ("north", "https://medibridge.example.org/mrn"),
        ("north", "https://MediBridge.example.org/mrn/"),
    ],
)
def test_invalid_namespaces_are_refused(disposable_database, code, system):
    with pytest.raises(ConfigurationRefused):
        add_namespace(code, system)


def test_a_namespace_is_declared_once(disposable_database):
    add_namespace("north", NORTH)

    with pytest.raises(ConfigurationRefused, match="already declared"):
        add_namespace("north", NORTH + "/2")


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"facility": " NORTH"}, "227"),
        ({"assigning_authority": None}, "authority"),
        ({"username": "nobody"}, "No active account"),
        ({"username": "read.only"}, "role"),
        ({"namespace": "nowhere"}, "Unknown namespace"),
        ({}, "exist already"),
    ],
)
def test_invalid_interfaces_are_refused(disposable_database, changes, reason):
    account("north.feed")
    account("read.only", "viewer")
    add_namespace("north", NORTH)
    valid = {
        "application": "APP",
        "facility": "NORTH",
        "username": "north.feed",
        "namespace": "north",
        "assigning_authority": "NORTH",
    }
    add_interface(**valid)

    with pytest.raises(ConfigurationRefused, match=reason):
        add_interface(**(valid | changes))


def test_a_namespace_cannot_take_over_identifiers_already_stored(disposable_database):
    with verified_connection(disposable_database) as conn:
        conn.execute(
            "WITH p AS (INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
            "VALUES ('Syn', 'Fixture', '1980-01-01', 'female') RETURNING id) "
            "INSERT INTO patient_identifiers (patient_id, system, value) "
            "SELECT id, %s, '1' FROM p",
            (NORTH,),
        )

    with pytest.raises(ConfigurationRefused, match="already use"):
        add_namespace("north", NORTH)
