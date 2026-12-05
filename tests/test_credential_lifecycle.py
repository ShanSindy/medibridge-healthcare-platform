"""
Credential versions and account lifecycle (P5-M2B).

Covers: the `cv` token claim and its validation; the generic refusal of a token whose version
is no longer current; login returning the version of the same snapshot; the operator
operations rotate-password, deactivate and reactivate (state, version, audit event, no-op
rules, rollback, lock serialization); and the provisioning CLI's dispatch and exit codes.
Every database write goes to the disposable test database from the harness.
"""

import os
import secrets
import threading
import time
from contextlib import contextmanager

import jwt
import psycopg
import pytest
from fastapi.testclient import TestClient

import audit_service
import auth_dependencies
import auth_service
import main
import provision_user
import token_service
import user_service
from auth_service import authenticate_user
from security import hash_password
from tests.pg_helpers import verified_connection
from token_service import MAX_CREDENTIALS_VERSION, create_access_token, verify_access_token
from user_service import create_user, get_user_by_id

UNAUTHORIZED = {"detail": "Invalid or missing authentication credentials"}


def password() -> str:
    return "Synthetic-" + secrets.token_urlsafe(18)


@pytest.fixture
def client():
    return TestClient(main.app, raise_server_exceptions=False)


@pytest.fixture
def db(disposable_database):
    """Connections to the disposable database with explicit transactions."""
    with verified_connection(disposable_database) as conn:
        yield conn


@contextmanager
def transaction(database):
    with verified_connection(database) as conn:
        conn.autocommit = False
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


def account(db, username):
    return db.execute(
        "SELECT id, is_active, credentials_version, password_hash FROM users WHERE username = %s",
        (username,),
    ).fetchone()


def audit_rows(db, action):
    return db.execute(
        "SELECT user_id, resource_type, resource_id, outcome, details FROM audit_logs "
        "WHERE action = %s ORDER BY id",
        (action,),
    ).fetchall()


def me(client, token):
    return client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})


# --- the cv claim ------------------------------------------------------------------------


def test_issued_tokens_carry_the_credential_version():
    payload = verify_access_token(create_access_token(7, 4))

    assert payload is not None
    assert payload["sub"] == "7"
    assert payload["cv"] == 4


def test_the_largest_storable_version_round_trips():
    payload = verify_access_token(create_access_token(7, MAX_CREDENTIALS_VERSION))

    assert payload["cv"] == MAX_CREDENTIALS_VERSION


@pytest.mark.parametrize("version", [0, -1, MAX_CREDENTIALS_VERSION + 1, True, 1.0, "1", None])
def test_issuing_an_invalid_version_is_refused(version):
    with pytest.raises(ValueError, match="credentials_version"):
        create_access_token(1, version)


@pytest.mark.parametrize("user_id", [0, -1, True, "1"])
def test_issuing_for_an_invalid_user_is_refused(user_id):
    with pytest.raises(ValueError, match="user_id"):
        create_access_token(user_id, 1)


def _signed(claims: dict) -> str:
    return jwt.encode(claims, token_service.JWT_SECRET_KEY, algorithm=token_service.JWT_ALGORITHM)


def _claims(**overrides) -> dict:
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    base = {
        "sub": "1",
        "cv": 1,
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(minutes=30),
        "type": "access",
    }
    base.update(overrides)
    return base


def test_a_token_without_a_version_claim_is_rejected():
    claims = _claims()
    del claims["cv"]

    assert verify_access_token(_signed(claims)) is None


@pytest.mark.parametrize("version", [0, -1, MAX_CREDENTIALS_VERSION + 1, True, 1.0, "1", None, [1]])
def test_a_token_with_an_invalid_version_claim_is_rejected(version):
    assert verify_access_token(_signed(_claims(cv=version))) is None


# --- the authentication dependency -------------------------------------------------------


def _stub_account(monkeypatch, version, *, active=True):
    def fake(user_id):
        return {
            "id": user_id,
            "username": "synthetic.stub",
            "email": "stub@example.org",
            "role": "viewer",
            "is_active": active,
            "created_at": None,
            "credentials_version": version,
        }

    monkeypatch.setattr(auth_dependencies, "get_user_by_id", fake)


