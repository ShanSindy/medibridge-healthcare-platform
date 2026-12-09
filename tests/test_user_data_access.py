"""
User data access (create_user in both modes, get_user_by_username, get_user_by_id) and the
authentication paths that use it, against this session's disposable database.

The contract tests have fixed expectations and were run against the previous
database.get_connection() implementation before the change: the returned dictionaries
(keys, order, value types), the persisted rows read back on an independent connection,
Argon2id hashes stored instead of passwords, exact-match username lookup, None for missing
users, native psycopg errors (type, SQLSTATE, constraint) for rejected inserts with
nothing persisted, the supplied-connection mode leaving its transaction to the caller,
authentication outcomes (valid, wrong password, inactive, missing), and two concurrent
creations of the same username (the second waits, then fails or succeeds with the first
writer's commit or rollback). The remaining tests cover what the move adds: standalone
creation in one managed read-write transaction and lookups in read-only ones, password
hashing and verification outside any database transaction, rollback and pool recovery,
the native error raised from the SQLAlchemy wrapper, lock timeouts, and database
failures reported as server errors, never as invalid credentials.
"""

import secrets
import threading
from contextlib import contextmanager
from datetime import datetime

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import errors
from psycopg.pq import TransactionStatus
from sqlalchemy import exc as sa_exc

import auth_service
import db_engine
import main
import user_service
from auth_service import authenticate_user
from tests.pg_helpers import verified_connection, verified_engine, wait_until
from token_service import create_access_token
from user_service import create_user, get_user_by_id, get_user_by_username

CREATED_KEYS = ["id", "username", "email", "role", "is_active", "created_at"]
BY_USERNAME_KEYS = [
    "id",
    "username",
    "email",
    "password_hash",
    "role",
    "is_active",
    "created_at",
    "credentials_version",
]
AUTHENTICATED_KEYS = ["id", "username", "email", "role", "is_active"]
# authenticate_user: the public fields plus the version, which login turns into the token.
SIGNED_IN_KEYS = [*AUTHENTICATED_KEYS, "credentials_version"]
# get_user_by_id: the public account fields plus the version used for token validation.
BY_ID_KEYS = [*CREATED_KEYS, "credentials_version"]
UNAUTHORIZED = {"detail": "Invalid or missing authentication credentials"}
BAD_LOGIN = {"detail": "Incorrect username or password"}


def password() -> str:
    return "Synthetic-" + secrets.token_urlsafe(18)


# --- fixtures and helpers ----------------------------------------------------------------


@pytest.fixture
def direct(disposable_database):
    with verified_connection(disposable_database) as conn:
        yield conn


@contextmanager
def _engine(disposable_database, monkeypatch, *, statement="2", lock="1", pool_timeout="5"):
    with verified_engine(
        disposable_database,
        DB_POOL_SIZE="1",
        DB_POOL_MAX_OVERFLOW="0",
        DB_POOL_TIMEOUT_SECONDS=pool_timeout,
        DB_STATEMENT_TIMEOUT_SECONDS=statement,
        DB_LOCK_TIMEOUT_SECONDS=lock,
    ) as test_engine:
        monkeypatch.setattr(db_engine, "_engine", test_engine)
        yield test_engine


@pytest.fixture
def engine(disposable_database, monkeypatch):
    """The process engine, replaced by a one-connection one with 2 s / 1 s / 1 s timeouts."""
    with _engine(disposable_database, monkeypatch, pool_timeout="1") as test_engine:
        yield test_engine


@pytest.fixture
def waiting_engine(disposable_database, monkeypatch):
    with _engine(disposable_database, monkeypatch, statement="30", lock="20") as test_engine:
        yield test_engine


@pytest.fixture
def client():
    return TestClient(main.app, raise_server_exceptions=False)


def stored(direct, user_id):
    row = direct.execute(
        "SELECT id, username, email, password_hash, role, is_active, created_at, "
        "credentials_version "
        "FROM users WHERE id = %s",
        (user_id,),
    ).fetchone()
    return None if row is None else dict(zip(BY_USERNAME_KEYS, row, strict=True))


def user_count(direct):
    return direct.execute("SELECT count(*) FROM users").fetchone()[0]


def caller_connection(disposable_database):
    conn = psycopg.connect(**disposable_database.config.connect_kwargs(disposable_database.name))
    conn.execute("SELECT 1")  # the caller's transaction is already open
    return conn


def login(client, username, secret):
    return client.post("/auth/login", data={"username": username, "password": secret})


# --- contract: create_user, standalone ------------------------------------------------------


