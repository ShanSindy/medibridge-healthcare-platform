"""
Appointment writes (create, update, cancel) on db_engine.write_transaction(), against this
session's disposable database.

The contract tests have fixed expectations and were run against the previous
database.get_connection() implementation before the change: the returned dictionaries
(keys, order, value types), the persisted rows read back on an independent connection,
omitted versus explicit null reasons, None for missing appointments, cancellation and
rescheduling semantics, the overlap rule and foreign keys (violated constraint, nothing
persisted), the REST status codes and bodies, and concurrent writers waiting for and
then honouring each other's commit or rollback. The remaining tests cover what the move
adds: one managed read-write transaction per write with the engine's timeouts, rollback
of the whole write when its block fails, SQLAlchemy-wrapped errors with a clean pooled
connection afterwards, and the lock timeout.
"""

import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from psycopg import errors
from sqlalchemy import exc as sa_exc

import appointment_service
import db_engine
import main
from appointment_service import cancel_appointment, create_appointment, update_appointment
from auth_dependencies import get_current_user
from db_errors import sqlstate, violated_constraint
from models import AppointmentCreate, AppointmentUpdate
from routers.appointments import create_appointment_endpoint, update_appointment_endpoint
from tests.pg_helpers import verified_connection, verified_engine, wait_until

KEYS = [
    "id",
    "patient_id",
    "provider_id",
    "starts_at",
    "ends_at",
    "status",
    "reason",
    "created_at",
    "version",
]
REST_KEYS = [
    "patient_id",
    "provider_id",
    "starts_at",
    "ends_at",
    "reason",
    "id",
    "status",
    "created_at",
    "version",
]
OVERLAP = {"detail": "This provider already has a scheduled appointment during the requested time."}
NOT_FOUND = {"detail": "Appointment not found"}
PATIENT_NOT_FOUND = {"detail": "Patient not found"}
PROVIDER_NOT_FOUND = {"detail": "Provider not found"}
OVERLAP_CONSTRAINT = "appointments_no_provider_overlap"
# A rejected write raises a psycopg error (previously) or its SQLAlchemy wrapper (now).
DATABASE_ERRORS = (psycopg.Error, sa_exc.DBAPIError)
NINE = datetime(2031, 5, 5, 9, 0, tzinfo=UTC)


# --- fixtures and helpers ----------------------------------------------------------------


@pytest.fixture
def direct(disposable_database):
    with verified_connection(disposable_database) as conn:
        yield conn


@contextmanager
def _engine(disposable_database, monkeypatch, *, statement, lock):
    with verified_engine(
        disposable_database,
        DB_POOL_SIZE="1",
        DB_POOL_MAX_OVERFLOW="0",
        DB_POOL_TIMEOUT_SECONDS="5",
        DB_STATEMENT_TIMEOUT_SECONDS=statement,
        DB_LOCK_TIMEOUT_SECONDS=lock,
    ) as test_engine:
        monkeypatch.setattr(db_engine, "_engine", test_engine)
        yield test_engine


@pytest.fixture
def engine(disposable_database, monkeypatch):
    """The process engine, replaced by a one-connection one with 2 s / 1 s timeouts."""
    with _engine(disposable_database, monkeypatch, statement="2", lock="1") as test_engine:
        yield test_engine


@pytest.fixture
def waiting_engine(disposable_database, monkeypatch):
    """A one-connection engine whose lock timeout outlasts the concurrency tests' waits."""
    with _engine(disposable_database, monkeypatch, statement="30", lock="20") as test_engine:
        yield test_engine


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
def people(direct):
    """Two synthetic patients and two synthetic providers."""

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

    return {"p1": patient("Ada"), "p2": patient("Bo"), "r1": provider("Cy"), "r2": provider("Di")}


def booking(people, starts=NINE, minutes=30, provider="r1", patient="p1", **fields):
    return AppointmentCreate(
        patient_id=people[patient],
        provider_id=people[provider],
        starts_at=starts,
        ends_at=starts + timedelta(minutes=minutes),
        **fields,
    )