def test_a_token_for_the_current_version_is_accepted(client, monkeypatch):
    _stub_account(monkeypatch, version=3)

    response = me(client, create_access_token(1, 3))

    assert response.status_code == 200
    assert "credentials_version" not in response.json()


def test_a_token_for_a_superseded_version_gets_the_generic_refusal(client, monkeypatch):
    _stub_account(monkeypatch, version=3)
    stale = me(client, create_access_token(1, 2))
    _stub_account(monkeypatch, version=3, active=False)
    inactive = me(client, create_access_token(1, 3))

    assert (stale.status_code, stale.json()) == (401, UNAUTHORIZED)
    assert (inactive.status_code, inactive.json()) == (401, UNAUTHORIZED)
    assert stale.headers["www-authenticate"] == inactive.headers["www-authenticate"]


def test_a_version_claim_is_not_exposed_by_the_current_user_route(client):
    user = create_user("synthetic.exposed", "exposed@example.org", password())

    response = me(client, create_access_token(user["id"], 1))

    assert response.status_code == 200
    assert set(response.json()) == {"id", "username", "email", "role", "is_active"}


# --- login snapshot ----------------------------------------------------------------------


def test_login_returns_the_version_read_with_the_hash(client):
    secret = password()
    user = create_user("synthetic.login", "login@example.org", secret)

    signed_in = authenticate_user("synthetic.login", secret)

    assert signed_in["credentials_version"] == 1
    assert "password_hash" not in signed_in
    assert signed_in["id"] == user["id"]


# --- rotate-password, deactivate, reactivate (database) ----------------------------------


def test_rotation_invalidates_tokens_issued_before_it(client, disposable_database, db):
    old_secret, new_secret = password(), password()
    user = create_user("synthetic.rotated", "rotated@example.org", old_secret)
    old_token = create_access_token(user["id"], 1)
    assert me(client, old_token).status_code == 200

    with transaction(disposable_database) as conn:
        result = user_service.rotate_password(
            conn, "synthetic.rotated", user_service.hash_password_for_rotation(new_secret)
        )

    assert (result["changed"], result["credentials_version"]) == (True, 2)
    assert me(client, old_token).json() == UNAUTHORIZED
    assert authenticate_user("synthetic.rotated", old_secret) is None
    signed_in = authenticate_user("synthetic.rotated", new_secret)
    assert signed_in["credentials_version"] == 2
    assert me(client, create_access_token(user["id"], 2)).status_code == 200


def test_rotation_stores_an_argon2_hash_and_audits_without_identities(disposable_database, db):
    create_user("synthetic.audited", "audited@example.org", password())
    with transaction(disposable_database) as conn:
        user_service.rotate_password(
            conn, "synthetic.audited", user_service.hash_password_for_rotation(password())
        )

    user_id, _, _, password_hash = account(db, "synthetic.audited")
    assert password_hash.startswith("$argon2id$")
    (row,) = audit_rows(db, "user.password_rotated")
    assert row == (None, "user", str(user_id), "success", {"source": "operator_cli"})


def test_deactivation_refuses_login_and_existing_tokens(client, disposable_database, db):
    secret = password()
    user = create_user("synthetic.retired", "retired@example.org", secret)
    token = create_access_token(user["id"], 1)

    with transaction(disposable_database) as conn:
        result = user_service.set_account_active(conn, "synthetic.retired", active=False)

    assert (result["changed"], result["credentials_version"], result["is_active"]) == (
        True,
        2,
        False,
    )
    assert authenticate_user("synthetic.retired", secret) is None
    assert me(client, token).json() == UNAUTHORIZED
    (row,) = audit_rows(db, "user.deactivated")
    assert (row[1], row[3], row[4]) == ("user", "success", {"source": "operator_cli"})


def test_reactivation_restores_login_under_a_new_version(client, disposable_database, db):
    secret = password()
    user = create_user("synthetic.returning", "returning@example.org", secret)
    with transaction(disposable_database) as conn:
        user_service.set_account_active(conn, "synthetic.returning", active=False)
    with transaction(disposable_database) as conn:
        result = user_service.set_account_active(conn, "synthetic.returning", active=True)

    assert (result["changed"], result["credentials_version"]) == (True, 3)
    signed_in = authenticate_user("synthetic.returning", secret)
    assert signed_in["credentials_version"] == 3
    # Tokens from before the deactivation are stale, even though the account is active again.
    assert me(client, create_access_token(user["id"], 1)).json() == UNAUTHORIZED
    assert me(client, create_access_token(user["id"], 3)).status_code == 200
    assert len(audit_rows(db, "user.reactivated")) == 1


