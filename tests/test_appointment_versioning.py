"""
Appointment versions and server-enforced status transitions (Phase 6.5).

Every appointment row carries an integer `version` that starts at 1 and grows by one with
each write that changes the row. PUT requires the version the client last saw and the
write is compared and applied under the row lock in one transaction, so a stale update
can never overwrite newer state. The supported transitions are enforced by the service:

    scheduled -> scheduled (edit times or reason), completed, cancelled
    completed, cancelled -> terminal (only an identical, no-op repeat is accepted)

Rejected writes leave the row, its version and the audit log untouched. The overlap rule
and foreign keys keep their own errors; they are checked by PostgreSQL, after the state
and version checks.
"""

import threading
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import exc as sa_exc

import appointment_service
import db_engine
import main
from appointment_service import (
    AppointmentConflict,
    cancel_appointment,
    create_appointment,
    update_appointment,
)
from auth_dependencies import get_current_user
from models import AppointmentCreate, AppointmentUpdate
from tests.pg_helpers import verified_connection, verified_engine

NINE = datetime(2031, 6, 2, 9, 0, tzinfo=UTC)
VERSION_CONFLICT = "appointment_version_conflict"
STATE_CONFLICT = "appointment_state_conflict"
DATABASE_ERRORS = (psycopg.Error, sa_exc.DBAPIError)
OVERLAP = "This provider already has a scheduled appointment during the requested time."


@pytest.fixture
def direct(disposable_database):
    with verified_connection(disposable_database) as conn:
        yield conn


@pytest.fixture
def client():
    previous = dict(main.app.dependency_overrides)
    main.app.dependency_overrides[get_current_user] = lambda: {
        "id": None,
        "username": "synthetic.scheduler.admin",
        "email": "scheduler.admin@example.org",
        "role": "admin",
        "is_active": True,
    }
    try:
        yield TestClient(main.app, raise_server_exceptions=False)
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(previous)


@pytest.fixture
def parallel_engine(disposable_database, monkeypatch):
    """The process engine, replaced by one that lets four writers run at the same time."""
    with verified_engine(
        disposable_database,
        DB_POOL_SIZE="4",
        DB_POOL_MAX_OVERFLOW="0",
        DB_POOL_TIMEOUT_SECONDS="10",
        DB_STATEMENT_TIMEOUT_SECONDS="30",
        DB_LOCK_TIMEOUT_SECONDS="20",
    ) as engine:
        monkeypatch.setattr(db_engine, "_engine", engine)
        yield engine


@pytest.fixture
def people(direct):
    def patient(name):
        return direct.execute(
            "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
            "VALUES (%s, 'Synthetic', '1990-01-01', 'unknown') RETURNING id",
            (name,),
        ).fetchone()[0]

    def provider(name):
        return direct.execute(
            "INSERT INTO providers (first_name, last_name, specialty) "
            "VALUES (%s, 'Synthetic', 'Testing') RETURNING id",
            (name,),
        ).fetchone()[0]

    return {"p1": patient("Ada"), "p2": patient("Bo"), "r1": provider("Cy")}


def book(people, starts=NINE, minutes=30, patient="p1", **fields):
    return create_appointment(
        AppointmentCreate(
            patient_id=people[patient],
            provider_id=people["r1"],
            starts_at=starts,
            ends_at=starts + timedelta(minutes=minutes),
            **fields,
        )
    )


def change(version, starts=NINE, minutes=30, status="scheduled", **fields):
    return AppointmentUpdate(
        version=version,
        starts_at=starts,
        ends_at=starts + timedelta(minutes=minutes),
        status=status,
        **fields,
    )


def stored(direct, appointment_id):
    row = direct.execute(
        "SELECT status, version, starts_at, reason FROM appointments WHERE id = %s",
        (appointment_id,),
    ).fetchone()
    return (
        None
        if row is None
        else {"status": row[0], "version": row[1], "starts_at": row[2], "reason": row[3]}
    )


def audit_actions(direct, appointment_id):
    """The appointment's audit actions after its creation."""
    return [
        r[0]
        for r in direct.execute(
            "SELECT action FROM audit_logs WHERE resource_type = 'appointment' "
            "AND resource_id = %s AND action <> 'appointment.create' ORDER BY id",
            (str(appointment_id),),
        ).fetchall()
    ]


def rest_body(version, starts=NINE, minutes=30, status="scheduled", **fields):
    body = {
        "starts_at": starts.isoformat(),
        "ends_at": (starts + timedelta(minutes=minutes)).isoformat(),
        "status": status,
        **fields,
    }
    if version is not None:
        body["version"] = version
    return body


# --- version column ------------------------------------------------------------------------


