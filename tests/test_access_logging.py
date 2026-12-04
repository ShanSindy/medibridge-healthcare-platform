"""
Sanitized access logging (P5-M1B).

Uvicorn's access records carry the raw request target (path and query) and the client
address. They are dropped, and `medibridge.access` writes one fixed line per HTTP request
instead. The real-server tests run the documented `uvicorn main:app` command and a
reloading run on loopback, because TestClient does not exercise Uvicorn logging.

Every sentinel is synthetic and exists only to prove absence. Output is checked for
presence and absence; it is never printed.
"""

import asyncio
import http.client
import logging
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.testclient import TestClient
from starlette.background import BackgroundTask

import main

ROOT = Path(__file__).resolve().parents[1]
QUERY_SENTINEL = "SYNTH-QUERY-FAMILY-5518"
PATH_SENTINEL = "SYNTH-PATH-SEGMENT-7731"
RAW_SENTINEL = "SYNTH-RAW-ROUTE-6604"
STREAM_SENTINEL = "SYNTH-STREAM-PROBE-3390"
BG_SENTINEL = "SYNTH-BACKGROUND-2281"


@contextmanager
def access_lines():
    lines: list[str] = []

    class Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(record.getMessage())

    handler = Collect()
    main.ACCESS_LOGGER.addHandler(handler)
    try:
        yield lines
    finally:
        main.ACCESS_LOGGER.removeHandler(handler)


@pytest.fixture
def probes():
    saved = list(main.app.router.routes)

    def fail_item(item_id: str):
        raise RuntimeError(PATH_SENTINEL)

    def fail_generic():
        raise RuntimeError(RAW_SENTINEL)

    async def stream_then_fail():
        async def body():
            yield b"first-chunk"
            raise RuntimeError(STREAM_SENTINEL)

        return StreamingResponse(body())

    def background_fail():
        def task():
            raise RuntimeError(BG_SENTINEL)

        return JSONResponse({"ok": True}, background=BackgroundTask(task))

    def pathological():
        raise HTTPException(status_code=418, detail="teapot")

    main.app.add_api_route("/__probe/items/{item_id}", fail_item, methods=["GET"])
    main.app.add_api_route("/__probe/generic", fail_generic, methods=["GET"])
    main.app.add_api_route("/__probe/stream", stream_then_fail, methods=["GET"])
    main.app.add_api_route("/__probe/background", background_fail, methods=["GET"])
    main.app.add_api_route("/__probe/teapot", pathological, methods=["GET"])
    try:
        yield
    finally:
        main.app.router.routes[:] = saved


def test_uvicorn_access_records_are_dropped_by_the_filter():
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "%s", ("x",), None)
    filters = logging.getLogger("uvicorn.access").filters
    assert any(
        not f.filter(record) for f in filters if isinstance(f, main._DropUvicornAccessRecords)
    )


def test_access_configuration_is_idempotent():
    main._configure_access_logging()
    main._configure_access_logging()
    drops = [
        f
        for f in logging.getLogger("uvicorn.access").filters
        if isinstance(f, main._DropUvicornAccessRecords)
    ]
    assert len(drops) == 1
    ours = [h for h in main.ACCESS_LOGGER.handlers if h.name == main.ACCESS_HANDLER_NAME]
    assert len(ours) == 1
    assert main.ACCESS_LOGGER.propagate is False


def test_completed_request_logs_one_template_line_and_no_query(probes):
    client = TestClient(main.app, raise_server_exceptions=False)
    with access_lines() as lines:
        response = client.get(f"/fhir/metadata?family={QUERY_SENTINEL}")

    assert response.status_code == 200
    assert len(lines) == 1
    assert (
        "method=GET route=/fhir/metadata status=200 outcome=completed response_complete=yes"
        in lines[0]
    )
    assert QUERY_SENTINEL not in "\n".join(lines)


def test_unmatched_route_uses_the_fixed_label(probes):
    client = TestClient(main.app, raise_server_exceptions=False)
    with access_lines() as lines:
        response = client.get(f"/no/such/{RAW_SENTINEL}")

    assert response.status_code == 404
    assert "route=<unmatched> status=404 outcome=completed" in lines[0]
    assert RAW_SENTINEL not in "\n".join(lines)


def test_templated_path_logs_the_template_not_the_value(probes):
    client = TestClient(main.app, raise_server_exceptions=False)
    with access_lines() as lines:
        client.get(f"/__probe/items/{PATH_SENTINEL}")

    text = "\n".join(lines)
    assert "route=/__probe/items/{item_id}" in text
    assert PATH_SENTINEL not in text


