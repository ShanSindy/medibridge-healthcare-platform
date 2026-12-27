"""
An interface credential submits its own interface's HL7 messages and reaches nothing else.
Synthetic data only.
"""

import logging

import pytest
from fastapi.testclient import TestClient

import hl7_sources
import identity_service
import interface_credentials
import main
import message_store
import token_service
import user_service
from identity_service import ConfigurationRefused
from tests.identity_helpers import account, message, rows, two_sources
from tests.pg_helpers import verified_connection
from tests.test_api_contract import CONTRACT, INTERFACE, PROBES, PUBLIC

PATIENTS = "SELECT count(*) FROM patients"
PATH = "/hl7/interface/adt"


@pytest.fixture
def users(disposable_database):
    return two_sources()


@pytest.fixture
def client():
    return TestClient(main.app, raise_server_exceptions=False)


def header(credential: str) -> dict:
    return {"Authorization": f"Interface {credential}", "Content-Type": "text/plain"}


def user_header(user: dict) -> dict:
    version = user_service.get_user_by_id(user["id"])["credentials_version"]
    token = token_service.create_access_token(user["id"], version)
    return {"Authorization": f"Bearer {token}", "Content-Type": "text/plain"}


def test_a_credential_submits_its_interface_and_learns_no_record_number(
    users, client, disposable_database, caplog
):
    credential = interface_credentials.issue("APP", "NORTH")
    caplog.set_level(logging.DEBUG)

    response = client.post(PATH, content=message(), headers=header(credential))

    assert response.json() == {"status": "created", "mrn": "1001"}
    assert rows(disposable_database, PATIENTS) == [(1,)]
    secret = credential.split(".")[1]
    assert secret not in caplog.text
    stored = rows(disposable_database, "SELECT secret_sha256 FROM hl7_interface_credentials")
    assert secret not in stored[0][0]
    assert secret not in str(interface_credentials.list_credentials())


def test_it_cannot_speak_for_another_interface(users, client, disposable_database):
    credential = interface_credentials.issue("APP", "NORTH")

    response = client.post(
        PATH, content=message(facility="SOUTH", authority="SOUTH"), headers=header(credential)
    )

    assert response.status_code == 403
    assert rows(disposable_database, PATIENTS) == [(0,)]


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/patients"),
        ("GET", "/patients/1"),
        ("GET", "/fhir/Patient"),
        ("GET", "/hl7/messages"),
        ("GET", "/hl7/inbound"),
        ("GET", "/identity/unscoped-identifiers"),
        ("POST", "/identity/identifiers/1/reconcile"),
        ("POST", "/hl7/adt"),
        ("GET", "/auth/me"),
    ],
)
def test_it_reaches_no_other_route(users, client, method, path):
    credential = interface_credentials.issue("APP", "NORTH")
    scheme_as_sent = client.request(method, path, headers=header(credential))
    as_bearer = client.request(method, path, headers={"Authorization": f"Bearer {credential}"})

    assert (scheme_as_sent.status_code, as_bearer.status_code) == (401, 401)


def test_a_user_token_does_not_open_the_interface_route(users, client, disposable_database):
    response = client.post(PATH, content=message(), headers=user_header(users[0]))

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Interface"
    assert rows(disposable_database, PATIENTS) == [(0,)]


def _expire(disposable_database):
    with verified_connection(disposable_database) as conn:
        conn.execute("UPDATE hl7_interface_credentials SET expires_at = now() - interval '1 s'")


def _deactivate_account(disposable_database):
    with verified_connection(disposable_database) as conn:
        conn.execute("UPDATE users SET is_active = FALSE WHERE username = 'north.feed'")


@pytest.mark.parametrize(
    "stop",
    [
        _expire,
        _deactivate_account,
        lambda _: identity_service.set_interface_active("APP", "NORTH", False),
        lambda _: interface_credentials.revoke(
            interface_credentials.list_credentials()[0]["key_id"]
        ),
    ],
    ids=["expired", "account-deactivated", "interface-deactivated", "revoked"],
)
def test_a_credential_stops_working(users, client, disposable_database, stop):
    credential = interface_credentials.issue("APP", "NORTH")
    stop(disposable_database)

    response = client.post(PATH, content=message(), headers=header(credential))

    assert response.status_code == 401
    assert rows(disposable_database, PATIENTS) == [(0,)]
    assert rows(disposable_database, "SELECT count(*) FROM hl7_inbound_messages") == [(0,)]


@pytest.mark.parametrize(
    "value",
    [
        "",
        "Interface",
        "Interface x.y",
        "Interface 0123456789abcdef.",
        "Interface 0123456789abcdef." + "a" * 43,
        "Interface 0123456789abcdef." + "é" * 43,
        "Basic dXNlcjpwYXNz",
    ],
)
def test_malformed_and_unknown_credentials_are_refused_alike(users, value):
    assert interface_credentials.authenticate(value) is None


def test_the_secret_of_one_key_does_not_work_with_another(users):
    first = interface_credentials.issue("APP", "NORTH")
    second = interface_credentials.issue("APP", "SOUTH")
    mixed = f"{second.split('.')[0]}.{first.split('.')[1]}"

    assert interface_credentials.authenticate(f"Interface {mixed}") is None
    assert interface_credentials.authenticate(f"Interface {first}") is not None