def test_standalone_create_returns_the_stored_account_without_the_hash(direct):
    secret = password()
    created = create_user("synthetic.ada", "ada@example.org", secret, "clinician")

    assert type(created) is dict
    assert list(created) == CREATED_KEYS
    assert type(created["id"]) is int
    assert (created["username"], created["email"], created["role"]) == (
        "synthetic.ada",
        "ada@example.org",
        "clinician",
    )
    assert created["is_active"] is True
    assert isinstance(created["created_at"], datetime)
    assert created["created_at"].tzinfo is not None
    row = stored(direct, created["id"])
    assert {k: row[k] for k in CREATED_KEYS} == created
    assert row["password_hash"].startswith("$argon2id$")
    assert secret not in row["password_hash"]


def test_standalone_create_defaults_to_the_viewer_role(direct):
    assert create_user("synthetic.default", "default@example.org", password())["role"] == "viewer"


@pytest.mark.parametrize(
    ("username", "email", "constraint"),
    [
        ("synthetic.taken", "other@example.org", "users_username_key"),
        ("synthetic.other", "taken@example.org", "users_email_key"),
    ],
    ids=["username", "email"],
)
def test_standalone_duplicates_raise_the_native_error_and_persist_nothing(
    direct, username, email, constraint
):
    original = create_user("synthetic.taken", "taken@example.org", password())
    before = stored(direct, original["id"])
    secret = password()

    with pytest.raises(errors.UniqueViolation) as caught:
        create_user(username, email, secret)

    assert caught.value.sqlstate == "23505"
    assert caught.value.diag.constraint_name == constraint
    assert secret not in str(caught.value)
    assert user_count(direct) == 1
    assert stored(direct, original["id"]) == before


def test_standalone_unknown_role_raises_the_native_check_violation(direct):
    with pytest.raises(errors.CheckViolation) as caught:
        create_user("synthetic.root", "root@example.org", password(), "superadmin")

    assert caught.value.diag.constraint_name == "users_valid_role"
    assert user_count(direct) == 0


# --- contract: create_user with a caller-owned connection ---------------------------------


def test_supplied_mode_leaves_commit_and_rollback_to_the_caller(disposable_database, direct):
    conn = caller_connection(disposable_database)
    try:
        create_user("synthetic.rolled", "rolled@example.org", password(), conn=conn)
        assert user_count(direct) == 0  # nothing committed by create_user
        assert conn.info.transaction_status == TransactionStatus.INTRANS
        conn.rollback()
        assert user_count(direct) == 0
        created = create_user("synthetic.kept", "kept@example.org", password(), "admin", conn=conn)
        assert list(created) == CREATED_KEYS
        conn.commit()
        assert not conn.closed  # still the caller's connection
    finally:
        conn.close()
    assert [r[0] for r in direct.execute("SELECT username FROM users").fetchall()] == [
        "synthetic.kept"
    ]


def test_supplied_mode_duplicates_raise_the_native_error_and_leave_the_transaction_failed(
    disposable_database, direct
):
    create_user("synthetic.taken", "taken@example.org", password())
    conn = caller_connection(disposable_database)
    try:
        with pytest.raises(errors.UniqueViolation) as caught:
            create_user("synthetic.taken", "fresh@example.org", password(), conn=conn)
        assert caught.value.diag.constraint_name == "users_username_key"
        assert conn.info.transaction_status == TransactionStatus.INERROR  # not rolled back here
        assert not conn.closed
        conn.rollback()
    finally:
        conn.close()
    assert user_count(direct) == 1


def test_supplied_mode_never_uses_the_shared_engine(disposable_database, direct, monkeypatch):
    def forbidden():
        raise AssertionError("the supplied-connection mode must not touch the shared engine")

    monkeypatch.setattr(db_engine, "get_engine", forbidden)
    conn = caller_connection(disposable_database)
    try:
        create_user("synthetic.cli", "cli@example.org", password(), conn=conn)
        conn.commit()
    finally:
        conn.close()
    assert user_count(direct) == 1


# --- contract: lookups and authentication ---------------------------------------------------


def test_lookup_by_username_returns_the_hash_for_verification_only(direct):
    created = create_user("synthetic.bo", "bo@example.org", password(), "scheduler")

    found = get_user_by_username("synthetic.bo")

    assert type(found) is dict
    assert list(found) == BY_USERNAME_KEYS
    assert found == stored(direct, created["id"])
    assert get_user_by_username("SYNTHETIC.BO") is None  # exact match, as before
    assert get_user_by_username("synthetic.nobody") is None


def test_lookup_by_id_never_includes_the_hash(direct):
    created = create_user("synthetic.cy", "cy@example.org", password())

    found = get_user_by_id(created["id"])

    assert type(found) is dict
    assert list(found) == BY_ID_KEYS
    assert "password_hash" not in found
    assert found == {**created, "credentials_version": 1}
    assert get_user_by_id(created["id"] + 1000) is None