def test_unexpected_error_is_one_error_outcome_and_still_logged(probes, caplog):
    client = TestClient(main.app, raise_server_exceptions=False)
    with access_lines() as lines, caplog.at_level("ERROR", logger="medibridge.errors"):
        response = client.get("/__probe/generic")

    assert response.status_code == 500
    assert len(lines) == 1
    assert "status=500 outcome=error response_complete=yes" in lines[0]
    assert RAW_SENTINEL not in "\n".join(lines)
    assert "category=unexpected_error" in "\n".join(r.getMessage() for r in caplog.records)


def test_http_exception_is_a_completed_outcome(probes):
    client = TestClient(main.app, raise_server_exceptions=False)
    with access_lines() as lines:
        response = client.get("/__probe/teapot")

    assert response.status_code == 418
    assert "status=418 outcome=completed response_complete=yes" in lines[0]


def test_background_failure_after_completion_is_an_error_with_complete_response(probes):
    client = TestClient(main.app, raise_server_exceptions=False)
    with access_lines() as lines:
        response = client.get("/__probe/background")

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert "status=200 outcome=error response_complete=yes" in lines[0]
    assert BG_SENTINEL not in "\n".join(lines)


def _asgi(path: str, sink_messages: list, app=None):
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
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

    async def receive():
        if not hasattr(receive, "done"):
            receive.done = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()

    async def send(message):
        sink_messages.append(message)

    asyncio.run((app or main.app)(scope, receive, send))


def test_stream_interrupted_after_start_is_not_a_completed_outcome(probes):
    messages: list = []
    with access_lines() as lines:
        _asgi("/__probe/stream", messages)

    starts = [m for m in messages if m["type"] == "http.response.start"]
    assert len(starts) == 1
    assert "status=200 outcome=error response_complete=no" in lines[0]
    assert STREAM_SENTINEL not in "\n".join(lines)


def test_cancellation_is_logged_as_cancelled_and_propagates():
    async def inner(scope, receive, send):
        raise asyncio.CancelledError()

    boundary = main.UnexpectedErrorBoundary(inner)
    messages: list = []
    with access_lines() as lines:
        with pytest.raises(asyncio.CancelledError):
            _asgi_direct(boundary, messages)

    assert "outcome=cancelled" in lines[0]


def _asgi_direct(app, messages):
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "raw_path": b"/",
        "root_path": "",
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
        "client": ("testclient", 50000),
        "state": {},
        "http_version": "1.1",
        "asgi": {"version": "3.0"},
    }

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    asyncio.run(app(scope, receive, send))


def test_non_http_scope_passes_through_without_access_event():
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])

    boundary = main.UnexpectedErrorBoundary(inner)

    async def run():
        await boundary({"type": "lifespan"}, None, None)

    with access_lines() as lines:
        asyncio.run(run())

    assert seen == ["lifespan"]
    assert lines == []


# --- real server ------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for_port(port: int, timeout: float = 90.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def _request(port: int, method: str, target: str) -> int:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        connection.request(method, target)
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def _raw_get(port: int, target: str) -> bytes:
    sock = socket.create_connection(("127.0.0.1", port), timeout=15)
    sock.sendall(f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode())
    data = b""
    try:
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
    finally:
        sock.close()
    return data


def _stop(child: subprocess.Popen) -> None:
    child.terminate()
    try:
        child.wait(timeout=30)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=30)