def test_repeating_a_state_change_changes_and_audits_nothing(disposable_database, db):
    create_user("synthetic.steady", "steady@example.org", password())
    with transaction(disposable_database) as conn:
        user_service.set_account_active(conn, "synthetic.steady", active=False)
    with transaction(disposable_database) as conn:
        again = user_service.set_account_active(conn, "synthetic.steady", active=False)

    assert again["changed"] is False
    assert account(db, "synthetic.steady")[2] == 2
    assert len(audit_rows(db, "user.deactivated")) == 1


def test_an_unknown_user_is_reported_and_changes_nothing(disposable_database, db):
    with transaction(disposable_database) as conn:
        assert user_service.rotate_password(conn, "synthetic.nobody", "h") is None
        assert user_service.set_account_active(conn, "synthetic.nobody", active=False) is None

    assert audit_rows(db, "user.deactivated") == []
    assert audit_rows(db, "user.password_rotated") == []


def test_a_rolled_back_change_leaves_neither_a_new_version_nor_an_audit_event(
    disposable_database, db
):
    create_user("synthetic.undone", "undone@example.org", password())
    with verified_connection(disposable_database) as conn:
        conn.autocommit = False
        user_service.set_account_active(conn, "synthetic.undone", active=False)
        conn.rollback()

    assert account(db, "synthetic.undone")[1:3] == (True, 1)
    assert audit_rows(db, "user.deactivated") == []


def test_a_failing_audit_write_rolls_back_the_state_change(disposable_database, db, monkeypatch):
    create_user("synthetic.guarded", "guarded@example.org", password())

    def failing_audit(**kwargs):
        raise RuntimeError("audit write failed")

    monkeypatch.setattr(user_service, "log_audit_event", failing_audit)
    with verified_connection(disposable_database) as conn:
        conn.autocommit = False
        with pytest.raises(RuntimeError, match="audit write failed"):
            user_service.set_account_active(conn, "synthetic.guarded", active=False)
        conn.rollback()

    assert account(db, "synthetic.guarded")[1:3] == (True, 1)