def change(starts=NINE, minutes=30, status="scheduled", version=1, **fields):
    return AppointmentUpdate(
        version=version,
        starts_at=starts,
        ends_at=starts + timedelta(minutes=minutes),
        status=status,
        **fields,
    )


def body(people, starts=NINE, minutes=30, provider="r1", patient="p1", **fields):
    return {
        "patient_id": people.get(patient, patient),
        "provider_id": people.get(provider, provider),
        "starts_at": starts.isoformat(),
        "ends_at": (starts + timedelta(minutes=minutes)).isoformat(),
        **fields,
    }


def stored(direct, appointment_id):
    row = direct.execute(
        "SELECT id, patient_id, provider_id, starts_at, ends_at, status, reason, created_at, "
        "version "
        "FROM appointments WHERE id = %s",
        (appointment_id,),
    ).fetchone()
    return None if row is None else dict(zip(KEYS, row, strict=True))


def all_rows(direct):
    return direct.execute(
        "SELECT id, patient_id, provider_id, starts_at, ends_at, status, reason, created_at, "
        "version "
        "FROM appointments ORDER BY id"
    ).fetchall()


def no_open_transactions(direct) -> bool:
    count = direct.execute(
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND pid <> pg_backend_pid() "
        "AND state LIKE 'idle in transaction%'"
    ).fetchone()[0]
    return count == 0


# --- contract: create ----------------------------------------------------------------------


def test_create_returns_the_stored_row_as_a_plain_dict(people, direct):
    created = create_appointment(booking(people, reason="Synthetic check-up"))

    assert type(created) is dict
    assert list(created) == KEYS
    assert type(created["id"]) is int
    assert created["starts_at"] == NINE
    assert created["starts_at"].tzinfo is not None
    assert created["ends_at"] == NINE + timedelta(minutes=30)
    assert created["status"] == "scheduled"
    assert created["reason"] == "Synthetic check-up"
    assert isinstance(created["created_at"], datetime)
    assert created["created_at"].tzinfo is not None
    assert created == stored(direct, created["id"])


@pytest.mark.parametrize("fields", [{}, {"reason": None}], ids=["omitted", "explicit-null"])
def test_create_without_a_reason_stores_null(people, direct, fields):
    created = create_appointment(booking(people, **fields))

    assert created["reason"] is None
    assert stored(direct, created["id"])["reason"] is None


def test_create_keeps_the_instant_of_a_non_utc_offset(people, direct):
    offset = datetime.fromisoformat("2031-05-05T03:00:00-06:00")
    created = create_appointment(booking(people, starts=offset))

    assert created["starts_at"] == offset  # the same instant, whatever offset it is shown in
    assert stored(direct, created["id"])["starts_at"] == offset


# --- contract: update and cancel -----------------------------------------------------------


def test_update_sets_its_fields_and_keeps_the_rest(people, direct):
    created = create_appointment(booking(people, reason="Before"))

    updated = update_appointment(
        created["id"], change(NINE + timedelta(hours=2), 45, status="completed", reason="After")
    )

    assert type(updated) is dict
    assert list(updated) == KEYS
    assert updated == stored(direct, created["id"])
    assert updated == {
        **created,
        "starts_at": NINE + timedelta(hours=2),
        "ends_at": NINE + timedelta(hours=2, minutes=45),
        "status": "completed",
        "reason": "After",
        "version": 2,
    }


@pytest.mark.parametrize("fields", [{}, {"reason": None}], ids=["omitted", "explicit-null"])
def test_update_without_a_reason_clears_the_stored_reason(people, direct, fields):
    created = create_appointment(booking(people, reason="Will be cleared"))

    updated = update_appointment(created["id"], change(**fields))

    assert updated["reason"] is None
    assert stored(direct, created["id"])["reason"] is None


def test_update_of_a_missing_appointment_is_none_and_changes_nothing(people, direct):
    create_appointment(booking(people))
    before = all_rows(direct)

    assert update_appointment(999_999, change()) is None
    assert all_rows(direct) == before