def test_a_new_appointment_starts_at_version_one(people, direct):
    created = book(people)

    assert created["version"] == 1
    assert list(created)[-1] == "version"
    assert stored(direct, created["id"])["version"] == 1


def test_a_changing_update_with_the_current_version_bumps_it_and_audits_once(people, direct):
    created = book(people, reason="Before")

    updated = update_appointment(
        created["id"], change(1, NINE + timedelta(hours=1), reason="After")
    )

    assert updated["version"] == 2
    assert updated["reason"] == "After"
    assert stored(direct, created["id"])["version"] == 2
    assert audit_actions(direct, created["id"]) == ["appointment.update"]


def test_an_identical_update_is_a_no_op_without_a_bump_or_audit_event(people, direct):
    created = book(people, reason="Same")

    again = update_appointment(created["id"], change(1, reason="Same"))

    assert again == created
    assert stored(direct, created["id"])["version"] == 1
    assert audit_actions(direct, created["id"]) == []


def test_a_stale_update_is_refused_and_changes_nothing(people, direct):
    created = book(people, reason="Original")
    update_appointment(created["id"], change(1, NINE + timedelta(hours=1), reason="Newer"))

    with pytest.raises(AppointmentConflict) as caught:
        update_appointment(created["id"], change(1, NINE + timedelta(hours=2), reason="Stale"))

    assert caught.value.code == VERSION_CONFLICT
    row = stored(direct, created["id"])
    assert (row["version"], row["reason"]) == (2, "Newer")
    assert audit_actions(direct, created["id"]) == ["appointment.update"]


def test_a_version_from_the_future_is_refused_too(people, direct):
    created = book(people)

    with pytest.raises(AppointmentConflict) as caught:
        update_appointment(created["id"], change(7, NINE + timedelta(hours=1)))

    assert caught.value.code == VERSION_CONFLICT
    assert stored(direct, created["id"])["version"] == 1


def test_updating_a_missing_appointment_is_still_none(people):
    assert update_appointment(999_999, change(1)) is None


# --- status transitions --------------------------------------------------------------------


def test_scheduled_can_be_completed(people, direct):
    created = book(people)

    done = update_appointment(created["id"], change(1, status="completed"))

    assert (done["status"], done["version"]) == ("completed", 2)


@pytest.mark.parametrize("terminal", ["cancelled", "completed"])
def test_a_terminal_appointment_cannot_be_changed_even_with_the_current_version(
    people, direct, terminal
):
    created = book(people, reason="Kept")
    if terminal == "cancelled":
        cancel_appointment(created["id"], expected_version=created["version"])
    else:
        update_appointment(created["id"], change(1, status="completed"))
    before = stored(direct, created["id"])
    audit_before = audit_actions(direct, created["id"])

    for attempt in (
        change(2, NINE + timedelta(hours=1)),  # an ordinary reschedule
        change(2, status="scheduled", reason="Revived"),  # reviving it
        change(2, status="completed" if terminal == "cancelled" else "cancelled"),
    ):
        with pytest.raises(AppointmentConflict) as caught:
            update_appointment(created["id"], attempt)
        assert caught.value.code == STATE_CONFLICT

    assert stored(direct, created["id"]) == before
    assert audit_actions(direct, created["id"]) == audit_before


def test_a_cancelled_appointment_is_not_revived_by_a_stale_update_either(people, direct):
    created = book(people)
    cancel_appointment(created["id"], expected_version=created["version"])

    with pytest.raises(AppointmentConflict) as caught:
        update_appointment(created["id"], change(1))  # a form loaded before the cancellation

    assert caught.value.code in (STATE_CONFLICT, VERSION_CONFLICT)
    assert stored(direct, created["id"])["status"] == "cancelled"


def test_repeating_the_identical_terminal_state_is_accepted_as_a_no_op(people, direct):
    created = book(people, reason="Kept")
    done = update_appointment(created["id"], change(1, status="completed", reason="Kept"))

    again = update_appointment(created["id"], change(2, status="completed", reason="Kept"))

    assert again == done
    assert stored(direct, created["id"])["version"] == 2


# --- cancel --------------------------------------------------------------------------------


def test_cancel_bumps_the_version_and_audits(people, direct):
    created = book(people)

    cancelled = cancel_appointment(created["id"], expected_version=created["version"])

    assert (cancelled["status"], cancelled["version"]) == ("cancelled", 2)
    assert audit_actions(direct, created["id"]) == ["appointment.cancel"]


def test_repeated_cancellation_is_idempotent(people, direct):
    created = book(people)
    first = cancel_appointment(created["id"], expected_version=created["version"])

    second = cancel_appointment(created["id"], expected_version=created["version"])
    third = cancel_appointment(created["id"], expected_version=1)  # even with an old version

    assert second == first == third
    assert stored(direct, created["id"])["version"] == 2
    assert audit_actions(direct, created["id"]) == ["appointment.cancel"]


