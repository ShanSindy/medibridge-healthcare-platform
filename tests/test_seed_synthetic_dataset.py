"""
seed_synthetic_dataset.py against this session's disposable database: the target
authorization it shares with seed_demo_data.py, the administrator it requires, a dry run, a
committed load that the existing APIs can read, referential integrity, repeat refusal, rollback,
and the full Phase 6 volumes.

The synthetic-demo authorization marker (a comment on the public schema) is set only on this
session's verified disposable database, through the `authorized` fixture, and the previous
comment is restored afterwards, exactly as in test_seed_demo_data.py.
"""

import io
import os
import runpy
import secrets
import sys
from datetime import UTC, datetime

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql

import main as app_main
import seed_demo_data
import seed_synthetic_dataset as seeder
import synthetic_dataset as dataset
from auth_dependencies import get_current_user
from tests import db_safety
from user_service import create_user

ANCHOR = "2031-01-06T00:00:00+00:00"
SMALL = dataset.Profile(
    patients=60,
    providers=8,
    appointments=200,
    hl7_messages=400,
    audit_events=500,
    history_days=90,
    future_days=14,
)
TABLES = (
    "patients",
    "patient_identifiers",
    "providers",
    "appointments",
    "hl7_messages",
    "audit_logs",
)
SMALL_COUNTS = {
    "patients": 60,
    "patient_identifiers": 60,
    "providers": 8,
    "appointments": 200,
    "hl7_messages": 400,
    "audit_logs": 500,
}


def verified_connection(disposable_database, *, autocommit):
    conn = psycopg.connect(
        **disposable_database.config.connect_kwargs(disposable_database.name),
        autocommit=autocommit,
    )
    try:
        found, role_oid = db_safety.fetch_identity(conn, disposable_database.name)
        db_safety.check_identity(
            session_name=disposable_database.name,
            created=disposable_database.created,
            found=found,
            current_role_oid=role_oid,
            require_marker=True,
        )
        if not autocommit:
            conn.commit()
    except BaseException:
        conn.close()
        raise
    return conn


@pytest.fixture
def db(disposable_database):
    opened = []

    def open_verified():
        conn = verified_connection(disposable_database, autocommit=True)
        opened.append(conn)
        return conn

    yield open_verified
    for conn in opened:
        conn.close()


def set_public_schema_comment(disposable_database, value):
    conn = verified_connection(disposable_database, autocommit=True)
    try:
        conn.execute(sql.SQL("COMMENT ON SCHEMA public IS {}").format(sql.Literal(value)))
    finally:
        conn.close()


@pytest.fixture
def marker(disposable_database, db):
    conn = db()
    previous, oid = conn.execute(
        "SELECT obj_description('public'::regnamespace, 'pg_namespace'), oid "
        "FROM pg_database WHERE datname = current_database()"
    ).fetchone()

    def apply(value=None):
        expected = seed_demo_data.authorization_marker(disposable_database.name, oid)
        set_public_schema_comment(disposable_database, expected if value is None else value)
        return expected

    apply.oid = oid
    yield apply
    set_public_schema_comment(disposable_database, previous)


@pytest.fixture
def authorized(marker):
    return marker()


@pytest.fixture
def users(db):
    """An administrator, a scheduler and a clinician, as provision_user.py would create."""
    db()  # verifies the disposable database before any user is written
    made = {}
    for role in ("admin", "scheduler", "clinician"):
        made[role] = create_user(
            username=f"synthetic.{role}",
            email=f"synthetic.{role}@example.org",
            password=secrets.token_urlsafe(24),
            role=role,
        )
    return made


def counts(db):
    conn = db()
    return {
        name: conn.execute(
            sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier("public", name))
        ).fetchone()[0]
        for name in TABLES
    }


def run(database, *extra, profile=SMALL, environ=None, anchor=ANCHOR, seed=None):
    out = io.StringIO()
    argv = ["--database", database, *extra]
    if anchor is not None:
        argv += ["--anchor", anchor]
    if seed is not None:
        argv += ["--seed", str(seed)]
    code = seeder.main(
        argv, environ=os.environ if environ is None else environ, out=out, profile=profile
    )
    return code, out.getvalue()


PLACEHOLDER_ENV = {
    "DB_HOST": "127.0.0.1",
    "DB_PORT": "9",
    "DB_USER": "placeholder",
    "DB_PASSWORD": "placeholder-not-a-secret",
}


