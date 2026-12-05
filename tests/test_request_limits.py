"""Request body limits: actual-byte counting, declared-length refusal and a single 413."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

import main
from request_limits import (
    DEFAULT_BODY_LIMIT,
    RequestBodyLimitMiddleware,
    body_limit,
)

LOGIN_LIMIT = 16 * 1024
HL7_LIMIT = 1024 * 1024


def _drive(app, *, method="POST", path="/upload", headers=(), chunks=(), disconnect=False):
    """Run the ASGI app with scripted request chunks and return (messages, handler_calls)."""
    sent: list[dict] = []
    queue = [{"type": "http.request", "body": chunk, "more_body": True} for chunk in chunks]
    if queue:
        queue[-1]["more_body"] = False
    else:
        queue.append({"type": "http.request", "body": b"", "more_body": False})
    if disconnect:
        queue = [{"type": "http.disconnect"}]

    async def receive():
        if queue:
            return queue.pop(0)
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": list(headers),
        "query_string": b"",
        "root_path": "",
        "scheme": "http",
        "server": ("testserver", 80),
        "client": ("testclient", 1),
        "http_version": "1.1",
    }
    asyncio.run(app(scope, receive, send))
    return sent


def _starts(sent):
    return [m for m in sent if m["type"] == "http.response.start"]


def _body(sent):
    return b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


def _echo_app():
    calls = []

    async def echo(request: Request):
        body = await request.body()
        calls.append(len(body))
        return PlainTextResponse(str(len(body)))

    app = Starlette(
        routes=[
            Route("/upload", echo, methods=["POST"]),
            Route("/auth/login", echo, methods=["POST"]),
        ]
    )
    return RequestBodyLimitMiddleware(app), calls


def test_limits_per_route_and_default():
    assert body_limit("POST", "/auth/login") == LOGIN_LIMIT
    assert body_limit("post", "/auth/login") == LOGIN_LIMIT
    assert body_limit("POST", "/hl7/adt") == HL7_LIMIT
    assert body_limit("POST", "/patients") == DEFAULT_BODY_LIMIT
    assert body_limit("GET", "/auth/login") == DEFAULT_BODY_LIMIT


def test_declared_length_at_limit_is_forwarded_and_read():
    app, calls = _echo_app()
    sent = _drive(
        app,
        headers=[(b"content-length", str(DEFAULT_BODY_LIMIT).encode())],
        chunks=[b"a" * DEFAULT_BODY_LIMIT],
    )
    assert _starts(sent)[0]["status"] == 200
    assert calls == [DEFAULT_BODY_LIMIT]


def test_declared_length_above_limit_is_refused_before_the_app_runs():
    app, calls = _echo_app()
    sent = _drive(
        app,
        headers=[(b"content-length", str(DEFAULT_BODY_LIMIT + 1).encode())],
        chunks=[b"a" * (DEFAULT_BODY_LIMIT + 1)],
    )
    assert calls == []
    assert len(_starts(sent)) == 1
    assert _starts(sent)[0]["status"] == 413
    assert json.loads(_body(sent)) == {"detail": "Request body is too large."}


def test_login_declared_limit_is_smaller_than_the_default():
    app, calls = _echo_app()
    too_big = _drive(
        app,
        path="/auth/login",
        headers=[(b"content-length", str(LOGIN_LIMIT + 1).encode())],
        chunks=[b"a" * (LOGIN_LIMIT + 1)],
    )
    assert calls == []
    assert _starts(too_big)[0]["status"] == 413
    exact = _drive(
        app,
        path="/auth/login",
        headers=[(b"content-length", str(LOGIN_LIMIT).encode())],
        chunks=[b"a" * LOGIN_LIMIT],
    )
    assert _starts(exact)[0]["status"] == 200


def test_undeclared_body_is_counted_across_chunks_at_the_exact_limit():
    app, calls = _echo_app()
    half = DEFAULT_BODY_LIMIT // 2
    sent = _drive(app, chunks=[b"a" * half, b"b" * half])
    assert _starts(sent)[0]["status"] == 200
    assert calls == [DEFAULT_BODY_LIMIT]


def test_undeclared_body_one_byte_over_the_limit_gets_exactly_one_413():
    app, calls = _echo_app()
    sent = _drive(app, chunks=[b"a" * DEFAULT_BODY_LIMIT, b"b"])
    assert calls == []
    starts = _starts(sent)
    assert len(starts) == 1
    assert starts[0]["status"] == 413
    assert json.loads(_body(sent)) == {"detail": "Request body is too large."}


def test_multi_chunk_total_over_the_limit_is_rejected_without_a_duplicate_response():
    app, calls = _echo_app()
    chunk = b"c" * 100_000
    sent = _drive(app, path="/auth/login", chunks=[chunk] * 4)
    assert calls == []
    assert [m["status"] for m in _starts(sent)] == [413]
    assert sum(1 for m in sent if m["type"] == "http.response.body") == 1


def test_response_already_started_is_not_replaced_by_a_413():
    async def responds_then_reads(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"partial", "more_body": True})
        while True:
            message = await receive()
            if not message.get("more_body", False):
                break

    app = RequestBodyLimitMiddleware(responds_then_reads)
    sent = _drive(app, chunks=[b"a" * DEFAULT_BODY_LIMIT, b"b"])
    assert [m["status"] for m in _starts(sent)] == [200]


def test_malformed_or_conflicting_content_length_is_a_400():
    app, calls = _echo_app()
    bad_values = [
        [(b"content-length", b"abc")],
        [(b"content-length", b"-1")],
        [(b"content-length", b"1"), (b"content-length", b"2")],
        [(b"content-length", b"9" * 19)],
    ]
    for headers in bad_values:
        sent = _drive(app, headers=headers, chunks=[b"x"])
        assert _starts(sent)[0]["status"] == 400, headers
        assert json.loads(_body(sent)) == {"detail": "Invalid Content-Length header."}
    assert calls == []


def test_repeated_identical_content_length_is_accepted():
    app, calls = _echo_app()
    headers = [(b"content-length", b"3"), (b"Content-Length", b"3")]
    sent = _drive(app, headers=headers, chunks=[b"abc"])
    assert _starts(sent)[0]["status"] == 200
    assert calls == [3]


def test_disconnect_message_is_forwarded_unchanged():
    received = []

    async def reads_disconnect(scope, receive, send):
        received.append(await receive())
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    app = RequestBodyLimitMiddleware(reads_disconnect)
    sent = _drive(app, disconnect=True)
    assert received == [{"type": "http.disconnect"}]
    assert [m["status"] for m in _starts(sent)] == [204]


def test_non_http_scope_passes_through_untouched():
    seen = []

    async def lifespan_app(scope, receive, send):
        seen.append(scope["type"])

    app = RequestBodyLimitMiddleware(lifespan_app)
    asyncio.run(app({"type": "lifespan"}, None, None))
    assert seen == ["lifespan"]


@pytest.fixture
def client():
    return TestClient(main.app, raise_server_exceptions=False)


def test_real_login_over_the_limit_is_refused_with_policy_headers(client):
    response = client.post(
        "/auth/login",
        content=b"username=a&password=" + b"p" * LOGIN_LIMIT,
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 413
    assert response.json() == {"detail": "Request body is too large."}
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


def test_real_hl7_over_the_limit_is_refused_before_authentication(client):
    response = client.post(
        "/hl7/adt",
        content=b"x" * (HL7_LIMIT + 1),
        headers={"content-type": "text/plain"},
    )
    assert response.status_code == 413


def test_real_hl7_at_the_limit_still_requires_authentication(client):
    response = client.post(
        "/hl7/adt",
        content=b"x" * HL7_LIMIT,
        headers={"content-type": "text/plain"},
    )
    assert response.status_code == 401


def test_declared_length_smaller_than_the_real_body_is_still_counted():
    app, calls = _echo_app()
    sent = _drive(
        app,
        headers=[(b"content-length", b"3")],
        chunks=[b"a" * DEFAULT_BODY_LIMIT, b"b"],
    )
    assert calls == []
    assert [m["status"] for m in _starts(sent)] == [413]


def test_cancellation_while_reading_propagates_without_a_response():
    async def cancelled_while_reading(scope, receive, send):
        await receive()
        raise asyncio.CancelledError()

    app = RequestBodyLimitMiddleware(cancelled_while_reading)
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"abc", "more_body": True}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": "/upload", "headers": []}
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(app(scope, receive, send))
    assert sent == []


SENTINEL = "SENTINEL-BODY-7f3a"


@pytest.fixture
def authenticated_hl7(monkeypatch):
    """Existing HL7 test pattern: authenticate by override, patch the persistence service."""
    from auth_dependencies import get_current_user
    from routers import hl7 as hl7_router

    calls = []

    def register(message, actor_id=None):
        calls.append(message)
        return {"status": "created", "patient_id": 1, "mrn": "MRN-1"}

    monkeypatch.setattr(hl7_router, "register_patient_from_hl7", register)
    saved = main.app.dependency_overrides.copy()
    main.app.dependency_overrides[get_current_user] = lambda: {
        "id": 1,
        "username": "test_admin",
        "email": "admin@example.com",
        "role": "admin",
        "is_active": True,
    }
    yield calls
    main.app.dependency_overrides.clear()
    main.app.dependency_overrides.update(saved)


def _valid_adt(padding: str = "") -> str:
    return (
        "MSH|^~\\&|REGISTRATION|HOSPITAL|MEDIBRIDGE|HOSPITAL|"
        "20261107120000||ADT^A04|MSG00010|P|2.5\r"
        "EVN|A04|20261107120000\r"
        "PID|1||MRN-000010^^^HOSPITAL^MR||Smith^Jordan||19950722|F" + padding
    )


def test_authenticated_chunked_hl7_over_the_limit_is_413_with_no_mutation(
    authenticated_hl7, caplog
):
    client = TestClient(main.app, raise_server_exceptions=False)
    body = _valid_adt(padding=SENTINEL) + "x" * (HL7_LIMIT + 1)

    def chunks():
        for start in range(0, len(body), 64 * 1024):
            yield body[start : start + 64 * 1024].encode()

    with caplog.at_level("INFO", logger="medibridge.access"):
        response = client.post("/hl7/adt", content=chunks(), headers={"Content-Type": "text/plain"})

    assert response.status_code == 413
    assert response.json() == {"detail": "Request body is too large."}
    assert authenticated_hl7 == []
    assert SENTINEL not in response.text
    events = [r.getMessage() for r in caplog.records if r.name == "medibridge.access"]
    assert len(events) == 1
    assert SENTINEL not in events[0]


def test_authenticated_valid_hl7_within_the_limit_is_accepted_once(authenticated_hl7):
    client = TestClient(main.app, raise_server_exceptions=False)
    message = _valid_adt()
    response = client.post(
        "/hl7/adt", content=message.encode(), headers={"Content-Type": "text/plain"}
    )
    assert response.status_code == 200
    assert authenticated_hl7 == [message]