def test_cancelling_with_a_stale_version_is_refused(people, direct):
    created = book(people)
    update_appointment(created["id"], change(1, NINE + timedelta(hours=1)))

    with pytest.raises(AppointmentConflict) as caught:
        cancel_appointment(created["id"], expected_version=1)

    assert caught.value.code == VERSION_CONFLICT
    assert stored(direct, created["id"])["status"] == "scheduled"
    assert cancel_appointment(created["id"], expected_version=2)["status"] == "cancelled"


def test_a_completed_appointment_cannot_be_cancelled(people, direct):
    created = book(people)
    update_appointment(created["id"], change(1, status="completed"))

    with pytest.raises(AppointmentConflict) as caught:
        cancel_appointment(created["id"], expected_version=created["version"])

    assert caught.value.code == STATE_CONFLICT
    assert stored(direct, created["id"])["status"] == "completed"


def test_cancel_of_a_missing_appointment_is_none(people):
    assert cancel_appointment(999_999, expected_version=1) is None


# --- overlap and rollback ------------------------------------------------------------------


def test_an_overlap_refusal_leaves_version_row_and_audit_untouched(people, direct):
    book(people)
    later = book(people, NINE + timedelta(hours=1), patient="p2")
    before = stored(direct, later["id"])

    with pytest.raises(DATABASE_ERRORS):  # the overlap rule, named by the router
        update_appointment(later["id"], change(1, NINE + timedelta(minutes=10)))

    assert stored(direct, later["id"]) == before
    assert audit_actions(direct, later["id"]) == []


def test_a_failure_after_the_audit_event_rolls_back_the_version_bump(people, direct, monkeypatch):
    created = book(people, reason="Before")

    def broken(*_args, **_kwargs):
        raise RuntimeError("synthetic audit failure")

    monkeypatch.setattr(appointment_service, "log_audit_event", broken)

    with pytest.raises(RuntimeError):
        update_appointment(created["id"], change(1, NINE + timedelta(hours=1), reason="After"))

    row = stored(direct, created["id"])
    assert (row["version"], row["reason"]) == (1, "Before")


# --- concurrency ---------------------------------------------------------------------------


