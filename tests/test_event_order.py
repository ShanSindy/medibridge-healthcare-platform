"""An update that cannot be shown to be newer is held, for interfaces that declare a usable time."""

from datetime import UTC, datetime, timedelta

import pytest

import event_order
import hl7_sources
from identity_service import ConfigurationRefused
from tests.pg_helpers import verified_connection
from tests.test_interface_credentials import (  # noqa: F401
    client,
    rows,
    user_header,
    users,
)

NAMES = "SELECT first_name FROM patients ORDER BY id"
HELD = "SELECT count(*) FROM audit_logs WHERE action = 'hl7.update_held'"
STATUS = "SELECT status, error_code FROM hl7_inbound_messages ORDER BY id DESC LIMIT 1"
NOON = "20260301120000+0000"


def adt(control_id: str, given: str, sent: str = NOON, kind: str = "ADT^A08") -> str:
    return (
        f"MSH|^~\\&|APP|NORTH|MB|MB|{sent}||{kind}|{control_id}|P|2.5\r"
        f"PID|1||1001^^^NORTH^MR||Fixture^{given}||19800101|F"
    )


@pytest.fixture
def send(users, client):  # noqa: F811
    def post(body: str, **headers):
        return client.post("/hl7/adt", content=body, headers=user_header(users[0]) | headers)

    return post


@pytest.fixture
def ordered(send):
    event_order.require_order("APP", "NORTH", True)
    assert send(adt("C1", "Avery", kind="ADT^A04")).status_code == 200
    return send


def test_without_the_declaration_the_last_to_arrive_wins(send, disposable_database):
    send(adt("C1", "Avery", kind="ADT^A04"))

    assert send(adt("C2", "Old", "20200101000000+0000")).status_code == 200
    assert rows(disposable_database, NAMES) == [("Old",)]


def test_an_older_update_is_held(ordered, disposable_database):
    response = ordered(adt("C2", "Old", "20260301115959+0000"))

    assert response.status_code == 409
    assert rows(disposable_database, NAMES) == [("Avery",)]
    assert rows(disposable_database, STATUS) == [("quarantined", "stale_update")]
    assert rows(disposable_database, HELD) == [(1,)]
    # Held, not consumed: the same message is held again rather than answered as a duplicate.
    assert ordered(adt("C2", "Old", "20260301115959+0000")).status_code == 409


def test_offsets_are_compared_as_instants(ordered, disposable_database):
    # 13:00+0200 is 11:00 UTC, before the registration at noon UTC.
    assert ordered(adt("C2", "Old", "20260301130000+0200")).status_code == 409
    assert ordered(adt("C3", "Bea", "20260301080000-0500")).status_code == 200
    assert rows(disposable_database, NAMES) == [("Bea",)]


