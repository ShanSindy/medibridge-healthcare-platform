"""Restricted retention of HL7 payloads: what is kept, for how long, and who can read it."""

import pytest

import hl7_payloads
import hl7_sources
import identity_service
import message_store
from db_engine import write_transaction
from http_policy import ConfigurationError
from tests.pg_helpers import verified_connection
from tests.test_interface_credentials import (  # noqa: F401
    PATIENTS,
    client,
    message,
    rows,
    user_header,
    users,
)

PAYLOADS = "SELECT message_id, body FROM hl7_inbound_payloads ORDER BY message_id"
AUDITS = "SELECT action, outcome FROM audit_logs WHERE action LIKE 'hl7.payload%' ORDER BY id"


@pytest.fixture
def send(users, client):  # noqa: F811
    """Sends one message as the account the NORTH interface belongs to."""

    def post(body: str):
        return client.post("/hl7/adt", content=body, headers=user_header(users[0]))

    return post


def _age(database, days: int) -> None:
    with verified_connection(database) as conn:
        conn.execute(
            "UPDATE hl7_inbound_payloads SET "
            "stored_at = stored_at - make_interval(days => %(days)s), "
            "accepted_until = accepted_until - make_interval(days => %(days)s), "
            "rejected_until = rejected_until - make_interval(days => %(days)s), "
            "expires_at = expires_at - make_interval(days => %(days)s)",
            {"days": days},
        )


def test_an_accepted_message_keeps_its_payload_as_received(send, disposable_database):
    body = message()

    assert send(body).status_code == 200

    [(message_id, stored)] = rows(disposable_database, PAYLOADS)
    assert bytes(stored) == body.encode()
    assert message_store.get_message(message_id)["status"] == "processed"
    assert "body" not in message_store.get_message(message_id)


def test_a_redelivery_keeps_the_first_copy(send, disposable_database):
    send(message())
    _age(disposable_database, 10)
    first = rows(disposable_database, "SELECT stored_at FROM hl7_inbound_payloads")

    send(message())

    assert rows(disposable_database, "SELECT stored_at FROM hl7_inbound_payloads") == first


def test_nothing_is_kept_without_authentication(users, client, disposable_database):  # noqa: F811
    assert client.post("/hl7/adt", content=message()).status_code == 401
    assert rows(disposable_database, PAYLOADS) == []


def test_nothing_is_kept_for_an_account_that_may_not_speak_for_the_sender(
    send, disposable_database
):
    assert send(message(facility="SOUTH", authority="SOUTH")).status_code == 403
    assert rows(disposable_database, PAYLOADS) == []


@pytest.mark.parametrize(
    ("name", "value", "kept"),
    [
        ("HL7_PAYLOAD_DAYS", "0", 0),
        ("MEDIBRIDGE_ENV", "production", 0),
        ("HL7_PAYLOAD_ACCOUNT_MB", "1", 1),
    ],
)
def test_retention_settings(send, disposable_database, monkeypatch, name, value, kept):
    monkeypatch.setenv(name, value)

    assert send(message()).status_code == 200
    assert len(rows(disposable_database, PAYLOADS)) == kept
    assert rows(disposable_database, PATIENTS) == [(1,)]


@pytest.mark.parametrize("name", ["HL7_PAYLOAD_ACCOUNT_MB", "HL7_PAYLOAD_STORAGE_MB"])
def test_a_storage_limit_drops_the_payload_and_not_the_message(
    send, disposable_database, monkeypatch, name
):
    send(message())
    # The first payload is counted as filling the limit.
    with verified_connection(disposable_database) as conn:
        conn.execute("UPDATE hl7_inbound_payloads SET size_bytes = 1048576")
    monkeypatch.setenv(name, "1")

    assert send(message(mrn="MRN-2", control_id="C2")).status_code == 200

    assert len(rows(disposable_database, PAYLOADS)) == 1
    assert rows(disposable_database, PATIENTS) == [(2,)]


@pytest.mark.parametrize("value", ["-1", "91", "1.5", "thirty", "³"])
def test_settings_outside_their_bounds_are_refused(value):
    with pytest.raises(ConfigurationError, match="HL7_PAYLOAD_DAYS"):
        hl7_payloads.validate_settings({"HL7_PAYLOAD_DAYS": value})


def test_rejected_payloads_expire_sooner(send, disposable_database):
    send(message())
    assert send(message(mrn="MRN-9", control_id="C9", kind="ADT^A08")).status_code >= 400
    assert len(rows(disposable_database, PAYLOADS)) == 2

    _age(disposable_database, 8)
    assert hl7_payloads.purge("synthetic test") == 1
    _age(disposable_database, 31)
    assert hl7_payloads.purge("synthetic test") == 1

    assert rows(disposable_database, PAYLOADS) == []
    assert ("hl7.payload_expire", "success") in rows(disposable_database, AUDITS)


def test_an_arriving_message_removes_expired_payloads(send, disposable_database):
    send(message())
    _age(disposable_database, 31)

    send(message(mrn="MRN-2", control_id="C2"))

    assert len(rows(disposable_database, PAYLOADS)) == 1


def test_a_failed_cleanup_does_not_refuse_a_message(send, disposable_database, monkeypatch):
    def fail(*args):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(hl7_payloads, "_delete", fail)

    assert send(message()).status_code == 200


def test_deleting_a_payload_keeps_duplicate_prevention(send, disposable_database):
    send(message())
    [(message_id, _)] = rows(disposable_database, PAYLOADS)

    assert hl7_payloads.delete_payload(message_id, "synthetic test")
    again = send(message())

    assert again.status_code == 200
    assert rows(disposable_database, PATIENTS) == [(1,)]


