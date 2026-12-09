"""
Audit accountability for successful provider, appointment and HL7 writes, against real PostgreSQL.

The REST handlers and HL7 service run against the disposable database; committed state and audit
rows are read through a separate, identity-checked connection. The acting user is a real users row
(audit events reference users.id), and the current-user dependency is overridden to it because
authentication itself is not under test here.

Fault injection (rollback tests only): the module's `log_audit_event` is wrapped so that it calls
the real function on the write's own connection, confirms the audit row is visible inside that
transaction, and then raises SyntheticAuditFailure before the transaction can commit. Connections,
SQL, commits and rollbacks are not mocked.
"""

import secrets
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import appointment_service
import hl7_service
import main
import provider_service
from appointment_service import update_appointment
from auth_dependencies import get_current_user
from hl7_service import register_patient_from_hl7, update_patient_from_hl7
from models import AppointmentUpdate, ProviderCreate
from provider_service import create_provider
from tests import db_safety
from user_service import create_user


class SyntheticAuditFailure(Exception):
    """Raised after the audit row is written; the write must then roll back with it."""


@pytest.fixture
def db(disposable_database):
    opened = []

    def connect():
        conn = psycopg.connect(
            **disposable_database.config.connect_kwargs(disposable_database.name),
            autocommit=True,
        )
        opened.append(conn)
        found, role_oid = db_safety.fetch_identity(conn, disposable_database.name)
        db_safety.check_identity(
            session_name=disposable_database.name,
            created=disposable_database.created,
            found=found,
            current_role_oid=role_oid,
            require_marker=True,
        )
        return conn

    yield connect
    for conn in opened:
        conn.close()


@pytest.fixture
def actor(db):
    db()  # proves the session database before any write
    user = create_user(
        username=f"audit.actor.{uuid4().hex[:12]}",
        email=f"audit.actor.{uuid4().hex[:12]}@example.org",
        password=secrets.token_urlsafe(24),
        role="admin",
    )
    previous = dict(main.app.dependency_overrides)
    main.app.dependency_overrides[get_current_user] = lambda: {
        key: user[key] for key in ("id", "username", "email", "role", "is_active")
    }
    try:
        yield user
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(previous)


@pytest.fixture
def client(actor):
    return TestClient(main.app)


@pytest.fixture
def conn(db):
    return db()


def audit_rows(conn, resource_type, resource_id):
    return conn.execute(
        "SELECT user_id, action, outcome, details FROM audit_logs"
        " WHERE resource_type = %s AND resource_id = %s ORDER BY id",
        (resource_type, resource_id),
    ).fetchall()