@pytest.mark.parametrize(
    "sent",
    [
        NOON,
        "",
        "202603011201+0000",
        "20260301120100",
        "20261341000000+0000",
        "99991231235959-1400",
        (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y%m%d%H%M%S+0000"),
    ],
    ids=["same-time", "empty", "no-seconds", "no-offset", "impossible", "overflow", "future"],
)
def test_a_time_that_does_not_show_it_is_newer_holds_a_change(ordered, disposable_database, sent):
    assert ordered(adt("C2", "Old", sent)).status_code == 409
    assert rows(disposable_database, NAMES) == [("Avery",)]


def test_a_newer_update_applies_and_an_unchanged_old_one_is_accepted(ordered, disposable_database):
    assert ordered(adt("C2", "Bea", "20260301120000.5+0000")).status_code == 200
    assert ordered(adt("C3", "Bea", "20200101000000+0000")).status_code == 200
    # Accepting it did not move the time back.
    assert ordered(adt("C4", "Avery", "20260301120000+0000")).status_code == 409
    assert rows(disposable_database, NAMES) == [("Bea",)]


def test_a_retransmission_is_a_duplicate_whatever_its_time(ordered):
    body = adt("C2", "Bea", "20260301120100+0000")
    ordered(body)
    ordered(adt("C3", "Cleo", "20260301120200+0000"))

    assert ordered(body).json()["status"] == "duplicate"


def test_a_held_update_is_acknowledged_as_an_application_error(ordered):
    response = ordered(adt("C2", "Old", ""), Accept="application/hl7-v2")

    assert response.status_code == 409
    assert "MSA|AE|C2" in response.text


def test_the_command_line(ordered, disposable_database, monkeypatch):
    monkeypatch.setenv("DB_NAME", disposable_database.name)

    def run(command, facility="NORTH"):
        target = ["--application", "APP", "--facility", facility]
        return hl7_sources.main(["--database", disposable_database.name, command, *target])

    assert run("reset-event-order") == 0
    assert ordered(adt("C2", "Old", "20200101000000+0000")).status_code == 200
    assert run("ignore-event-order") == 0
    assert ordered(adt("C3", "Older", "20100101000000+0000")).status_code == 200
    assert run("require-event-order") == 0
    assert run("require-event-order", "NOWHERE") == 2
    assert rows(disposable_database, NAMES) == [("Older",)]


def test_an_unknown_interface_is_refused(users):  # noqa: F811
    with pytest.raises(ConfigurationRefused):
        event_order.reset("APP", "NOWHERE")


def test_a_held_message_rebuilt_with_a_new_time_stays_held(ordered, disposable_database):
    assert ordered(adt("C2", "New", "20260301120500+0000")).status_code == 200
    assert ordered(adt("C3", "Stale", "20260301120100+0000")).status_code == 409

    assert ordered(adt("C3", "Stale", "20260301120600+0000")).status_code == 409
    assert rows(disposable_database, NAMES) == [("New",)]


def test_an_unusable_first_time_cannot_be_replaced(ordered, disposable_database):
    assert ordered(adt("C2", "Old", "")).status_code == 409
    assert ordered(adt("C2", "Old", "20260301130000+0000")).status_code == 409
    assert rows(disposable_database, NAMES) == [("Avery",)]


def test_a_repeated_registration_moves_the_time_forward(ordered, disposable_database):
    again = adt("C2", "Avery", "20260301130000+0000", kind="ADT^A04")
    assert ordered(again).json()["status"] == "already_exists"

    assert ordered(adt("C3", "Stale", "20260301123000+0000")).status_code == 409


def test_times_applied_while_ordering_is_off_are_remembered(ordered, disposable_database):
    event_order.require_order("APP", "NORTH", False)
    assert ordered(adt("C2", "Late", "20260301170000+0000")).status_code == 200
    event_order.require_order("APP", "NORTH", True)

    assert ordered(adt("C3", "Stale", "20260301150000+0000")).status_code == 409
    assert rows(disposable_database, NAMES) == [("Late",)]


def test_a_registration_without_a_usable_time_is_held(send, disposable_database):
    event_order.require_order("APP", "NORTH", True)

    assert send(adt("C1", "Avery", "20260301120000", kind="ADT^A04")).status_code == 409
    assert rows(disposable_database, NAMES) == []


def test_a_repeated_registration_counts_while_ordering_is_off(ordered, disposable_database):
    event_order.require_order("APP", "NORTH", False)
    ordered(adt("C2", "Avery", "20260301130000+0000", kind="ADT^A04"))
    event_order.require_order("APP", "NORTH", True)

    assert ordered(adt("C3", "Stale", "20260301123000+0000")).status_code == 409


def test_a_record_without_a_first_time_takes_the_next_one(ordered, disposable_database):
    stale = "20260301110000+0000"
    assert ordered(adt("C2", "Old", stale)).status_code == 409
    with verified_connection(disposable_database) as conn:
        conn.execute("UPDATE hl7_inbound_messages SET first_message_time = NULL")

    assert ordered(adt("C2", "Old", stale)).status_code == 409
    assert ordered(adt("C2", "Old", "20260301130000+0000")).status_code == 409
    assert rows(disposable_database, NAMES) == [("Avery",)]
