"""One sender cannot make MediBridge process or store without bound, and is told to retry."""

import pytest

import hl7_sources
import intake_limits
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

RECORDS = "SELECT count(*) FROM hl7_inbound_messages"


@pytest.fixture
def send(users, client):  # noqa: F811
    def post(body: str, account: int = 0, **headers):
        return client.post("/hl7/adt", content=body, headers=user_header(users[account]) | headers)

    return post


def held(control_id: str) -> str:
    """An update for nobody: with no record to change it stays unresolved only if it fails."""
    return message(control_id=control_id, mrn=control_id)


def test_the_rate_is_per_account_and_stores_nothing(send, disposable_database, monkeypatch):
    monkeypatch.setenv("HL7_MESSAGES_PER_MINUTE", "1")
    assert send(message()).status_code == 200

    refused = send(message(mrn="2", control_id="C2"))

    assert refused.status_code == 429
    assert int(refused.headers["Retry-After"]) >= 1
    assert rows(disposable_database, RECORDS) == [(1,)]
    assert rows(disposable_database, PATIENTS) == [(1,)]
    other = send(message(facility="SOUTH", authority="SOUTH", control_id="S1"), account=1)
    assert other.status_code == 200


@pytest.mark.parametrize(
    ("variable", "status"), [("HL7_MESSAGES_PER_MINUTE", 429), ("HL7_UNRESOLVED_LIMIT", 503)]
)
def test_a_refusal_is_acknowledged_as_an_application_error(
    send, disposable_database, monkeypatch, variable, status
):
    monkeypatch.setenv("HL7_MESSAGES_PER_MINUTE", "1000")
    monkeypatch.setenv(variable, "1")
    _leave_one_unresolved(send, disposable_database)

    refused = send(held("C9"), Accept="application/hl7-v2")

    assert refused.status_code == status
    assert "MSA|AE|C9" in refused.text
    assert "Retry-After" in refused.headers


def _leave_one_unresolved(send, database):
    send(message(control_id="C0"))
    with verified_connection(database) as conn:
        conn.execute("UPDATE hl7_inbound_messages SET status = 'failed', error_code = 'x'")


def test_at_the_backlog_limit_only_a_recorded_message_is_taken(
    send, disposable_database, monkeypatch
):
    monkeypatch.setenv("HL7_UNRESOLVED_LIMIT", "1")
    _leave_one_unresolved(send, disposable_database)

    refused = send(held("C9"))

    assert refused.status_code == 503
    assert rows(disposable_database, RECORDS) == [(1,)]
    assert rows(disposable_database, PATIENTS) == [(1,)]
    # The recorded one can be resent, which resolves it and makes room.
    assert send(message(control_id="C0")).status_code == 200
    assert send(held("C9")).status_code == 200


@pytest.mark.parametrize("name", list(intake_limits.SETTINGS))
@pytest.mark.parametrize("value", ["0", "-1", "many", "10000000"])
def test_settings_outside_their_bounds_are_refused(name, value):
    with pytest.raises(ConfigurationError, match=name):
        intake_limits.validate_settings({name: value})


def test_an_undecodable_body_counts_toward_the_rate(send, disposable_database, monkeypatch):
    monkeypatch.setenv("HL7_MESSAGES_PER_MINUTE", "1")
    assert send(b"\xff").status_code == 400

    refused = send(b"\xff1", Accept="application/hl7-v2")

    assert refused.status_code == 429
    assert rows(disposable_database, RECORDS) == [(1,)]


def test_one_senders_backlog_can_be_cleared_at_once(send, disposable_database, monkeypatch):
    monkeypatch.setenv("HL7_UNRESOLVED_LIMIT", "1")
    monkeypatch.setenv("DB_NAME", disposable_database.name)
    _leave_one_unresolved(send, disposable_database)

    def purge(*extra):
        target = ["--database", disposable_database.name, "purge-messages"]
        days = ["--older-than-days", "0", "--include-unresolved"]
        return hl7_sources.main([*target, *days, *extra])

    assert purge() == 2
    assert purge("--application", "APP") == 2
    assert purge("--application", "APP", "--facility", "SOUTH") == 0
    assert send(held("C9")).status_code == 503
    assert purge("--application", "APP", "--facility", "NORTH") == 0
    assert send(held("C9")).status_code == 200