def test_cancel_sets_only_the_status_and_is_repeatable(people, direct):
    created = create_appointment(booking(people, reason="Kept"))

    cancelled = cancel_appointment(created["id"], expected_version=created["version"])

    assert type(cancelled) is dict
    assert list(cancelled) == KEYS
    assert cancelled == {**created, "status": "cancelled", "version": 2}
    assert cancelled == stored(direct, created["id"])
    assert cancel_appointment(created["id"], expected_version=created["version"]) == cancelled


def test_cancel_of_a_completed_appointment_is_refused_and_changes_nothing(people, direct):
    created = create_appointment(booking(people))
    update_appointment(created["id"], change(status="completed"))
    before = stored(direct, created["id"])

    with pytest.raises(appointment_service.AppointmentConflict):
        cancel_appointment(created["id"], expected_version=created["version"])

    assert stored(direct, created["id"]) == before


def test_cancel_of_a_missing_appointment_is_none_and_changes_nothing(people, direct):
    create_appointment(booking(people))
    before = all_rows(direct)

    assert cancel_appointment(999_999, expected_version=1) is None
    assert all_rows(direct) == before


# --- contract: overlap rule and foreign keys -----------------------------------------------


def test_an_overlapping_create_names_the_rule_and_persists_nothing(people, direct):
    create_appointment(booking(people))
    before = all_rows(direct)

    with pytest.raises(DATABASE_ERRORS) as caught:
        create_appointment(booking(people, NINE + timedelta(minutes=15), patient="p2"))

    assert violated_constraint(caught.value) == OVERLAP_CONSTRAINT
    assert all_rows(direct) == before


def test_the_overlap_rule_only_covers_scheduled_appointments_of_one_provider(people, direct):
    first = create_appointment(booking(people))
    # Back to back (half-open ranges), another provider, or not scheduled: all allowed.
    create_appointment(booking(people, NINE + timedelta(minutes=30), patient="p2"))
    create_appointment(booking(people, provider="r2", patient="p2"))
    update_appointment(first["id"], change(status="completed"))
    create_appointment(booking(people, NINE + timedelta(minutes=5), minutes=20, patient="p2"))

    assert len(all_rows(direct)) == 4


def test_cancelling_frees_the_slot_and_rescheduling_it_back_is_refused(people, direct):
    first = create_appointment(booking(people, reason="First"))
    cancel_appointment(first["id"], expected_version=first["version"])
    second = create_appointment(booking(people, patient="p2", reason="Second"))

    # Phase 6.5: the cancelled appointment cannot be revived at all, so the refusal is by
    # its state; the overlap rule stays the guard for scheduled appointments.
    with pytest.raises(appointment_service.AppointmentConflict) as caught:
        update_appointment(first["id"], change(reason="Back again", version=2))

    assert caught.value.code == "appointment_state_conflict"
    assert stored(direct, first["id"])["status"] == "cancelled"
    assert stored(direct, first["id"])["reason"] == "First"
    assert stored(direct, second["id"])["status"] == "scheduled"


def test_an_update_into_an_occupied_slot_names_the_rule_and_changes_nothing(people, direct):
    create_appointment(booking(people))
    later = create_appointment(booking(people, NINE + timedelta(hours=1), patient="p2"))
    before = all_rows(direct)

    with pytest.raises(DATABASE_ERRORS) as caught:
        update_appointment(later["id"], change(NINE + timedelta(minutes=20)))

    assert violated_constraint(caught.value) == OVERLAP_CONSTRAINT
    assert all_rows(direct) == before


@pytest.mark.parametrize(
    "field, constraint",
    [
        ("patient_id", "appointments_patient_id_fkey"),
        ("provider_id", "appointments_provider_id_fkey"),
    ],
)
def test_a_missing_patient_or_provider_names_the_foreign_key(people, direct, field, constraint):
    data = booking(people).model_dump()
    data[field] = 999_999

    with pytest.raises(DATABASE_ERRORS) as caught:
        create_appointment(AppointmentCreate(**data))

    assert violated_constraint(caught.value) == constraint
    assert all_rows(direct) == []