def test_authentication_outcomes(direct):
    secret = password()
    active = create_user("synthetic.active", "active@example.org", secret, "clinician")
    inactive = create_user("synthetic.inactive", "inactive@example.org", secret)
    direct.execute("UPDATE users SET is_active = false WHERE id = %s", (inactive["id"],))

    signed_in = authenticate_user("synthetic.active", secret)

    assert list(signed_in) == SIGNED_IN_KEYS
    assert signed_in == {**{k: active[k] for k in AUTHENTICATED_KEYS}, "credentials_version": 1}
    assert authenticate_user("synthetic.active", "wrong-" + secret) is None
    assert authenticate_user("synthetic.inactive", secret) is None
    assert authenticate_user("synthetic.nobody", secret) is None


def test_rest_login_and_current_user_keep_their_responses(client, direct):
    secret = password()
    user = create_user("synthetic.rest", "rest@example.org", secret, "admin")

    ok = login(client, "synthetic.rest", secret)
    assert ok.status_code == 200
    assert set(ok.json()) == {"access_token", "token_type", "expires_in"}
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {ok.json()['access_token']}"})
    assert me.status_code == 200
    assert me.json() == {k: user[k] for k in AUTHENTICATED_KEYS}
    assert "password" not in me.text
    assert "argon2" not in me.text

    bad = login(client, "synthetic.rest", "wrong-" + secret)
    assert (bad.status_code, bad.json()) == (401, BAD_LOGIN)
    direct.execute("UPDATE users SET is_active = false WHERE id = %s", (user["id"],))
    stale = client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {create_access_token(user['id'], 1)}"},
    )
    assert (stale.status_code, stale.json()) == (401, UNAUTHORIZED)


# --- contract: concurrent creation of the same username -------------------------------------


@contextmanager
def holding(disposable_database, sql, params=()):
    with verified_connection(disposable_database) as holder:
        holder.autocommit = False
        holder.execute("SET idle_in_transaction_session_timeout = '20s'")  # server-side bound
        holder.execute(sql, params)
        yield holder


def blocked_by(direct, holder) -> bool:
    count = direct.execute(
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND %s = ANY(pg_blocking_pids(pid))",
        (holder.info.backend_pid,),
    ).fetchone()[0]
    return count > 0


