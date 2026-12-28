"""Intake metrics: fixed labels, no identifiers, and nothing served unless switched on."""

import re

import pytest

import metrics
from tests.test_interface_credentials import (  # noqa: F401
    client,
    message,
    user_header,
    users,
)


@pytest.fixture
def send(users, client):  # noqa: F811
    def post(body: str):
        return client.post("/hl7/adt", content=body, headers=user_header(users[0]))

    return post


@pytest.fixture
def scrape(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("METRICS_ENABLED", "1")

    def values() -> dict:
        response = client.get("/metrics")
        assert response.status_code == 200
        lines = [line for line in response.text.splitlines() if not line.startswith("#")]
        return {name: float(value) for name, value in (line.rsplit(" ", 1) for line in lines)}

    return values


def outcomes(values: dict, name: str) -> float:
    return values[f'medibridge_hl7_outcomes_total{{outcome="{name}"}}']


def test_it_is_not_served_unless_switched_on(client):  # noqa: F811
    assert client.get("/metrics").status_code == 404


def test_receipt_and_outcome_are_counted_apart(send, scrape):
    send(message())
    send(message())
    send(message(control_id="C2", kind="ADT^A08", mrn="nobody"))
    send("not HL7")

    values = scrape()

    assert values["medibridge_hl7_received_total"] >= 3
    assert outcomes(values, "created") == 1
    assert outcomes(values, "duplicate") == 1
    assert outcomes(values, "unknown_patient") == 1
    assert outcomes(values, "invalid_message") == 1
    assert values["medibridge_hl7_intake_seconds_count"] == 4
    assert values['medibridge_hl7_unresolved_records{status="failed"}'] == 0


def test_a_refused_credential_and_a_rate_limit_are_counted(
    send,
    scrape,
    client,  # noqa: F811
    monkeypatch,
):
    client.post("/hl7/interface/adt", content=message())
    monkeypatch.setenv("HL7_MESSAGES_PER_MINUTE", "1")
    send(message())
    send(message(control_id="C2"))

    values = scrape()

    assert values["medibridge_hl7_credential_refused_total"] == 1
    assert outcomes(values, "rate_limited") == 1


def test_no_label_comes_from_a_message(send, client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("METRICS_ENABLED", "true")
    send(message(mrn="SECRET-MRN", given="Secretname"))

    text = client.get("/metrics").text

    assert "SECRET" not in text.upper()
    assert set(re.findall(r'(\w+)="', text)) == {"outcome", "le", "status"}
    metrics.outcome("anything-else", 0.0)
    assert "anything-else" not in metrics.render()


def test_an_unavailable_database_leaves_out_only_the_gauge(monkeypatch):
    def fail():
        raise RuntimeError("synthetic")

    monkeypatch.setattr(metrics, "read_only_connection", fail)

    text = metrics.render()

    assert "medibridge_hl7_received_total" in text
    assert "unresolved_records" not in text