def test_reading_is_audited_and_an_expired_payload_is_not_returned(send, disposable_database):
    body = message()
    send(body)
    [(message_id, _)] = rows(disposable_database, PAYLOADS)

    assert hl7_payloads.read_payload(message_id, "synthetic test") == body.encode()
    _age(disposable_database, 31)
    assert hl7_payloads.read_payload(message_id, "synthetic test") is None

    assert rows(disposable_database, AUDITS) == [
        ("hl7.payload_read", "success"),
        ("hl7.payload_read", "failure"),
    ]


def test_an_unaudited_read_returns_nothing(send, disposable_database, monkeypatch):
    send(message())
    [(message_id, _)] = rows(disposable_database, PAYLOADS)

    def fail(**kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(hl7_payloads, "log_audit_event", fail)

    with pytest.raises(RuntimeError):
        hl7_payloads.read_payload(message_id, "synthetic test")


def test_deleting_a_record_deletes_its_payload(send, disposable_database):
    send(message())

    with write_transaction() as conn:
        conn.execute(message_store.delete(message_store.MESSAGES))

    assert rows(disposable_database, PAYLOADS) == []


def test_the_command_line(send, disposable_database, monkeypatch, capfdbinary):
    send(message())
    [(message_id, _)] = rows(disposable_database, PAYLOADS)
    monkeypatch.setenv("DB_NAME", disposable_database.name)

    def run(*args):
        return hl7_sources.main(["--database", disposable_database.name, *args])

    target = ["--message-id", str(message_id), "--reason"]
    capfdbinary.readouterr()
    assert run("show-payload", *target, "synthetic test") == 0
    assert capfdbinary.readouterr().out.startswith(b"MSH|")
    assert run("show-payload", *target, "  ") == 2
    assert run("show-payload", "--raw", *target, "synthetic test") == 0
    assert b"\r" in capfdbinary.readouterr().out
    assert run("purge-payloads", "--reason", "synthetic test") == 0
    assert run("delete-payload", *target, "synthetic test") == 0
    assert run("delete-payload", *target, "synthetic test") == 2
    assert run("show-payload", *target, "synthetic test") == 2


@pytest.mark.parametrize(
    "body",
    [
        message(facility="SOUTH", authority="SOUTH", kind="ADT^A01"),
        message(facility="SOUTH", authority="SOUTH", mrn=""),
        "not HL7",
    ],
    ids=["unsupported-type", "no-mrn", "unreadable"],
)
def test_an_invalid_message_naming_no_sender_of_the_account_is_not_kept(
    send, disposable_database, body
):
    assert send(body).status_code == 400
    assert rows(disposable_database, PAYLOADS) == []


def test_a_deactivated_sender_is_not_kept_and_an_accepted_payload_survives(
    send, disposable_database
):
    send(message())
    identity_service.set_interface_active("APP", "NORTH", False)

    assert send(message()).status_code == 403
    assert send(message(mrn="2", control_id="C2")).status_code == 403

    assert len(rows(disposable_database, PAYLOADS)) == 1


@pytest.mark.parametrize("gone", ["deleted", "expired"])
def test_a_redelivery_does_not_bring_a_payload_back(send, disposable_database, gone):
    send(message())
    [(message_id, _)] = rows(disposable_database, PAYLOADS)
    if gone == "deleted":
        hl7_payloads.delete_payload(message_id, "synthetic test")
    else:
        _age(disposable_database, 31)

    send(message())

    assert rows(disposable_database, PAYLOADS) == []


def test_no_rejected_period_keeps_no_rejected_payload(send, disposable_database, monkeypatch):
    monkeypatch.setenv("HL7_REJECTED_PAYLOAD_DAYS", "0")

    send(message(kind="ADT^A08"))

    assert rows(disposable_database, PAYLOADS) == []


def test_another_processs_settings_change_nothing_stored(send, disposable_database, monkeypatch):
    send(message())
    monkeypatch.setenv("HL7_PAYLOAD_DAYS", "0")

    assert hl7_payloads.purge("synthetic test") == 0
    assert len(rows(disposable_database, PAYLOADS)) == 1
    assert hl7_payloads.purge("synthetic test", everything=True) == 1


def test_a_payload_that_cannot_be_stored_does_not_refuse_the_message(
    send, disposable_database, monkeypatch
):
    def fail(*args):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(hl7_payloads, "_store", fail)

    assert send(message()).status_code == 200
    assert rows(disposable_database, PAYLOADS) == []
    assert rows(disposable_database, PATIENTS) == [(1,)]


def test_cleanup_does_not_wait_for_a_row_being_removed(send, disposable_database):
    send(message())
    _age(disposable_database, 31)

    with verified_connection(disposable_database) as holder, holder.transaction():
        holder.execute("SELECT 1 FROM hl7_inbound_payloads FOR UPDATE")

        assert hl7_payloads.purge("synthetic test") == 0


def test_the_printed_payload_cannot_drive_a_terminal():
    printed = hl7_sources._printable(b"MSH|\x1b[2J\rPID|\xff\r\n")

    assert printed == b"MSH|\\x1b[2J\nPID|\\xff\n\n"


def test_a_locked_payload_row_does_not_refuse_its_message(send, disposable_database):
    send(message(kind="ADT^A08"))

    with verified_connection(disposable_database) as holder, holder.transaction():
        holder.execute("SELECT 1 FROM hl7_inbound_payloads FOR UPDATE")
        response = send(message(kind="ADT^A08"))

    assert response.status_code == 400