def _change_role(disposable_database):
    with verified_connection(disposable_database) as conn:
        conn.execute("UPDATE users SET role = 'viewer' WHERE username = 'north.feed'")


@pytest.mark.parametrize(
    "stop",
    [
        lambda _: interface_credentials.revoke(
            interface_credentials.list_credentials()[0]["key_id"]
        ),
        _expire,
        _deactivate_account,
        _change_role,
    ],
    ids=["revoked", "expired", "account-deactivated", "role-removed"],
)
def test_a_request_already_authenticated_is_refused_if_the_credential_stops(
    users, client, disposable_database, monkeypatch, stop
):
    credential = interface_credentials.issue("APP", "NORTH")
    receive = message_store.receive

    def stop_then_receive(*args):
        # After authentication, as while a slow body is still arriving.
        stop(disposable_database)
        return receive(*args)

    monkeypatch.setattr(message_store, "receive", stop_then_receive)

    response = client.post(PATH, content=message(), headers=header(credential))

    assert response.status_code == 403
    assert rows(disposable_database, PATIENTS) == [(0,)]


def test_a_removed_role_stops_the_credential_at_authentication(users, disposable_database):
    credential = interface_credentials.issue("APP", "NORTH")
    _change_role(disposable_database)

    assert interface_credentials.authenticate(f"Interface {credential}") is None


def test_every_other_protected_route_refuses_it(users, client):
    credential = interface_credentials.issue("APP", "NORTH")
    checked = 0
    for method, path, _, _, access, *_ in CONTRACT:
        if access in (PUBLIC, INTERFACE):
            continue
        url, kwargs, _ = PROBES[(method, path)]
        for scheme in ("Interface", "Bearer"):
            headers = {"Authorization": f"{scheme} {credential}"}
            response = client.request(
                method,
                url,
                headers=headers,
                **{name: value for name, value in kwargs.items() if name != "headers"},
            )
            assert response.status_code == 401, (method, path, scheme)
        checked += 1
    assert checked > 25


def test_rotation_keeps_at_most_two_usable(users):
    interface_credentials.issue("APP", "NORTH")
    interface_credentials.issue("APP", "NORTH")
    with pytest.raises(ConfigurationRefused, match="two are already usable"):
        interface_credentials.issue("APP", "NORTH")

    interface_credentials.revoke(interface_credentials.list_credentials()[0]["key_id"])

    interface_credentials.issue("APP", "NORTH")


def test_requiring_the_credential_refuses_the_account_token(users, client, disposable_database):
    north = users[0]
    with pytest.raises(ConfigurationRefused, match="locked out"):
        interface_credentials.require_credential("APP", "NORTH", True)
    credential = interface_credentials.issue("APP", "NORTH")
    interface_credentials.require_credential("APP", "NORTH", True)

    assert client.post("/hl7/adt", content=message(), headers=user_header(north)).status_code == 403
    assert client.post(PATH, content=message(), headers=header(credential)).status_code == 200

    interface_credentials.require_credential("APP", "NORTH", False)
    again = client.post("/hl7/adt", content=message(), headers=user_header(north))
    assert again.json()["status"] == "duplicate"


def test_an_account_with_two_interfaces_gets_no_credential(users):
    identity_service.add_interface(
        application="LAB",
        facility="NORTH",
        username="north.feed",
        namespace="north",
        assigning_authority="NORTH",
    )
    with pytest.raises(ConfigurationRefused, match="its own account"):
        interface_credentials.issue("APP", "NORTH")


def test_a_credentialed_account_takes_no_second_interface(users):
    interface_credentials.issue("APP", "NORTH")
    with pytest.raises(ConfigurationRefused, match="takes no other"):
        identity_service.add_interface(
            application="LAB",
            facility="NORTH",
            username="north.feed",
            namespace="north",
            assigning_authority="NORTH",
        )


@pytest.mark.parametrize(
    "call",
    [
        lambda: interface_credentials.issue("APP", "NORTH", 0),
        lambda: interface_credentials.issue("APP", "NORTH", 366),
        lambda: interface_credentials.issue("APP", "NOWHERE"),
        lambda: interface_credentials.revoke("0" * 16),
    ],
)
def test_refused_operator_requests(users, call):
    with pytest.raises(ConfigurationRefused):
        call()


def test_the_operator_commands(users, monkeypatch, capsys, disposable_database):
    account("lab.feed")
    database = disposable_database.name
    monkeypatch.setenv("DB_NAME", database)
    sender = ["--application", "APP", "--facility", "NORTH"]

    def run(*argv):
        code = hl7_sources.main(["--database", database, *argv])
        return code, capsys.readouterr().out

    code, out = run("issue-credential", *sender, "--days", "30")
    assert code == 0
    assert out.startswith("Authorization: Interface ")
    secret = out.strip().split(".")[1]
    key_id = interface_credentials.list_credentials()[0]["key_id"]
    assert run("require-credential", *sender)[0] == 0
    code, listing = run("list")
    assert key_id in listing
    assert secret not in listing
    assert run("allow-account-token", *sender)[0] == 0
    assert run("revoke-credential", "--key-id", key_id)[0] == 0
    assert rows(
        disposable_database,
        "SELECT action FROM audit_logs WHERE action LIKE 'identity.credential%%' ORDER BY id",
    ) == [
        ("identity.credential_issue",),
        ("identity.credential_require",),
        ("identity.credential_allow_account",),
        ("identity.credential_revoke",),
    ]