def scalar(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()[0]


def provider_body(suffix=None):
    suffix = suffix or uuid4().hex[:10]
    return {
        "first_name": "Ada",
        "last_name": "Auditrail",
        "specialty": "Synthetic Medicine",
        "email": f"provider.{suffix}@example.org",
        "phone": None,
    }


def make_patient(client):
    response = client.post(
        "/patients",
        json={
            "first_name": "Morgan",
            "last_name": "Auditrail",
            "date_of_birth": "1972-07-09",
            "gender": "male",
        },
    )
    assert response.status_code == 201
    return response.json()["id"]


def make_provider(client):
    response = client.post("/providers", json=provider_body())
    assert response.status_code == 201
    return response.json()["id"]


def appointment_body(patient_id, provider_id, hour=9):
    return {
        "patient_id": patient_id,
        "provider_id": provider_id,
        "starts_at": f"2026-12-10T{hour:02d}:00:00+00:00",
        "ends_at": f"2026-12-10T{hour:02d}:30:00+00:00",
        "reason": "Synthetic review",
    }


def hl7(message_type, control_id, mrn, first_name):
    return (
        "MSH|^~\\&|HOSPITAL_APP|GENERAL_HOSPITAL|"
        f"MediBridge|Integration|20261209110000||{message_type}|{control_id}|P|2.5\r"
        f"PID|1||{mrn}||{first_name}^Jane||19900101|F\r"
    )


# --- provider, appointment and HL7 writes: one attributed event per successful change ------------


def test_provider_writes_record_one_attributed_event_each(client, actor, conn):
    provider_id = make_provider(client)
    rows = audit_rows(conn, "provider", str(provider_id))
    assert [(r[0], r[1], r[2]) for r in rows] == [(actor["id"], "provider.create", "success")]

    body = provider_body()
    body["specialty"] = "Changed Medicine"
    assert client.put(f"/providers/{provider_id}", json=body).status_code == 200
    assert client.delete(f"/providers/{provider_id}").status_code == 204

    rows = audit_rows(conn, "provider", str(provider_id))
    assert [(r[0], r[1]) for r in rows] == [
        (actor["id"], "provider.create"),
        (actor["id"], "provider.update"),
        (actor["id"], "provider.delete"),
    ]


def test_provider_noop_and_failed_writes_record_no_event(client, actor, conn):
    provider_id = make_provider(client)
    same = provider_body()
    same["email"] = client.get(f"/providers/{provider_id}").json()["email"]
    same["specialty"] = "Synthetic Medicine"

    assert client.put(f"/providers/{provider_id}", json=same).status_code == 200
    assert client.delete(f"/providers/{provider_id}").status_code == 204
    assert client.put(f"/providers/{provider_id}", json=same).status_code == 404
    assert client.delete(f"/providers/{provider_id}").status_code == 404

    rows = audit_rows(conn, "provider", str(provider_id))
    assert [r[1] for r in rows] == ["provider.create", "provider.delete"]


def test_appointment_writes_record_one_attributed_event_each(client, actor, conn):
    patient_id = make_patient(client)
    provider_id = make_provider(client)
    appointment_id = client.post(
        "/appointments", json=appointment_body(patient_id, provider_id)
    ).json()["id"]

    changed = {
        **appointment_body(patient_id, provider_id, hour=11),
        "status": "scheduled",
        "version": 1,
    }
    assert client.put(f"/appointments/{appointment_id}", json=changed).status_code == 200
    cancel = {"version": 2}  # the PUT above made version 2
    assert client.patch(f"/appointments/{appointment_id}/cancel", json=cancel).status_code == 200
    assert client.patch(f"/appointments/{appointment_id}/cancel", json=cancel).status_code == 200

    rows = audit_rows(conn, "appointment", str(appointment_id))
    assert [(r[0], r[1]) for r in rows] == [
        (actor["id"], "appointment.create"),
        (actor["id"], "appointment.update"),
        (actor["id"], "appointment.cancel"),
    ]


def test_identical_appointment_update_records_no_event(client, actor, conn):
    patient_id = make_patient(client)
    provider_id = make_provider(client)
    appointment_id = client.post(
        "/appointments", json=appointment_body(patient_id, provider_id)
    ).json()["id"]

    same = {**appointment_body(patient_id, provider_id), "status": "scheduled", "version": 1}
    assert client.put(f"/appointments/{appointment_id}", json=same).status_code == 200

    rows = audit_rows(conn, "appointment", str(appointment_id))
    assert [r[1] for r in rows] == ["appointment.create"]


def test_hl7_register_update_and_no_op_record_attributed_events(client, actor, conn):
    suffix = uuid4().hex[:10]
    mrn = f"MRN-AUD-{suffix}"
    created = client.post(
        "/hl7/adt",
        content=hl7("ADT^A04", f"AUD-A04-{suffix}", mrn, "Jane"),
        headers={"Content-Type": "text/plain"},
    )
    assert created.json()["status"] == "created"
    patient_id = str(created.json()["patient_id"])

    rows = audit_rows(conn, "patient", patient_id)
    assert [(r[0], r[1], r[2], r[3]) for r in rows] == [
        (actor["id"], "patient.create", "success", {"source": "hl7", "message_type": "ADT^A04"}),
    ]

    duplicate = client.post(
        "/hl7/adt",
        content=hl7("ADT^A04", f"AUD-A04-{suffix}", mrn, "Jane"),
        headers={"Content-Type": "text/plain"},
    )
    assert duplicate.json()["status"] == "duplicate"

    changed = client.post(
        "/hl7/adt",
        content=hl7("ADT^A08", f"AUD-A08-{suffix}", mrn, "Janet"),
        headers={"Content-Type": "text/plain"},
    )
    assert changed.json()["status"] == "updated"

    unchanged = client.post(
        "/hl7/adt",
        content=hl7("ADT^A08", f"AUD-A08B-{suffix}", mrn, "Janet"),
        headers={"Content-Type": "text/plain"},
    )
    assert unchanged.json()["status"] == "updated"

    rows = audit_rows(conn, "patient", patient_id)
    assert [(r[0], r[1], r[3]) for r in rows] == [
        (actor["id"], "patient.create", {"source": "hl7", "message_type": "ADT^A04"}),
        (actor["id"], "patient.update", {"source": "hl7", "message_type": "ADT^A08"}),
    ]


# --- forced failure after the audit row is written: nothing commits -------------------------------


@pytest.fixture
def fail_after_audit(monkeypatch):
    """Patch a service's log_audit_event: write the real row, prove it is visible, then fail."""
    seen = []

    def patch_module(module):
        real = module.log_audit_event

        def write_then_fail(*args, **kwargs):
            real(*args, **kwargs)
            seen.append(
                kwargs["connection"].execute(text("SELECT count(*) FROM audit_logs")).scalar_one()
            )
            raise SyntheticAuditFailure("synthetic failure after the audit row was written")

        monkeypatch.setattr(module, "log_audit_event", write_then_fail)

    return patch_module, seen


def test_failed_provider_create_leaves_no_change_and_no_audit_row(actor, conn, fail_after_audit):
    patch_module, seen = fail_after_audit
    patch_module(provider_service)
    providers_before = scalar(conn, "SELECT count(*) FROM providers")
    audit_before = scalar(conn, "SELECT count(*) FROM audit_logs")

    with pytest.raises(SyntheticAuditFailure):
        create_provider(ProviderCreate(**provider_body()), actor_id=actor["id"])

    assert seen == [audit_before + 1]  # the audit row existed inside the transaction
    assert scalar(conn, "SELECT count(*) FROM providers") == providers_before
    assert scalar(conn, "SELECT count(*) FROM audit_logs") == audit_before


def test_failed_appointment_update_leaves_row_and_audit_unchanged(
    client, actor, conn, fail_after_audit
):
    patient_id = make_patient(client)
    provider_id = make_provider(client)
    appointment_id = client.post(
        "/appointments", json=appointment_body(patient_id, provider_id)
    ).json()["id"]
    before = conn.execute(
        "SELECT starts_at, ends_at, status, reason FROM appointments WHERE id = %s",
        (appointment_id,),
    ).fetchone()
    audit_before = scalar(conn, "SELECT count(*) FROM audit_logs")

    patch_module, _ = fail_after_audit
    patch_module(appointment_service)
    changed = AppointmentUpdate(
        version=1,
        starts_at="2026-12-10T12:00:00+00:00",
        ends_at="2026-12-10T12:30:00+00:00",
        status="scheduled",
        reason="Changed",
    )

    with pytest.raises(SyntheticAuditFailure):
        update_appointment(appointment_id, changed, actor_id=actor["id"])

    after = conn.execute(
        "SELECT starts_at, ends_at, status, reason FROM appointments WHERE id = %s",
        (appointment_id,),
    ).fetchone()
    assert after == before
    assert scalar(conn, "SELECT count(*) FROM audit_logs") == audit_before


def test_failed_hl7_register_leaves_no_patient_identifier_or_audit_row(
    actor, conn, fail_after_audit
):
    patch_module, _ = fail_after_audit
    patch_module(hl7_service)
    suffix = uuid4().hex[:10]
    mrn = f"MRN-RB-{suffix}"
    patients_before = scalar(conn, "SELECT count(*) FROM patients")
    audit_before = scalar(conn, "SELECT count(*) FROM audit_logs")

    with pytest.raises(SyntheticAuditFailure):
        register_patient_from_hl7(hl7("ADT^A04", f"RB-{suffix}", mrn, "Jane"), actor_id=actor["id"])

    assert scalar(conn, "SELECT count(*) FROM patients") == patients_before
    assert scalar(conn, "SELECT count(*) FROM patient_identifiers WHERE value = %s", (mrn,)) == 0
    assert scalar(conn, "SELECT count(*) FROM audit_logs") == audit_before


def test_failed_hl7_update_leaves_demographics_and_audit_unchanged(
    client, actor, conn, fail_after_audit
):
    suffix = uuid4().hex[:10]
    mrn = f"MRN-RU-{suffix}"
    register = client.post(
        "/hl7/adt",
        content=hl7("ADT^A04", f"RU-A04-{suffix}", mrn, "Jane"),
        headers={"Content-Type": "text/plain"},
    )
    patient_id = register.json()["patient_id"]
    before = conn.execute("SELECT first_name FROM patients WHERE id = %s", (patient_id,)).fetchone()
    audit_before = scalar(conn, "SELECT count(*) FROM audit_logs")

    patch_module, _ = fail_after_audit
    patch_module(hl7_service)

    with pytest.raises(SyntheticAuditFailure):
        update_patient_from_hl7(
            hl7("ADT^A08", f"RU-A08-{suffix}", mrn, "Janet"), actor_id=actor["id"]
        )

    assert (
        conn.execute("SELECT first_name FROM patients WHERE id = %s", (patient_id,)).fetchone()
        == before
    )
    assert scalar(conn, "SELECT count(*) FROM audit_logs") == audit_before