@pytest.mark.parametrize("endpoint", ["create", "update"])
def test_an_unmapped_constraint_violation_is_not_translated_by_the_router(people, direct, endpoint):
    # The request models never let these through; built without validation, they reach
    # PostgreSQL's CHECK constraints, which no endpoint maps to a client error.
    if endpoint == "create":
        bad = AppointmentCreate.model_construct(
            patient_id=people["p1"],
            provider_id=people["r1"],
            starts_at=NINE,
            ends_at=NINE,
            reason=None,
        )
        call, expected = (
            (lambda: create_appointment_endpoint(bad, current_user={"id": None})),
            "appointments_valid_time",
        )
    else:
        created = create_appointment(booking(people))
        bad = AppointmentUpdate.model_construct(
            version=1,
            starts_at=NINE,
            ends_at=NINE + timedelta(minutes=30),
            status="postponed",
            reason=None,
        )
        call, expected = (
            (lambda: update_appointment_endpoint(created["id"], bad, current_user={"id": None})),
            "appointments_valid_status",
        )
    before = all_rows(direct)

    with pytest.raises(DATABASE_ERRORS) as caught:
        call()

    assert not isinstance(caught.value, HTTPException)
    assert violated_constraint(caught.value) == expected
    assert all_rows(direct) == before


@pytest.mark.parametrize(
    "native_type, endpoint",
    [
        (errors.ExclusionViolation, "create"),
        (errors.ForeignKeyViolation, "create"),
        (errors.ExclusionViolation, "update"),
    ],
)
def test_an_integrity_error_for_another_constraint_is_reraised_unchanged(
    monkeypatch, native_type, endpoint
):
    """Only the listed constraint names are mapped; any other is re-raised as it came."""

    class Other(native_type):
        @property
        def diag(self):  # type: ignore[override]
            return type("Diag", (), {"constraint_name": "some_future_constraint"})()

    wrapped = sa_exc.IntegrityError("INSERT ...", {}, Other("synthetic"), hide_parameters=True)

    def raising(*args, **kwargs):
        raise wrapped

    import routers.appointments as router

    monkeypatch.setattr(router, f"{endpoint}_appointment", raising)
    call = (
        (
            lambda: router.create_appointment_endpoint(
                AppointmentCreate.model_construct(), current_user={"id": None}
            )
        )
        if endpoint == "create"
        else (
            lambda: router.update_appointment_endpoint(
                1, AppointmentUpdate.model_construct(), current_user={"id": None}
            )
        )
    )
    with pytest.raises(sa_exc.IntegrityError) as caught:
        call()
    assert caught.value is wrapped


# --- contract: REST responses ----------------------------------------------------------------