def in_background(call):
    outcome = {}

    def run():
        try:
            outcome["value"] = call()
        except BaseException as exc:  # reported by the test
            outcome["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, outcome


HOLD_USER = (
    "INSERT INTO users (username, email, password_hash) VALUES ('synthetic.race', %s, 'not-a-hash')"
)


@pytest.mark.parametrize("holder_ends", ["commit", "rollback"])
def test_a_concurrent_creation_of_the_same_username_waits_for_the_first_writer(
    disposable_database, waiting_engine, direct, holder_ends
):
    thread = None
    try:
        with holding(disposable_database, HOLD_USER, ("held@example.org",)) as holder:
            thread, outcome = in_background(
                lambda: create_user("synthetic.race", "racer@example.org", password())
            )
            assert wait_until(lambda: blocked_by(direct, holder))
            getattr(holder, holder_ends)()
    finally:
        if thread is not None:  # closing the holder released its lock in any case
            thread.join(timeout=60)
    assert not thread.is_alive(), "the worker did not finish"

    emails = [r[0] for r in direct.execute("SELECT email FROM users").fetchall()]
    if holder_ends == "commit":
        assert isinstance(outcome.get("error"), errors.UniqueViolation)
        assert outcome["error"].diag.constraint_name == "users_username_key"
        assert emails == ["held@example.org"]
    else:
        assert "error" not in outcome, outcome.get("error")
        assert outcome["value"]["username"] == "synthetic.race"
        assert emails == ["racer@example.org"]


# --- the move: managed transactions ---------------------------------------------------------


def observe(monkeypatch, name, then=None):
    """Wraps user_service.<name> (a db_engine context manager) to record each transaction."""
    real = getattr(user_service, name)
    seen = []

    @contextmanager
    def observed():
        with real() as conn:
            seen.append(
                tuple(
                    conn.exec_driver_sql(f"SHOW {setting}").scalar_one()
                    for setting in ("transaction_read_only", "statement_timeout", "lock_timeout")
                )
            )
            observe.open = True
            try:
                yield conn
                if then is not None:
                    then()
            finally:
                observe.open = False

    monkeypatch.setattr(user_service, name, observed)
    return seen


observe.open = False


def test_standalone_create_is_one_managed_read_write_transaction(monkeypatch, engine, direct):
    seen = observe(monkeypatch, "write_transaction")

    create_user("synthetic.managed", "managed@example.org", password())

    assert seen == [("off", "2s", "1s")]
    assert engine.pool.checkedout() == 0


def test_lookups_are_managed_read_only_transactions(monkeypatch, engine, direct):
    created = create_user("synthetic.reader", "reader@example.org", password())
    seen = observe(monkeypatch, "read_only_connection")

    get_user_by_username("synthetic.reader")
    get_user_by_id(created["id"])
    get_user_by_id(999_999)

    assert seen == [("on", "2s", "1s")] * 3
    assert engine.pool.checkedout() == 0


def test_hashing_and_verification_run_outside_any_database_transaction(monkeypatch, engine, direct):
    observe(monkeypatch, "write_transaction")
    observe(monkeypatch, "read_only_connection")
    calls = []
    real_hash, real_verify = user_service.hash_password, auth_service.verify_password

    def checked_hash(secret):
        calls.append(("hash", observe.open, engine.pool.checkedout()))
        return real_hash(secret)

    def checked_verify(secret, hashed):
        calls.append(("verify", observe.open, engine.pool.checkedout()))
        return real_verify(secret, hashed)

    monkeypatch.setattr(user_service, "hash_password", checked_hash)
    monkeypatch.setattr(auth_service, "verify_password", checked_verify)
    secret = password()
    create_user("synthetic.timing", "timing@example.org", secret)
    authenticate_user("synthetic.timing", secret)
    authenticate_user("synthetic.missing", secret)  # the dummy verification too

    assert calls == [("hash", False, 0), ("verify", False, 0), ("verify", False, 0)]


def test_a_failure_inside_the_block_rolls_the_creation_back(monkeypatch, engine, direct):
    def fail():
        raise RuntimeError("synthetic failure after the insert, inside its transaction")

    observe(monkeypatch, "write_transaction", then=fail)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        create_user("synthetic.undone", "undone@example.org", password())

    assert user_count(direct) == 0
    assert engine.pool.checkedout() == 0


def test_the_shared_path_raises_only_the_native_error_and_the_pool_recovers(
    monkeypatch, engine, direct
):
    create_user("synthetic.taken", "taken@example.org", password())
    seen = observe(monkeypatch, "write_transaction")
    secret = password()

    with pytest.raises(errors.UniqueViolation) as caught:
        create_user("synthetic.taken", "other@example.org", secret)

    assert seen == [("off", "2s", "1s")]  # raised through the shared write transaction
    native = caught.value
    # As before: the native error alone. The discarded wrapper is only the suppressed
    # context, with its link back cut, so there is no cause chain and no cycle.
    assert native.__cause__ is None
    assert native.__suppress_context__ is True
    wrapper = native.__context__
    assert isinstance(wrapper, sa_exc.IntegrityError)
    assert wrapper.__cause__ is None
    assert secret not in str(native)
    assert "$argon2" not in str(native)  # a unique violation's detail names only the key
    assert engine.pool.checkedout() == 0
    assert (
        create_user("synthetic.next", "next@example.org", password())["username"]
        == "synthetic.next"
    )


def test_a_creation_waiting_too_long_for_a_lock_fails_and_persists_nothing(
    disposable_database, engine, direct
):
    with holding(disposable_database, HOLD_USER, ("held@example.org",)) as holder:
        with pytest.raises(errors.LockNotAvailable) as caught:
            create_user("synthetic.race", "racer@example.org", password())
        holder.rollback()

    assert caught.value.sqlstate == "55P03"
    assert user_count(direct) == 0
    assert engine.pool.checkedout() == 0
    assert (
        create_user("synthetic.after", "after@example.org", password())["username"]
        == "synthetic.after"
    )


@pytest.mark.parametrize("cause", ["lock-timeout", "pool-exhausted"])
def test_database_failures_are_server_errors_never_invalid_credentials(
    disposable_database, engine, client, direct, cause
):
    secret = password()
    user = create_user("synthetic.avail", "avail@example.org", secret)
    token = create_access_token(user["id"], 1)

    @contextmanager
    def unavailable():
        if cause == "lock-timeout":
            with holding(
                disposable_database, "LOCK TABLE users IN ACCESS EXCLUSIVE MODE"
            ) as holder:
                yield
                holder.rollback()
        else:
            with engine.connect():  # the only pooled connection is taken; the wait is 1 s
                yield

    with unavailable():
        signin = login(client, "synthetic.avail", secret)
        me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})

    for response in (signin, me):
        if cause == "pool-exhausted":  # a retryable 503; a lock timeout stays a plain 500
            assert response.status_code == 503
            assert response.headers["retry-after"] == "5"
            assert response.json() == {"detail": "Service temporarily unavailable"}
        else:
            assert (response.status_code, response.text) == (500, "Internal Server Error")
    assert login(client, "synthetic.avail", secret).status_code == 200  # recovered