@pytest.fixture
def no_connection(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the command must refuse before connecting")

    monkeypatch.setattr(seed_demo_data, "open_connection", refuse)


# --- refusals before connecting (the shared target checks) ------------------------------------


@pytest.mark.parametrize("database", sorted(seed_demo_data.PROTECTED_DATABASES))
def test_every_protected_database_is_refused_before_connecting(database, no_connection, capsys):
    code, output = run(
        database, "--confirm-synthetic-demo", environ={**PLACEHOLDER_ENV, "DB_NAME": database}
    )

    assert code == seed_demo_data.EXIT_REFUSED_TARGET
    assert f"refusing to seed the protected database {database}" in capsys.readouterr().err
    assert "placeholder-not-a-secret" not in output


def test_configured_target_mismatch_is_refused_before_connecting(no_connection, capsys):
    code, _ = run("demo_one", "--dry-run", environ={**PLACEHOLDER_ENV, "DB_NAME": "demo_two"})

    assert code == seed_demo_data.EXIT_REFUSED_TARGET
    assert "does not match the configured DB_NAME" in capsys.readouterr().err


def test_an_explicit_mode_is_required(disposable_database):
    with pytest.raises(SystemExit) as raised:
        seeder.main(["--database", disposable_database.name], environ=os.environ)
    assert raised.value.code == 2


def test_the_entry_point_runs_main(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["seed_synthetic_dataset.py", "--help"])
    with pytest.raises(SystemExit) as raised:
        runpy.run_path(seeder.__file__, run_name="__main__")
    assert raised.value.code == 0
    assert "Exit codes" in capsys.readouterr().out


# --- refusals on the real connection ----------------------------------------------------------


def test_a_database_without_the_authorization_marker_is_refused_and_writes_nothing(
    disposable_database, db, users, capsys
):
    code, _ = run(disposable_database.name, "--confirm-synthetic-demo")

    assert code == seed_demo_data.EXIT_REFUSED_TARGET
    assert "not authorized for synthetic demonstration data" in capsys.readouterr().err
    assert counts(db) == dict.fromkeys(TABLES, 0)


def test_no_administrator_means_nothing_is_written(disposable_database, db, authorized, capsys):
    code, _ = run(disposable_database.name, "--confirm-synthetic-demo")

    assert code == seeder.EXIT_NO_USERS
    assert "no active administrator" in capsys.readouterr().err
    assert counts(db) == dict.fromkeys(TABLES, 0)


def test_an_inactive_administrator_or_other_roles_alone_do_not_count(
    disposable_database, db, authorized, users, capsys
):
    db().execute("UPDATE users SET is_active = FALSE WHERE role = 'admin'")

    code, _ = run(disposable_database.name, "--confirm-synthetic-demo")
    dry, output = run(disposable_database.name, "--dry-run")

    assert code == dry == seeder.EXIT_NO_USERS
    assert "0 active administrator(s)" in output
    assert counts(db) == dict.fromkeys(TABLES, 0)


def test_a_table_that_already_holds_rows_is_refused_by_name(
    disposable_database, db, authorized, users, capsys
):
    db().execute(
        "INSERT INTO hl7_messages (sending_application, sending_facility, message_control_id, "
        "message_type) VALUES ('X', 'Y', 'EXISTING-1', 'ADT^A04')"
    )

    code, _ = run(disposable_database.name, "--confirm-synthetic-demo")

    assert code == seed_demo_data.EXIT_NOT_EMPTY
    assert "hl7_messages" in capsys.readouterr().err
    assert counts(db)["hl7_messages"] == 1
    assert counts(db)["patients"] == 0


def test_an_impossible_profile_is_refused_without_writing(
    disposable_database, db, authorized, users, capsys
):
    impossible = dataset.Profile(patients=60, providers=8, appointments=200, audit_events=20000)

    code, _ = run(disposable_database.name, "--confirm-synthetic-demo", profile=impossible)

    assert code == seed_demo_data.EXIT_INVALID_ARGUMENTS
    assert "could not be generated" in capsys.readouterr().err
    assert counts(db) == dict.fromkeys(TABLES, 0)


# --- dry run ----------------------------------------------------------------------------------


def test_a_dry_run_checks_the_target_and_writes_nothing(disposable_database, db, authorized, users):
    code, output = run(disposable_database.name, "--dry-run")

    assert code == seeder.EXIT_SEEDED
    assert "Dry run: tables empty; 1 active administrator(s); nothing was written" in output
    assert os.environ["DB_PASSWORD"] not in output
    assert counts(db) == dict.fromkeys(TABLES, 0)


# --- real loading -----------------------------------------------------------------------------


def expected_digest(users, seed=dataset.DEFAULT_SEED):
    actors = {role: [users[role]["id"]] for role in ("admin", "clinician", "scheduler")}
    anchor = datetime.fromisoformat(ANCHOR)
    return dataset.build_dataset(SMALL, seed, anchor, actors).digest()


def test_a_load_commits_everything_and_the_data_is_consistent(
    disposable_database, db, authorized, users
):
    users_before = db().execute("SELECT * FROM users ORDER BY id").fetchall()

    code, output = run(disposable_database.name, "--confirm-synthetic-demo")

    assert code == seeder.EXIT_SEEDED, output
    assert "transaction committed" in output
    assert os.environ["DB_PASSWORD"] not in output
    assert counts(db) == SMALL_COUNTS
    conn = db()
    assert conn.execute("SELECT * FROM users ORDER BY id").fetchall() == users_before
    # Every audit event refers to a record that exists, and to an existing user.
    for kind, name in (
        ("patient", "patients"),
        ("provider", "providers"),
        ("appointment", "appointments"),
    ):
        missing = conn.execute(
            sql.SQL(
                "SELECT count(*) FROM audit_logs a WHERE a.resource_type = %s AND NOT EXISTS "
                "(SELECT 1 FROM {} t WHERE t.id::text = a.resource_id)"
            ).format(sql.Identifier(name)),
            (kind,),
        ).fetchone()[0]
        assert missing == 0
    assert conn.execute(
        "SELECT count(*) FROM audit_logs WHERE user_id IS NULL OR details->>'synthetic_dataset' "
        "IS DISTINCT FROM %s",
        (dataset.DATASET_ID,),
    ).fetchone() == (0,)
    assert conn.execute(
        "SELECT count(*) FROM patient_identifiers WHERE system = %s AND value LIKE 'SYN-%%'",
        (dataset.MRN_SYSTEM,),
    ).fetchone() == (60,)
    assert conn.execute("SELECT DISTINCT status FROM hl7_messages").fetchall() == [("processed",)]
    assert f"'digest': '{expected_digest(users)}'" in output


def test_the_same_seed_and_anchor_load_the_same_data_and_another_seed_does_not(
    disposable_database, db, authorized, users
):
    code, output = run(disposable_database.name, "--confirm-synthetic-demo", seed=5)
    assert code == seeder.EXIT_SEEDED, output
    assert f"'digest': '{expected_digest(users, seed=5)}'" in output
    assert expected_digest(users, seed=5) != expected_digest(users, seed=6)


def test_existing_apis_read_the_loaded_data(disposable_database, db, authorized, users):
    assert run(disposable_database.name, "--confirm-synthetic-demo")[0] == seeder.EXIT_SEEDED
    admin = users["admin"]
    previous = dict(app_main.app.dependency_overrides)
    app_main.app.dependency_overrides[get_current_user] = lambda: {
        k: admin[k] for k in ("id", "username", "email", "role", "is_active")
    }
    try:
        client = TestClient(app_main.app)
        patients = client.get("/patients", params={"limit": 25})
        assert patients.status_code == 200
        assert len(patients.json()) == 25
        assert patients.headers["X-Total-Count"] == "60"
        appointments = client.get("/appointments", params={"limit": 25, "include_details": True})
        assert appointments.headers["X-Total-Count"] == "200"
        first = appointments.json()[0]
        assert first["patient_name"]
        assert first["provider_specialty"]
        assert len(client.get("/providers", params={"limit": 100}).json()) == 8
        audit = client.get("/audit-logs", params={"limit": 50})
        assert audit.status_code == 200
        assert len(audit.json()["items"]) == 50
        hl7 = client.get("/hl7/messages", params={"limit": 25}).json()
        assert len(hl7["items"]) == 25
        assert all(item["status"] == "processed" for item in hl7["items"])
        summary = client.get("/dashboard/summary")
        assert summary.status_code == 200
        bundle = client.get(
            "/fhir/Patient", params={"identifier": "SYN-000001", "_count": 10}
        ).json()
        assert bundle["total"] == 1
    finally:
        app_main.app.dependency_overrides.clear()
        app_main.app.dependency_overrides.update(previous)


def test_a_repeat_run_is_refused_and_changes_nothing(disposable_database, db, authorized, users):
    assert run(disposable_database.name, "--confirm-synthetic-demo")[0] == seeder.EXIT_SEEDED
    before = (db().execute("SELECT max(id) FROM audit_logs").fetchone()[0], counts(db))

    code, _ = run(disposable_database.name, "--confirm-synthetic-demo")
    dry, _ = run(disposable_database.name, "--dry-run")

    assert code == dry == seed_demo_data.EXIT_NOT_EMPTY
    assert (db().execute("SELECT max(id) FROM audit_logs").fetchone()[0], counts(db)) == before


# --- failures ---------------------------------------------------------------------------------


def test_a_failed_verification_rolls_everything_back(
    disposable_database, db, authorized, users, monkeypatch, capsys
):
    def refuse(cur, expected):
        raise seed_demo_data.SeedRefused(
            "verification failed: test; nothing was written (the transaction was not committed)",
            seed_demo_data.EXIT_UNEXPECTED,
        )

    monkeypatch.setattr(seeder, "verify_loaded", refuse)

    code, _ = run(disposable_database.name, "--confirm-synthetic-demo")

    assert code == seed_demo_data.EXIT_UNEXPECTED
    assert "verification failed" in capsys.readouterr().err
    assert counts(db) == dict.fromkeys(TABLES, 0)


def test_a_wrong_count_is_caught_before_commit(
    disposable_database, db, authorized, users, monkeypatch, capsys
):
    real = seeder.load

    def short(cur, data):
        counts_ = real(cur, data)
        counts_["appointments"] += 1
        return counts_

    monkeypatch.setattr(seeder, "load", short)

    code, _ = run(disposable_database.name, "--confirm-synthetic-demo")

    assert code == seed_demo_data.EXIT_UNEXPECTED
    assert "appointments holds 200 rows, expected 201" in capsys.readouterr().err
    assert counts(db) == dict.fromkeys(TABLES, 0)


def test_verify_loaded_reports_an_audit_event_that_refers_to_a_missing_record(
    disposable_database, db, authorized, users
):
    conn = psycopg.connect(**disposable_database.config.connect_kwargs(disposable_database.name))
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO audit_logs (user_id, action, resource_type, resource_id, outcome) "
                "VALUES (%s, 'patient.update', 'patient', '999999', 'success')",
                (users["admin"]["id"],),
            )
            with pytest.raises(seed_demo_data.SeedRefused, match="refer to a missing patient"):
                seeder.verify_loaded(cur, {"audit_logs": 1})
    finally:
        conn.rollback()
        conn.close()