def test_a_concurrent_change_waits_for_the_locking_transaction_and_then_applies_once(
    disposable_database, db
):
    create_user("synthetic.contested", "contested@example.org", password())
    first = psycopg.connect(**disposable_database.config.connect_kwargs(disposable_database.name))
    second = psycopg.connect(**disposable_database.config.connect_kwargs(disposable_database.name))
    try:
        first.autocommit = False
        second.autocommit = False
        first.execute("SET idle_in_transaction_session_timeout = '60s'")
        user_service.rotate_password(first, "synthetic.contested", "hash-one")

        second.execute("SET lock_timeout = '1s'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            user_service.set_account_active(second, "synthetic.contested", active=False)
        second.rollback()

        first.commit()
    finally:
        first.close()
        second.close()

    assert account(db, "synthetic.contested")[1:3] == (True, 2)


# --- uncertain commit --------------------------------------------------------------------


class _LostCommit:
    closed = False

    def commit(self):
        raise psycopg.OperationalError("connection lost while committing")


def test_an_uncertain_lifecycle_commit_is_reported_and_never_retried():
    with pytest.raises(provision_user.ProvisioningError) as caught:
        provision_user.commit_or_report(
            _LostCommit(),
            "synthetic.operator",
            not_done=provision_user.NOT_CHANGED,
            subject="the change",
        )

    assert caught.value.exit_code == provision_user.EXIT_OUTCOME_UNKNOWN
    assert "the change may or may not have been changed" in str(caught.value)
    assert "Do not run the command again" in str(caught.value)


# --- provisioning CLI dispatch ------------------------------------------------------------


def _operate(disposable_database, username, *extra, replies=(), read=None):
    argv = ["--database", disposable_database.name, "--username", username, *extra]
    out = _Output()
    code = provision_user.main(
        argv,
        read_password=read or _answers(*replies),
        environ=os.environ,
        out=out,
    )
    return code, out.text


class _Output:
    def __init__(self):
        self.parts = []

    def write(self, text):
        self.parts.append(text)

    @property
    def text(self):
        return "".join(self.parts)


def _answers(*values):
    calls = []

    def read(prompt):
        calls.append(prompt)
        return values[len(calls) - 1]

    return read


def _never(prompt):
    raise AssertionError("no password may be requested for this operation")


def test_cli_rotation_prompts_twice_and_never_echoes_the_password(
    disposable_database, db, client, capsys
):
    old, new = password(), password()
    create_user("synthetic.cli-rotated", "cli-rotated@example.org", old)
    code, text = _operate(
        disposable_database,
        "synthetic.cli-rotated",
        "--operation",
        "rotate-password",
        replies=(new, new),
    )

    assert code == provision_user.EXIT_CREATED
    assert "Rotated the password of user synthetic.cli-rotated" in text
    stderr = capsys.readouterr().err
    assert new not in text + stderr
    assert old not in text + stderr
    assert authenticate_user("synthetic.cli-rotated", new)["credentials_version"] == 2
    assert authenticate_user("synthetic.cli-rotated", old) is None


def test_cli_rotation_with_mismatched_passwords_changes_nothing(disposable_database, db):
    create_user("synthetic.cli-mismatch", "cli-mismatch@example.org", password())
    code, _ = _operate(
        disposable_database,
        "synthetic.cli-mismatch",
        "--operation",
        "rotate-password",
        replies=(password(), password()),
    )

    assert code == provision_user.EXIT_PASSWORD_REJECTED
    assert account(db, "synthetic.cli-mismatch")[2] == 1


def test_cli_deactivation_and_reactivation_do_not_prompt(disposable_database, db, client):
    secret = password()
    user = create_user("synthetic.cli-toggle", "cli-toggle@example.org", secret)
    token = create_access_token(user["id"], 1)

    code, text = _operate(
        disposable_database, "synthetic.cli-toggle", "--operation", "deactivate", read=_never
    )
    assert code == provision_user.EXIT_CREATED
    assert "Deactivated user synthetic.cli-toggle" in text
    assert me(client, token).json() == UNAUTHORIZED

    again, again_text = _operate(
        disposable_database, "synthetic.cli-toggle", "--operation", "deactivate", read=_never
    )
    assert again == provision_user.EXIT_CREATED
    assert "already inactive; nothing was changed" in again_text
    assert account(db, "synthetic.cli-toggle")[2] == 2

    code, text = _operate(
        disposable_database, "synthetic.cli-toggle", "--operation", "reactivate", read=_never
    )
    assert code == provision_user.EXIT_CREATED
    assert "Reactivated user synthetic.cli-toggle" in text
    assert authenticate_user("synthetic.cli-toggle", secret)["credentials_version"] == 3


def test_cli_unknown_user_exits_with_not_found_and_changes_nothing(disposable_database, db):
    code, _ = _operate(
        disposable_database, "synthetic.cli-missing", "--operation", "deactivate", read=_never
    )

    assert code == provision_user.EXIT_USER_NOT_FOUND
    assert audit_rows(db, "user.deactivated") == []


@pytest.mark.parametrize(
    "extra",
    [
        ["--operation", "deactivate", "--email", "x@example.org"],
        ["--operation", "rotate-password", "--role", "viewer"],
        ["--operation", "reactivate", "--confirm-admin"],
        ["--operation", "rotate-password", "--password", "not-accepted"],
        ["--operation", "unknown"],
    ],
)
def test_lifecycle_operations_reject_arguments_that_do_not_apply(disposable_database, extra):
    argv = ["--database", disposable_database.name, "--username", "synthetic.x", *extra]

    with pytest.raises(SystemExit) as caught:
        provision_user.main(argv, read_password=_never, environ=os.environ, out=_Output())

    assert caught.value.code == 2


def test_create_still_requires_email_and_role(disposable_database):
    argv = ["--database", disposable_database.name, "--username", "synthetic.half"]

    with pytest.raises(SystemExit) as caught:
        provision_user.main(argv, read_password=_never, environ=os.environ, out=_Output())

    assert caught.value.code == 2


def test_create_through_the_explicit_operation_matches_the_default(disposable_database, db):
    username = "synthetic.explicit"
    secret = password()
    code, text = _operate(
        disposable_database,
        username,
        "--operation",
        "create",
        "--email",
        "explicit@example.org",
        "--role",
        "viewer",
        replies=(secret, secret),
    )

    assert code == provision_user.EXIT_CREATED
    assert "Created viewer user synthetic.explicit" in text
    assert account(db, username) is not None


def test_version_exposed_to_the_user_model_is_still_absent_from_creation():
    created = create_user("synthetic.shape", "shape@example.org", password())

    assert "credentials_version" not in created
    assert get_user_by_id(created["id"])["credentials_version"] == 1


def test_password_hashing_for_rotation_uses_the_same_hasher_as_creation():
    secret = password()
    assert user_service.hash_password_for_rotation(secret).startswith("$argon2id$")
    assert hash_password(secret).startswith("$argon2id$")


# --- login against a concurrent rotation -------------------------------------------------


def test_login_that_read_the_old_snapshot_issues_the_old_version_and_then_fails(
    disposable_database, db, client, monkeypatch
):
    """The real /auth/login route. The login reads its snapshot, is paused before password
    verification, the password is rotated and committed in a separate transaction, and only
    then is the login resumed."""
    old_secret, new_secret = password(), password()
    create_user("synthetic.race-login", "race-login@example.org", old_secret)
    snapshot_read = threading.Event()
    rotation_committed = threading.Event()
    real_verify = auth_service.verify_password

    def paused_verify(candidate, stored_hash):
        snapshot_read.set()
        if not rotation_committed.wait(timeout=30):
            raise RuntimeError("the rotation did not commit")
        return real_verify(candidate, stored_hash)

    monkeypatch.setattr(auth_service, "verify_password", paused_verify)
    response = {}

    def login():
        response["r"] = client.post(
            "/auth/login", data={"username": "synthetic.race-login", "password": old_secret}
        )

    worker = threading.Thread(target=login)
    worker.start()
    try:
        assert snapshot_read.wait(timeout=30), "the login never reached verification"
        with transaction(disposable_database) as conn:
            user_service.rotate_password(
                conn,
                "synthetic.race-login",
                user_service.hash_password_for_rotation(new_secret),
            )
    finally:
        rotation_committed.set()
        worker.join(timeout=30)
    assert not worker.is_alive()

    issued = response["r"]
    assert issued.status_code == 200
    token = issued.json()["access_token"]
    assert verify_access_token(token)["cv"] == 1  # the snapshot's version, not the new one
    assert me(client, token).json() == UNAUTHORIZED
    assert account(db, "synthetic.race-login")[2] == 2

    assert authenticate_user("synthetic.race-login", old_secret) is None
    current = client.post(
        "/auth/login", data={"username": "synthetic.race-login", "password": new_secret}
    )
    assert current.status_code == 200
    fresh = current.json()["access_token"]
    assert verify_access_token(fresh)["cv"] == 2
    assert me(client, fresh).status_code == 200


# --- lifecycle concurrency (row-lock serialization) --------------------------------------


def _connect(database):
    conn = psycopg.connect(**database.config.connect_kwargs(database.name))
    conn.autocommit = False
    conn.execute("SET idle_in_transaction_session_timeout = '60s'")
    return conn


def _wait_until_blocked(database, timeout=30.0):
    """Bounded poll for a session waiting on a lock in this database."""
    deadline = time.monotonic() + timeout
    with verified_connection(database) as watcher:
        while time.monotonic() < deadline:
            (waiting,) = watcher.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = %s "
                "AND wait_event_type = 'Lock'",
                (database.name,),
            ).fetchone()
            if waiting:
                return
            time.sleep(0.02)
    raise AssertionError("the second change never waited on the row lock")