def test_rest_writes_keep_their_status_codes_and_bodies(client, people, direct):
    created = client.post("/appointments", json=body(people, reason="Synthetic"))
    assert created.status_code == 201
    appointment = created.json()
    assert list(appointment) == REST_KEYS
    assert appointment["status"] == "scheduled"
    assert appointment["reason"] == "Synthetic"

    clash = client.post(
        "/appointments", json=body(people, NINE + timedelta(minutes=5), patient="p2")
    )
    assert (clash.status_code, clash.json()) == (409, OVERLAP)
    for field, detail in (("patient", PATIENT_NOT_FOUND), ("provider", PROVIDER_NOT_FOUND)):
        # A free slot: PostgreSQL checks the overlap rule before the foreign keys.
        missing = client.post(
            "/appointments", json=body(people, NINE + timedelta(hours=5), **{field: 999_999})
        )
        assert (missing.status_code, missing.json()) == (404, detail)

    other = client.post(
        "/appointments", json=body(people, NINE + timedelta(hours=1), patient="p2")
    ).json()
    moved = client.put(
        f"/appointments/{other['id']}",
        json={
            "version": 1,
            "starts_at": (NINE + timedelta(minutes=10)).isoformat(),
            "ends_at": (NINE + timedelta(minutes=40)).isoformat(),
            "status": "scheduled",
        },
    )
    assert (moved.status_code, moved.json()) == (409, OVERLAP)
    renamed = client.put(
        f"/appointments/{other['id']}",
        json={
            "version": 1,
            "starts_at": (NINE + timedelta(hours=1)).isoformat(),
            "ends_at": (NINE + timedelta(hours=1, minutes=30)).isoformat(),
            "status": "completed",
            "reason": "Done",
        },
    )
    assert renamed.status_code == 200
    assert list(renamed.json()) == REST_KEYS
    assert renamed.json()["status"] == "completed"
    assert renamed.json()["reason"] == "Done"

    missing = client.put(
        "/appointments/999999",
        json={
            "version": 1,
            "starts_at": NINE.isoformat(),
            "ends_at": (NINE + timedelta(minutes=5)).isoformat(),
            "status": "scheduled",
        },
    )
    assert (missing.status_code, missing.json()) == (404, NOT_FOUND)

    cancelled = client.patch(
        f"/appointments/{appointment['id']}/cancel", json={"version": appointment["version"]}
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert list(cancelled.json()) == REST_KEYS
    gone = client.patch("/appointments/999999/cancel", json={"version": 1})
    assert (gone.status_code, gone.json()) == (404, NOT_FOUND)
    assert [r[5] for r in all_rows(direct)] == ["cancelled", "completed"]


# --- contract: concurrent writers ------------------------------------------------------------


@contextmanager
def holding(disposable_database, sql, params=()):
    """
    An uncommitted write on its own connection. The server ends the holder by itself if
    the test does not (idle_in_transaction_session_timeout), whatever the engine does.
    """
    with verified_connection(disposable_database) as holder:
        holder.autocommit = False
        holder.execute("SET idle_in_transaction_session_timeout = '20s'")
        holder.execute(sql, params)
        yield holder


def in_background(call):
    outcome = {}

    def run():
        try:
            outcome["response"] = call()
        except BaseException as exc:  # reported by the test, never swallowed
            outcome["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, outcome


def blocked_by(direct, holder) -> bool:
    waiting = direct.execute(
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND %s = ANY(pg_blocking_pids(pid))",
        (holder.info.backend_pid,),
    ).fetchone()[0]
    return waiting > 0


def finished(thread, outcome):
    thread.join(timeout=60)
    assert not thread.is_alive(), "the worker did not finish"
    assert "error" not in outcome, outcome.get("error")
    return outcome["response"]


HOLD_BOOKING = (
    "INSERT INTO appointments (patient_id, provider_id, starts_at, ends_at, reason) "
    "VALUES (%s, %s, %s, %s, 'Held')"
)


@pytest.mark.parametrize("holder_ends", ["commit", "rollback"])
def test_an_overlapping_booking_over_rest_waits_for_the_first_writer(
    disposable_database, waiting_engine, client, people, direct, holder_ends
):
    params = (people["p2"], people["r1"], NINE, NINE + timedelta(minutes=30))
    with holding(disposable_database, HOLD_BOOKING, params) as holder:
        thread, outcome = in_background(
            lambda: client.post(
                "/appointments", json=body(people, NINE + timedelta(minutes=10), reason="Racer")
            )
        )
        assert wait_until(lambda: blocked_by(direct, holder))
        getattr(holder, holder_ends)()
        response = finished(thread, outcome)

    reasons = [r[6] for r in all_rows(direct)]
    if holder_ends == "commit":
        assert (response.status_code, response.json()) == (409, OVERLAP)
        assert reasons == ["Held"]
    else:
        assert response.status_code == 201
        assert reasons == ["Racer"]
    assert no_open_transactions(direct)


@pytest.mark.parametrize("holder_ends", ["commit", "rollback"])
def test_a_booking_waits_for_a_concurrent_provider_removal(
    disposable_database, waiting_engine, client, people, direct, holder_ends
):
    sql, params = "DELETE FROM providers WHERE id = %s", (people["r2"],)
    with holding(disposable_database, sql, params) as holder:
        thread, outcome = in_background(
            lambda: client.post("/appointments", json=body(people, provider="r2"))
        )
        assert wait_until(lambda: blocked_by(direct, holder))
        getattr(holder, holder_ends)()
        response = finished(thread, outcome)

    if holder_ends == "commit":
        assert (response.status_code, response.json()) == (404, PROVIDER_NOT_FOUND)
        assert all_rows(direct) == []
    else:
        assert response.status_code == 201
        assert len(all_rows(direct)) == 1
    assert no_open_transactions(direct)


@pytest.mark.parametrize("holder_ends", ["commit", "rollback"])
def test_a_reschedule_waits_for_a_concurrent_cancellation(
    disposable_database, waiting_engine, client, people, direct, holder_ends
):
    created = create_appointment(booking(people, reason="Original"))
    sql = (
        "UPDATE appointments SET status = 'cancelled', reason = 'Cancelled by A', "
        "version = version + 1 WHERE id = %s"
    )
    with holding(disposable_database, sql, (created["id"],)) as holder:
        thread, outcome = in_background(
            lambda: client.put(
                f"/appointments/{created['id']}",
                json={
                    "version": 1,
                    "starts_at": (NINE + timedelta(hours=3)).isoformat(),
                    "ends_at": (NINE + timedelta(hours=3, minutes=30)).isoformat(),
                    "status": "scheduled",
                    "reason": "Rescheduled by B",
                },
            )
        )
        assert wait_until(lambda: blocked_by(direct, holder))
        getattr(holder, holder_ends)()
        response = finished(thread, outcome)

    row = stored(direct, created["id"])
    if holder_ends == "commit":
        # B waited for A's row lock and then saw the cancellation: it is refused, never
        # applied over it (Phase 6.5; before, the later writer silently revived the row).
        assert response.status_code == 409
        assert response.json()["code"] == "appointment_state_conflict"
        assert (row["status"], row["reason"]) == ("cancelled", "Cancelled by A")
    else:
        # A rolled back: B's version still matches, so it applies.
        assert response.status_code == 200
        assert (row["status"], row["reason"]) == ("scheduled", "Rescheduled by B")
        assert row["starts_at"] == NINE + timedelta(hours=3)
    assert no_open_transactions(direct)


# --- the move: one managed transaction per write -------------------------------------------


def observe_write_transaction(monkeypatch, then=None):
    """Wraps appointment_service.write_transaction to record each block's settings."""
    real = appointment_service.write_transaction
    seen = []

    @contextmanager
    def observed():
        with real() as conn:
            seen.append(
                tuple(
                    conn.exec_driver_sql(f"SHOW {name}").scalar_one()
                    for name in ("transaction_read_only", "statement_timeout", "lock_timeout")
                )
            )
            yield conn
            if then is not None:
                then()

    monkeypatch.setattr(appointment_service, "write_transaction", observed)
    return seen


def test_each_write_is_one_managed_read_write_transaction_with_the_timeouts(
    monkeypatch, engine, people, direct
):
    seen = observe_write_transaction(monkeypatch)

    created = create_appointment(booking(people))
    other = create_appointment(booking(people, NINE + timedelta(hours=2), patient="p2"))
    update_appointment(created["id"], change(status="completed"))
    update_appointment(999_999, change())
    cancel_appointment(other["id"], expected_version=other["version"])
    cancel_appointment(999_999, expected_version=1)

    assert seen == [("off", "2s", "1s")] * 6
    assert engine.pool.checkedout() == 0
    assert no_open_transactions(direct)


def fail_after_the_write():
    raise RuntimeError("synthetic failure after the write, inside its transaction")


def test_a_failure_inside_the_block_rolls_the_write_back(monkeypatch, engine, people, direct):
    kept = create_appointment(booking(people, reason="Kept"))
    before = all_rows(direct)
    observe_write_transaction(monkeypatch, then=fail_after_the_write)

    for write in (
        lambda: create_appointment(booking(people, NINE + timedelta(hours=4), patient="p2")),
        lambda: update_appointment(kept["id"], change(status="completed", reason="Changed")),
        lambda: cancel_appointment(kept["id"], expected_version=kept["version"]),
    ):
        with pytest.raises(RuntimeError, match="synthetic failure"):
            write()
        assert all_rows(direct) == before

    assert engine.pool.checkedout() == 0
    assert no_open_transactions(direct)


def test_rejected_writes_raise_the_wrapped_error_and_release_the_connection(engine, people, direct):
    first = create_appointment(booking(people))
    later = create_appointment(booking(people, NINE + timedelta(hours=1), patient="p2"))
    bad_patient = booking(people, NINE + timedelta(hours=8)).model_dump() | {"patient_id": 999_999}

    rejected = [
        (
            lambda: create_appointment(booking(people, NINE + timedelta(minutes=5), patient="p2")),
            errors.ExclusionViolation,
        ),
        (
            lambda: update_appointment(later["id"], change(NINE + timedelta(minutes=5))),
            errors.ExclusionViolation,
        ),
        (lambda: create_appointment(AppointmentCreate(**bad_patient)), errors.ForeignKeyViolation),
    ]
    for write, native in rejected:
        with pytest.raises(sa_exc.IntegrityError) as caught:
            write()
        assert isinstance(caught.value.orig, native)
        assert engine.pool.checkedout() == 0

    assert no_open_transactions(direct)
    # The one pooled connection is clean: the next write succeeds first time.
    assert (
        cancel_appointment(first["id"], expected_version=first["version"])["status"] == "cancelled"
    )


@contextmanager
def recording_failures(monkeypatch):
    """Records what leaves each write's block, so a 500 is shown to be the lock timeout."""
    real = appointment_service.write_transaction
    escaped = []

    @contextmanager
    def recording():
        try:
            with real() as conn:
                yield conn
        except BaseException as exc:
            escaped.append(exc)
            raise

    monkeypatch.setattr(appointment_service, "write_transaction", recording)
    yield escaped


def test_a_write_waiting_too_long_for_a_lock_is_a_plain_500_and_changes_nothing(
    monkeypatch, disposable_database, engine, client, people, direct
):
    created = create_appointment(booking(people, reason="Locked"))
    requests = (
        (
            "row",
            lambda: client.put(
                f"/appointments/{created['id']}",
                json={
                    "version": 1,
                    "starts_at": NINE.isoformat(),
                    "ends_at": (NINE + timedelta(minutes=30)).isoformat(),
                    "status": "completed",
                },
            ),
        ),
        (
            "row",
            lambda: client.patch(
                f"/appointments/{created['id']}/cancel", json={"version": created["version"]}
            ),
        ),
        (
            "slot",
            lambda: client.post(
                "/appointments", json=body(people, NINE + timedelta(hours=6), patient="p2")
            ),
        ),
    )
    with recording_failures(monkeypatch) as escaped:
        for target, request in requests:
            with verified_connection(disposable_database) as holder:
                holder.autocommit = False
                # The holder's own server-side bound ends it if nothing else does.
                holder.execute("SET idle_in_transaction_session_timeout = '5s'")
                if target == "row":
                    holder.execute(
                        "SELECT id FROM appointments WHERE id = %s FOR UPDATE", (created["id"],)
                    )
                else:  # an uncommitted overlapping booking: the exclusion check must wait for it
                    holder.execute(
                        HOLD_BOOKING,
                        (
                            people["p1"],
                            people["r1"],
                            NINE + timedelta(hours=6),
                            NINE + timedelta(hours=6, minutes=30),
                        ),
                    )
                started = time.monotonic()
                response = request()
                waited = time.monotonic() - started
                holder.rollback()

            assert (response.status_code, response.text) == (500, "Internal Server Error")
            failure = escaped.pop()
            assert isinstance(failure, sa_exc.OperationalError)
            assert isinstance(failure.orig, errors.LockNotAvailable)
            assert sqlstate(failure) == "55P03"
            assert 0.8 <= waited < 4  # the 1 s lock timeout, not the holder's 5 s
            assert stored(direct, created["id"]) == created
            assert len(all_rows(direct)) == 1
            assert engine.pool.checkedout() == 0

    # The pool recovered: the next write succeeds on the same single connection.
    assert (
        cancel_appointment(created["id"], expected_version=created["version"])["status"]
        == "cancelled"
    )
