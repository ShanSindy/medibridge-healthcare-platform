"""
Unexpected-error boundary (P5-M1A).

Exception text must not reach the server log: it can hold database DETAIL (key values) or
a chained cause. Every sentinel below is synthetic and exists only to prove absence.
Responses for handled errors are unchanged, and the generic 500 body stays as it was.

The real-server test runs Uvicorn in a child process on loopback, because TestClient does
not exercise Uvicorn's logging.
"""

import asyncio
import http.client
import os
import socket
import subprocess
import sys
import time
import traceback
from pathlib import Path

import psycopg
import pytest
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from psycopg import errors as pg_errors

import main
from database import get_connection
from models import ProviderCreate
from provider_service import create_provider

ROOT = Path(__file__).resolve().parents[1]
DETAIL_SENTINEL = "SYNTH-DETAIL-4471"
CHAIN_SENTINEL = "SYNTH-CHAIN-9302"
EMAIL_SENTINEL = "synthetic-sentinel-5521@example.org"
STREAM_SENTINEL = "SYNTH-STREAM-8813"
PATH_SENTINEL = "SYNTH-PATH-SEGMENT-7731"
QUERY_SENTINEL = "SYNTH-QUERY-FAMILY-5518"


def _psycopg_unique_violation() -> psycopg.Error:
    return pg_errors.UniqueViolation(
        'duplicate key value violates unique constraint "providers_email_key"\n'
        f"DETAIL:  Key (email)=({DETAIL_SENTINEL}@example.org) already exists."
    )


@pytest.fixture
def probes():
    """Test-only routes on the real app. The route list is restored afterwards."""
    saved = list(main.app.router.routes)

    def fail_generic():
        raise RuntimeError(CHAIN_SENTINEL)

    def fail_chained():
        try:
            raise ValueError(CHAIN_SENTINEL)
        except ValueError as cause:
            raise RuntimeError("unexpected failure") from cause

    def fail_psycopg():
        raise _psycopg_unique_violation()

    def fail_duplicate_provider():
        # The service path with no constraint mapping: PostgreSQL rejects the second row.
        for _ in range(2):
            create_provider(
                ProviderCreate(
                    first_name="Synthetic",
                    last_name="Sentinel",
                    specialty="Testing",
                    email=EMAIL_SENTINEL,
                )
            )

    def fail_item(item_id: str):
        raise RuntimeError(f"unexpected failure for {item_id}")

    async def stream_then_fail():
        async def body():
            yield b"partial"
            raise RuntimeError(STREAM_SENTINEL)

        return StreamingResponse(body())

    main.app.add_api_route("/__probe/generic", fail_generic, methods=["GET"])
    main.app.add_api_route("/__probe/chained", fail_chained, methods=["GET"])
    main.app.add_api_route("/__probe/psycopg", fail_psycopg, methods=["GET"])
    main.app.add_api_route("/__probe/duplicate-provider", fail_duplicate_provider, methods=["GET"])
    main.app.add_api_route("/__probe/stream", stream_then_fail, methods=["GET"])
    main.app.add_api_route("/__probe/items/{item_id}", fail_item, methods=["GET"])
    try:
        yield
    finally:
        main.app.router.routes[:] = saved


@pytest.fixture
def client(probes):
    return TestClient(main.app, raise_server_exceptions=False)


def _messages(caplog) -> str:
    return "\n".join(record.getMessage() for record in caplog.records)


def test_generic_error_returns_generic_500_and_logs_no_exception_text(client, caplog):
    with caplog.at_level("ERROR", logger="medibridge.errors"):
        response = client.get("/__probe/generic")

    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    text = _messages(caplog)
    assert CHAIN_SENTINEL not in text
    assert "category=unexpected_error sqlstate=- method=GET route=/__probe/generic" in text


def test_chained_cause_text_is_not_logged(client, caplog):
    with caplog.at_level("ERROR", logger="medibridge.errors"):
        response = client.get("/__probe/chained")

    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    assert CHAIN_SENTINEL not in _messages(caplog)


def test_psycopg_detail_is_not_logged_and_sqlstate_is_kept(client, caplog):
    with caplog.at_level("ERROR", logger="medibridge.errors"):
        response = client.get("/__probe/psycopg")

    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    text = _messages(caplog)
    assert DETAIL_SENTINEL not in text
    assert "category=database_error sqlstate=23505 method=GET route=/__probe/psycopg" in text


def test_database_generated_error_through_the_service_path(client, caplog):
    """A real PostgreSQL unique violation, raised by the service with no mapping."""
    try:
        with caplog.at_level("ERROR", logger="medibridge.errors"):
            response = client.get("/__probe/duplicate-provider")

        assert response.status_code == 500
        assert response.text == "Internal Server Error"
        text = _messages(caplog)
        assert "synthetic-sentinel-5521" not in text
        assert "category=database_error sqlstate=23505" in text

        # Recovery: the failed write did not poison later requests on the pooled engine.
        assert client.get("/fhir/metadata").status_code == 200
    finally:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM providers WHERE email = %s", (EMAIL_SENTINEL,))


def test_query_string_values_are_not_logged(client, caplog):
    with caplog.at_level("ERROR", logger="medibridge.errors"):
        response = client.get(f"/__probe/generic?family={QUERY_SENTINEL}")

    assert response.status_code == 500
    text = _messages(caplog)
    assert QUERY_SENTINEL not in text
    assert "route=/__probe/generic" in text