def _second_change_behind_first(database, first_change, second_change):
    """Applies first_change in an uncommitted transaction, starts second_change in another
    thread (it must wait for the row lock), commits the first, and returns the second's
    result."""
    first = _connect(database)
    result = {}
    try:
        first_change(first)
        second = _connect(database)

        def run_second():
            try:
                result["value"] = second_change(second)
                second.commit()
            except BaseException as exc:  # reported to the test thread below
                second.rollback()
                result["error"] = exc
            finally:
                second.close()

        worker = threading.Thread(target=run_second)
        worker.start()
        _wait_until_blocked(database)
        first.commit()
        worker.join(timeout=30)
        assert not worker.is_alive()
    finally:
        first.close()
    if "error" in result:
        raise result["error"]
    return result["value"]


def test_two_concurrent_rotations_both_apply_and_each_writes_one_audit_event(
    disposable_database, db
):
    create_user("synthetic.twice", "twice@example.org", password())
    hashes = [user_service.hash_password_for_rotation(password()) for _ in range(2)]

    second = _second_change_behind_first(
        disposable_database,
        lambda conn: user_service.rotate_password(conn, "synthetic.twice", hashes[0]),
        lambda conn: user_service.rotate_password(conn, "synthetic.twice", hashes[1]),
    )

    assert second["credentials_version"] == 3  # no increment lost
    assert account(db, "synthetic.twice")[2] == 3
    assert len(audit_rows(db, "user.password_rotated")) == 2