def _race(calls):
    """Runs each call in its own thread, released together; returns each result or error."""
    barrier = threading.Barrier(len(calls))
    results = [None] * len(calls)

    def run(index, call):
        barrier.wait(timeout=10)
        try:
            results[index] = ("ok", call())
        except BaseException as exc:
            results[index] = ("error", exc)

    threads = [threading.Thread(target=run, args=(i, c), daemon=True) for i, c in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
        assert not thread.is_alive()
    return results


def test_two_concurrent_updates_from_one_version_have_exactly_one_winner(
    parallel_engine, people, direct
):
    created = book(people)

    results = _race(
        [
            lambda: update_appointment(
                created["id"], change(1, NINE + timedelta(hours=1), reason="First")
            ),
            lambda: update_appointment(
                created["id"], change(1, NINE + timedelta(hours=2), reason="Second")
            ),
        ]
    )

    winners = [r for r in results if r[0] == "ok"]
    losers = [r for r in results if r[0] == "error"]
    assert len(winners) == 1
    assert len(losers) == 1
    assert isinstance(losers[0][1], AppointmentConflict)
    assert losers[0][1].code == VERSION_CONFLICT
    row = stored(direct, created["id"])
    assert row["version"] == 2
    assert row["reason"] == winners[0][1]["reason"]
    assert audit_actions(direct, created["id"]) == ["appointment.update"]


def test_a_reschedule_racing_a_cancellation_never_revives_the_appointment(
    parallel_engine, people, direct
):
    for day in range(1, 6):
        created = book(people, NINE + timedelta(days=day), patient="p2")
        results = _race(
            [
                lambda c=created: cancel_appointment(c["id"], expected_version=c["version"]),
                lambda c=created, d=day: update_appointment(
                    c["id"], change(1, NINE + timedelta(days=d, hours=3), reason="Moved")
                ),
            ]
        )
        # Both sent version 1, so exactly one can win; whichever ran second sees the new state
        # and is refused with a conflict. A cancelled appointment is never revived or edited.
        outcomes = [kind for kind, _ in results]
        assert sorted(outcomes) == ["error", "ok"], results
        for kind, value in results:
            if kind == "error":
                assert isinstance(value, AppointmentConflict)
        row = stored(direct, created["id"])
        assert row["version"] == 2
        assert row["status"] in ("cancelled", "scheduled")
        if row["status"] == "scheduled":
            assert row["reason"] == "Moved"  # the reschedule won, so the cancellation was refused


# --- REST ----------------------------------------------------------------------------------


def test_put_requires_a_version(client, people, direct):
    created = book(people)

    response = client.put(f"/appointments/{created['id']}", json=rest_body(None))

    assert response.status_code == 422
    assert stored(direct, created["id"])["version"] == 1


@pytest.mark.parametrize("version", [0, -1, "x"])
def test_put_rejects_an_invalid_version(client, people, version):
    created = book(people)

    response = client.put(f"/appointments/{created['id']}", json=rest_body(version))

    assert response.status_code == 422


def test_rest_responses_carry_the_version(client, people):
    created = client.post(
        "/appointments",
        json={
            "patient_id": people["p1"],
            "provider_id": people["r1"],
            "starts_at": NINE.isoformat(),
            "ends_at": (NINE + timedelta(minutes=30)).isoformat(),
        },
    )
    assert created.status_code == 201
    assert created.json()["version"] == 1
    assert client.get(f"/appointments/{created.json()['id']}").json()["version"] == 1
    listed = client.get("/appointments").json()
    assert listed
    assert all("version" in item for item in listed)
    scheduled = client.get("/appointments?limit=5").json()
    assert all(item["version"] >= 1 for item in scheduled)


def test_rest_stale_put_is_a_409_with_a_machine_readable_code(client, people, direct):
    created = book(people)
    ok = client.put(f"/appointments/{created['id']}", json=rest_body(1, reason="One"))
    assert (ok.status_code, ok.json()["version"]) == (200, 2)

    stale = client.put(f"/appointments/{created['id']}", json=rest_body(1, reason="Two"))

    assert stale.status_code == 409
    assert stale.json()["code"] == VERSION_CONFLICT
    assert isinstance(stale.json()["detail"], str)
    assert stale.json()["detail"]
    assert stored(direct, created["id"])["reason"] == "One"


def test_rest_revival_of_a_cancelled_appointment_is_a_409_state_conflict(client, people, direct):
    created = book(people)
    assert (
        client.patch(
            f"/appointments/{created['id']}/cancel", json={"version": created["version"]}
        ).status_code
        == 200
    )

    response = client.put(f"/appointments/{created['id']}", json=rest_body(2, reason="Revived"))

    assert response.status_code == 409
    assert response.json()["code"] == STATE_CONFLICT
    assert stored(direct, created["id"])["status"] == "cancelled"


def test_rest_overlap_keeps_its_existing_409_body(client, people):
    book(people)
    later = book(people, NINE + timedelta(hours=1), patient="p2")

    response = client.put(
        f"/appointments/{later['id']}", json=rest_body(1, NINE + timedelta(minutes=10))
    )

    assert (response.status_code, response.json()) == (409, {"detail": OVERLAP})


def test_rest_cancel_requires_the_version_and_a_refused_request_changes_nothing(
    client, people, direct
):
    created = book(people)
    path = f"/appointments/{created['id']}/cancel"

    for refused in (
        client.patch(path),
        client.patch(path, json={}),
        client.patch(path, json={"version": "1"}),
        client.patch(path, json={"version": 0}),
    ):
        assert refused.status_code == 422

    assert stored(direct, created["id"])["status"] == "scheduled"
    assert stored(direct, created["id"])["version"] == 1


def test_rest_cancel_with_the_current_version_is_repeatable(client, people):
    created = book(people)
    path = f"/appointments/{created['id']}/cancel"

    first = client.patch(path, json={"version": 1})
    second = client.patch(path, json={"version": 1})  # now stale, but already cancelled

    assert (first.status_code, second.status_code) == (200, 200)
    assert first.json() == second.json()
    assert first.json()["version"] == 2


def test_the_cancel_service_has_no_unconditional_form():
    with pytest.raises(TypeError):
        cancel_appointment(1)  # no expected_version: refused before any database access


def test_rest_cancel_with_a_stale_version_is_a_409(client, people, direct):
    created = book(people)
    client.put(f"/appointments/{created['id']}", json=rest_body(1, reason="Edited"))

    stale = client.patch(f"/appointments/{created['id']}/cancel", json={"version": 1})

    assert stale.status_code == 409
    assert stale.json()["code"] == VERSION_CONFLICT
    assert stored(direct, created["id"])["status"] == "scheduled"
    current = client.patch(f"/appointments/{created['id']}/cancel", json={"version": 2})
    assert (current.status_code, current.json()["status"]) == (200, "cancelled")


def test_rest_cancelling_a_completed_appointment_is_a_409_state_conflict(client, people):
    created = book(people)
    client.put(f"/appointments/{created['id']}", json=rest_body(1, status="completed"))

    response = client.patch(
        f"/appointments/{created['id']}/cancel", json={"version": created["version"]}
    )

    assert response.status_code == 409
    assert response.json()["code"] == STATE_CONFLICT