def test_stream_error_after_response_start_sends_one_start_and_no_500(probes, caplog):
    with caplog.at_level("ERROR", logger="medibridge.errors"):
        messages = _asgi_call("/__probe/stream")
    starts = [m for m in messages if m["type"] == "http.response.start"]

    assert len(starts) == 1
    assert starts[0]["status"] == 200
    assert not any(m.get("body") == b"Internal Server Error" for m in messages)
    text = _messages(caplog)
    assert STREAM_SENTINEL not in text
    assert "category=unexpected_error" in text
    assert "route=/__probe/stream" in text


def test_sqlalchemy_error_is_its_own_category():
    from sqlalchemy import exc as sa_exc

    assert main._classify(sa_exc.SQLAlchemyError("detail")) == ("sqlalchemy_error", "-")


def test_invalid_sqlstate_is_replaced_by_a_fixed_value():
    class OddStateError(psycopg.Error):
        sqlstate = "not a state"

    assert main._classify(OddStateError("detail")) == ("database_error", "-")


def test_unknown_method_is_labelled_other(caplog):
    async def inner(scope, receive, send):
        raise RuntimeError(CHAIN_SENTINEL)

    boundary = main.UnexpectedErrorBoundary(inner)
    scope = _scope("/__probe/generic", "BREW")
    with caplog.at_level("ERROR", logger="medibridge.errors"):
        asyncio.run(boundary(scope, _receive, _send_to([])))

    text = _messages(caplog)
    assert "method=OTHER" in text
    assert CHAIN_SENTINEL not in text


def test_frame_labels_use_fixed_fallbacks():
    hostile = traceback.FrameSummary("<external>", 7, "bad-name!")
    assert main._frame_label(hostile) == "<external>:7:?"
    plain = traceback.FrameSummary(str(main.PROJECT_ROOT / "main.py"), 9, "lifespan")
    assert main._frame_label(plain) == "main.py:9:lifespan"


def test_cancellation_is_not_swallowed():
    async def inner(scope, receive, send):
        raise asyncio.CancelledError()

    boundary = main.UnexpectedErrorBoundary(inner)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(boundary(_scope("/", "GET"), _receive, _send_to([])))


def test_log_names_the_route_template_not_the_concrete_path(client, caplog):
    with caplog.at_level("ERROR", logger="medibridge.errors"):
        response = client.get(f"/__probe/items/{PATH_SENTINEL}")

    assert response.status_code == 500
    text = _messages(caplog)
    assert PATH_SENTINEL not in text
    assert "route=/__probe/items/{item_id}" in text


def test_unmatched_route_has_a_fixed_label():
    assert main.route_template({}) == main.UNMATCHED_ROUTE
    assert main.route_template({"route": None}) == main.UNMATCHED_ROUTE


def test_real_server_output_contains_no_exception_text(tmp_path):
    """Uvicorn in a child process on loopback: the server output and the response are checked."""
    port = _free_port()
    output = tmp_path / "server-output.txt"
    child_code = (
        "import sys, psycopg, uvicorn, main\n"
        "from psycopg import errors\n"
        "@main.app.get('/__probe/psycopg')\n"
        "def probe():\n"
        "    raise errors.UniqueViolation("
        "'duplicate key value violates unique constraint \"providers_email_key\"\\n'"
        f"'DETAIL:  Key (email)=({DETAIL_SENTINEL}@example.org) already exists.')\n"
        "@main.app.get('/__probe/chained')\n"
        "def chained():\n"
        "    try:\n"
        f"        raise ValueError('{CHAIN_SENTINEL}')\n"
        "    except ValueError as cause:\n"
        "        raise RuntimeError('unexpected failure') from cause\n"
        "uvicorn.run(main.app, host='127.0.0.1', port=int(sys.argv[1]), log_level='info')\n"
    )
    with open(output, "w", encoding="utf-8") as handle:
        child = subprocess.Popen(  # noqa: S603 - fixed argv, loopback only
            [sys.executable, "-c", child_code, str(port)],
            cwd=str(ROOT),
            stdout=handle,
            stderr=subprocess.STDOUT,
            env=os.environ.copy(),
        )
        try:
            assert _wait_for_port(port), "uvicorn did not start"
            status, body = _get(port, "/__probe/psycopg")
            chained_status, chained_body = _get(port, "/__probe/chained")
            time.sleep(0.5)
        finally:
            child.terminate()
            try:
                child.wait(timeout=20)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=20)

    server_text = output.read_text(encoding="utf-8", errors="replace")
    assert (status, body) == (500, "Internal Server Error")
    assert (chained_status, chained_body) == (500, "Internal Server Error")
    assert DETAIL_SENTINEL not in server_text
    assert CHAIN_SENTINEL not in server_text
    assert "Exception in ASGI application" not in server_text
    assert "Traceback" not in server_text
    assert "category=database_error sqlstate=23505 method=GET route=/__probe/psycopg" in server_text


def _asgi_call(path: str) -> list[dict]:
    messages: list[dict] = []
    asyncio.run(main.app(_scope(path, "GET"), _receive_then_wait(), _send_to(messages)))
    return messages


def _scope(path: str, method: str) -> dict:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
        "client": ("testclient", 50000),
        "state": {},
    }


async def _receive():
    return {"type": "http.request", "body": b"", "more_body": False}


def _receive_then_wait():
    """Like a server: the request body once, then no disconnect while the client stays."""
    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()

    return receive


def _send_to(messages: list):
    async def send(message):
        messages.append(message)

    return send


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for_port(port: int, timeout: float = 60.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def _get(port: int, path: str) -> tuple[int, str]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, response.read().decode("utf-8", "replace")
    finally:
        connection.close()