def test_documented_launch_suppresses_uvicorn_access_and_logs_templates(tmp_path):
    """The documented command, `uvicorn main:app`, on loopback."""
    port = _free_port()
    output = tmp_path / "documented-launch.txt"
    with open(output, "w", encoding="utf-8") as handle:
        child = subprocess.Popen(  # noqa: S603 - fixed argv, loopback only
            [
                sys.executable,
                "-m",
                "uvicorn",
                "main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=str(ROOT),
            stdout=handle,
            stderr=subprocess.STDOUT,
            env=os.environ.copy(),
        )
        try:
            assert _wait_for_port(port), "uvicorn did not start"
            statuses = {
                "metadata": _request(port, "GET", f"/fhir/metadata?family={QUERY_SENTINEL}"),
                "patient_query": _request(port, "GET", f"/fhir/Patient?family={QUERY_SENTINEL}"),
                "patient_path": _request(port, "GET", f"/fhir/Patient/{PATH_SENTINEL}"),
                "encoded_path": _request(port, "GET", "/fhir/%53YN%2DPATH%2D7731?x=1"),
                "unmatched": _request(port, "GET", f"/{RAW_SENTINEL}"),
            }
            time.sleep(0.5)
        finally:
            _stop(child)

    text = output.read_text(encoding="utf-8", errors="replace")
    assert statuses["metadata"] == 200
    assert statuses["patient_query"] == 401
    assert statuses["unmatched"] == 404
    for sentinel in (QUERY_SENTINEL, PATH_SENTINEL, RAW_SENTINEL, "SYN%2DPATH%2D7731", "%53YN"):
        assert sentinel not in text
    assert 'HTTP/1.1"' not in text  # no Uvicorn access record
    assert "access method=GET route=/fhir/metadata status=200 outcome=completed" in text
    assert "route=/fhir/Patient status=401" in text
    assert "route=/fhir/Patient/{patient_id}" in text
    assert "route=<unmatched> status=404" in text
    assert text.count("access method=") == len(statuses)
    assert "Uvicorn running on" in text  # operational startup messages are kept


def _launcher(port: int) -> list[str]:
    code = (
        "import sys, uvicorn, main\n"
        "from fastapi.responses import StreamingResponse, JSONResponse\n"
        "from starlette.background import BackgroundTask\n"
        "async def stream_fail():\n"
        "    async def body():\n"
        "        yield b'first-chunk'\n"
        f"        raise RuntimeError('{STREAM_SENTINEL}')\n"
        "    return StreamingResponse(body())\n"
        "def bg_fail():\n"
        "    def task():\n"
        f"        raise RuntimeError('{BG_SENTINEL}')\n"
        "    return JSONResponse({'ok': True}, background=BackgroundTask(task))\n"
        "main.app.add_api_route('/__probe/stream', stream_fail, methods=['GET'])\n"
        "main.app.add_api_route('/__probe/background', bg_fail, methods=['GET'])\n"
        f"uvicorn.run(main.app, host='127.0.0.1', port={port}, log_level='info')\n"
    )
    return [sys.executable, "-c", code]


def test_real_server_stream_and_background_outcomes(tmp_path):
    port = _free_port()
    output = tmp_path / "probe-output.txt"
    with open(output, "w", encoding="utf-8") as handle:
        child = subprocess.Popen(  # noqa: S603 - fixed argv, loopback only
            _launcher(port),
            cwd=str(ROOT),
            stdout=handle,
            stderr=subprocess.STDOUT,
            env=os.environ.copy(),
        )
        try:
            assert _wait_for_port(port), "uvicorn did not start"
            stream = _raw_get(port, "/__probe/stream")
            background = _raw_get(port, "/__probe/background")
            time.sleep(0.5)
        finally:
            _stop(child)

    text = output.read_text(encoding="utf-8", errors="replace")
    stream_head, _, stream_body = stream.partition(b"\r\n\r\n")
    assert stream_head.startswith(b"HTTP/1.1 200")
    assert b"first-chunk" in stream_body
    assert not stream_body.rstrip().endswith(b"0")  # no terminating chunk: incomplete
    assert b'"ok"' in background
    assert "route=/__probe/stream status=200 outcome=error response_complete=no" in text
    assert "route=/__probe/background status=200 outcome=error response_complete=yes" in text
    assert "ASGI callable returned without completing response" in text
    assert STREAM_SENTINEL not in text
    assert BG_SENTINEL not in text


def test_real_server_reload_run_still_suppresses_uvicorn_access(tmp_path):
    """The reloading launch configures logging and imports the app in its worker."""
    port = _free_port()
    output = tmp_path / "reload-output.txt"
    with open(output, "w", encoding="utf-8") as handle:
        child = subprocess.Popen(  # noqa: S603 - fixed argv, loopback only
            [
                sys.executable,
                "-m",
                "uvicorn",
                "main:app",
                "--reload",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=str(ROOT),
            stdout=handle,
            stderr=subprocess.STDOUT,
            env=os.environ.copy(),
        )
        try:
            assert _wait_for_port(port), "reloading uvicorn did not start"
            status = _request(port, "GET", f"/fhir/metadata?family={QUERY_SENTINEL}")
            time.sleep(0.5)
        finally:
            _stop(child)

    text = output.read_text(encoding="utf-8", errors="replace")
    assert status == 200
    assert QUERY_SENTINEL not in text
    assert 'HTTP/1.1"' not in text
    assert "route=/fhir/metadata status=200 outcome=completed" in text
    assert "Started reloader process" in text