def test_a_database_constraint_failure_rolls_back_and_is_sanitized(
    disposable_database, db, authorized, users, monkeypatch, capsys
):
    real = dataset.build_dataset

    def overlapping(profile, seed, anchor, actors):
        data = real(profile, seed, anchor, actors)
        first = next(a for a in data.appointments if a.status != "cancelled")
        clash = first._replace(
            patient=(first.patient + 1) % len(data.patients), status=first.status
        )
        index = data.appointments.index(first)
        data.appointments[index] = first._replace(status="scheduled")
        data.appointments.append(clash._replace(status="scheduled"))
        return data

    monkeypatch.setattr(dataset, "build_dataset", overlapping)

    code, _ = run(disposable_database.name, "--confirm-synthetic-demo")

    assert code == seed_demo_data.EXIT_UNEXPECTED
    err = capsys.readouterr().err
    assert "unexpected database error (SQLSTATE 23P01)" in err
    assert "nothing was written (the transaction was not committed)" in err
    assert counts(db) == dict.fromkeys(TABLES, 0)


# --- the Phase 6 volumes -----------------------------------------------------------------

# --- the Phase 6 volumes -----------------------------------------------------------------


def test_the_phase6_dataset_loads_at_full_size_within_the_command_timeouts(
    disposable_database, db, authorized, users
):
    code, output = run(disposable_database.name, "--confirm-synthetic-demo", profile=dataset.PHASE6)

    assert code == seeder.EXIT_SEEDED, output
    assert counts(db) == {
        "patients": 1000,
        "patient_identifiers": 1000,
        "providers": 50,
        "appointments": 5000,
        "hl7_messages": 10000,
        "audit_logs": 15000,
    }
    conn = db()
    assert conn.execute("SELECT count(DISTINCT specialty) FROM providers").fetchone() == (15,)
    assert conn.execute(
        "SELECT count(*) FROM appointments WHERE status = 'scheduled' AND starts_at < %s",
        (datetime.fromisoformat(ANCHOR),),
    ).fetchone() == (0,)
    first, last = conn.execute("SELECT min(created_at), max(created_at) FROM audit_logs").fetchone()
    assert (last - first).days >= 330
    assert last < datetime.fromisoformat(ANCHOR).astimezone(UTC)
    assert "Seeded the synthetic dataset in" in output