def test_a_reactivation_after_a_deactivation_applies_in_lock_order(disposable_database, db):
    create_user("synthetic.toggled", "toggled@example.org", password())

    second = _second_change_behind_first(
        disposable_database,
        lambda conn: user_service.set_account_active(conn, "synthetic.toggled", active=False),
        lambda conn: user_service.set_account_active(conn, "synthetic.toggled", active=True),
    )

    assert (second["changed"], second["is_active"], second["credentials_version"]) == (
        True,
        True,
        3,
    )
    assert account(db, "synthetic.toggled")[1:3] == (True, 3)
    assert len(audit_rows(db, "user.deactivated")) == 1
    assert len(audit_rows(db, "user.reactivated")) == 1


def test_a_repeated_deactivation_queued_behind_the_first_is_a_truthful_no_op(
    disposable_database, db
):
    create_user("synthetic.repeat", "repeat@example.org", password())

    second = _second_change_behind_first(
        disposable_database,
        lambda conn: user_service.set_account_active(conn, "synthetic.repeat", active=False),
        lambda conn: user_service.set_account_active(conn, "synthetic.repeat", active=False),
    )

    assert second["changed"] is False
    assert account(db, "synthetic.repeat")[1:3] == (False, 2)
    assert len(audit_rows(db, "user.deactivated")) == 1  # no duplicate for the no-op


# --- overflow, inactive accounts and the audit API -------------------------------------


def test_overflow_leaves_the_account_and_its_audit_history_unchanged(disposable_database, db):
    create_user("synthetic.maxed", "maxed@example.org", password())
    db.execute(
        "UPDATE users SET credentials_version = 2147483647 WHERE username = %s",
        ("synthetic.maxed",),
    )
    before = account(db, "synthetic.maxed")

    with pytest.raises(psycopg.errors.NumericValueOutOfRange):
        with transaction(disposable_database) as conn:
            user_service.rotate_password(
                conn, "synthetic.maxed", user_service.hash_password_for_rotation(password())
            )
    with pytest.raises(psycopg.errors.NumericValueOutOfRange):
        with transaction(disposable_database) as conn:
            user_service.set_account_active(conn, "synthetic.maxed", active=False)

    assert account(db, "synthetic.maxed") == before
    assert audit_rows(db, "user.password_rotated") == []
    assert audit_rows(db, "user.deactivated") == []


def test_rotating_the_password_of_an_inactive_account_keeps_it_inactive(
    client, disposable_database, db
):
    secret, newer = password(), password()
    create_user("synthetic.dormant", "dormant@example.org", secret)
    with transaction(disposable_database) as conn:
        user_service.set_account_active(conn, "synthetic.dormant", active=False)
    with transaction(disposable_database) as conn:
        user_service.rotate_password(
            conn, "synthetic.dormant", user_service.hash_password_for_rotation(newer)
        )

    assert account(db, "synthetic.dormant")[1] is False
    assert authenticate_user("synthetic.dormant", newer) is None
    assert account(db, "synthetic.dormant")[2] == 3


def test_lifecycle_events_are_listed_by_the_audit_api_without_an_actor(disposable_database, db):
    create_user("synthetic.listed", "listed@example.org", password())
    with transaction(disposable_database) as conn:
        user_service.set_account_active(conn, "synthetic.listed", active=False)
    user_id = account(db, "synthetic.listed")[0]

    events = [
        item
        for item in audit_service.get_audit_logs(limit=100, offset=0)
        if item["action"] == "user.deactivated" and item["resource_id"] == str(user_id)
    ]

    assert len(events) == 1
    assert events[0]["user_id"] is None
    assert events[0]["resource_type"] == "user"
    assert events[0]["outcome"] == "success"
