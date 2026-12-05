"""CORS origins and security response headers (P5-M3A). Synthetic origins only."""

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route

import main
from http_policy import (
    API_CONTENT_SECURITY_POLICY,
    DEVELOPMENT_ORIGINS,
    ConfigurationError,
    SecurityHeadersMiddleware,
    environment_name,
    http_policy_origins,
    parse_cors_origins,
    wrap_with_http_policy,
)

PORTAL = "https://portal.example.org"


# --- origin configuration (fail closed) --------------------------------------------------


@pytest.mark.parametrize("environment", ["development", "test"])
def test_unset_origins_use_the_vite_development_origins(environment):
    assert parse_cors_origins(None, environment) == DEVELOPMENT_ORIGINS
    assert parse_cors_origins("   ", environment) == DEVELOPMENT_ORIGINS
    assert DEVELOPMENT_ORIGINS == ("http://localhost:5173", "http://127.0.0.1:5173")


def test_production_inherits_no_origins_when_unset():
    assert parse_cors_origins(None, "production") == ()


def test_explicit_origins_are_normalized_and_deduplicated():
    origins = parse_cors_origins(
        " https://Portal.Example.org , https://portal.example.org:8443,https://portal.example.org",
        "production",
    )

    assert origins == ("https://portal.example.org", "https://portal.example.org:8443")


def test_ipv6_literal_origins_keep_their_brackets():
    assert parse_cors_origins("http://[::1]:5173", "development") == ("http://[::1]:5173",)


@pytest.mark.parametrize(
    "value",
    [
        "*",
        "https://*.example.org",
        "https://portal.example.org/path",
        "https://portal.example.org/",
        "https://portal.example.org?x=1",
        "https://portal.example.org#fragment",
        "https://user:secret@portal.example.org",
        "ftp://portal.example.org",
        "portal.example.org",
        "https://",
        "https://portal.example.org:99999",
        "https://portal.example.org:abc",
        "null",
        "https://portal exa mple.org",
    ],
)
def test_malformed_or_unsafe_origins_are_refused_without_echoing_them(value):
    with pytest.raises(ConfigurationError) as caught:
        parse_cors_origins(value, "development")

    assert "invalid origin" in str(caught.value)
    assert value not in str(caught.value)


@pytest.mark.parametrize(
    "value", ["http://localhost:5173", "http://127.0.0.1:5173", "http://[::1]"]
)
def test_production_refuses_local_origins(value):
    with pytest.raises(ConfigurationError, match="localhost origins in production"):
        parse_cors_origins(value, "production")


def test_environment_defaults_to_development_and_rejects_unknown_values():
    assert environment_name({}) == "development"
    assert environment_name({"MEDIBRIDGE_ENV": " Production "}) == "production"
    with pytest.raises(ConfigurationError, match="MEDIBRIDGE_ENV"):
        environment_name({"MEDIBRIDGE_ENV": "staging"})


def test_production_without_origins_adds_no_cross_origin_middleware():
    assert http_policy_origins({"MEDIBRIDGE_ENV": "production"}) == ()
    inner = object()

    wrapped = wrap_with_http_policy(inner, ())

    assert isinstance(wrapped, SecurityHeadersMiddleware)
    assert wrapped.app is inner


def test_configured_origins_wrap_the_stack_with_credential_free_cors():
    origins = http_policy_origins({"MEDIBRIDGE_ENV": "production", "CORS_ALLOWED_ORIGINS": PORTAL})

    wrapped = wrap_with_http_policy(object(), origins)

    assert origins == (PORTAL,)
    assert isinstance(wrapped, SecurityHeadersMiddleware)
    assert type(wrapped.app).__name__ == "CORSMiddleware"
    assert wrapped.app.allow_credentials is False


# --- CORS behaviour on a minimal application ---------------------------------------------


@pytest.fixture
def cors_client():
    app = FastAPI()

    @app.get("/items")
    def items():
        return {"ok": True}

    return TestClient(wrap_with_http_policy(app, (PORTAL,)))


def _preflight(client, origin, headers="authorization", method="GET"):
    return client.options(
        "/items",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": headers,
        },
    )


def test_allowed_origin_preflight_permits_the_bearer_header_without_credentials(cors_client):
    response = _preflight(cors_client, PORTAL)

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == PORTAL
    assert "authorization" in response.headers["access-control-allow-headers"].lower()
    assert "access-control-allow-credentials" not in response.headers


def test_disallowed_origin_preflight_grants_nothing(cors_client):
    response = _preflight(cors_client, "https://evil.example.net")

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_an_unlisted_request_header_is_refused_in_preflight(cors_client):
    response = _preflight(cors_client, PORTAL, headers="x-custom-header")

    # The browser rejects the preflight: the status is 400 and the requested header is not
    # among the allowed headers. (Starlette may echo the origin on this failure response.)
    assert response.status_code == 400
    assert "x-custom-header" not in response.headers.get("access-control-allow-headers", "").lower()


def test_simple_cross_origin_response_exposes_the_total_count_header(cors_client):
    response = cors_client.get("/items", headers={"Origin": PORTAL})

    assert response.headers["access-control-allow-origin"] == PORTAL
    assert "x-total-count" in response.headers["access-control-expose-headers"].lower()
    assert "access-control-allow-credentials" not in response.headers


def test_disallowed_origin_on_a_simple_request_receives_no_cors_headers(cors_client):
    response = cors_client.get("/items", headers={"Origin": "https://evil.example.net"})

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


# --- security headers on the real application --------------------------------------------

API_HEADERS = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
    "content-security-policy": API_CONTENT_SECURITY_POLICY,
}


@pytest.fixture
def client():
    return TestClient(main.app, raise_server_exceptions=False)


def test_api_responses_carry_the_security_headers(client):
    response = client.get("/health")

    for name, value in API_HEADERS.items():
        assert response.headers[name] == value


def test_unauthenticated_request_is_refused_without_caching(client):
    response = client.get("/auth/me")

    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-frame-options"] == "DENY"


def test_authenticated_responses_are_not_cacheable(client):
    response = client.get("/fhir/Patient", headers={"Authorization": "Bearer not-a-real-token"})

    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"


def test_a_validation_failure_carries_the_headers(client):
    response = client.post("/auth/login", data={"username": "only-one-field"})

    assert response.status_code == 422
    for name, value in API_HEADERS.items():
        assert response.headers[name] == value


def test_a_token_response_is_not_cacheable(client, monkeypatch):
    monkeypatch.setattr(
        "routers.auth.authenticate_user",
        lambda username, password: {
            "id": 1,
            "username": "synthetic.user",
            "email": "synthetic@example.org",
            "role": "viewer",
            "is_active": True,
            "credentials_version": 1,
        },
    )

    response = client.post(
        "/auth/login", data={"username": "synthetic.user", "password": "synthetic-password-1"}
    )

    assert response.status_code == 200
    assert "access_token" in response.json()
    assert response.headers["cache-control"] == "no-store"


def test_interactive_documentation_keeps_working_without_the_api_policy(client):
    docs = client.get("/docs")
    redoc = client.get("/redoc")
    schema = client.get("/openapi.json")

    assert docs.status_code == 200
    assert redoc.status_code == 200
    assert "content-security-policy" not in docs.headers
    assert "content-security-policy" not in redoc.headers
    assert docs.headers["x-content-type-options"] == "nosniff"
    assert docs.headers["x-frame-options"] == "DENY"
    # The OpenAPI document is JSON without scripts, so the strict API policy applies to it.
    assert schema.status_code == 200
    assert schema.headers["content-security-policy"] == API_CONTENT_SECURITY_POLICY


# --- headers on an unexpected error and passthrough --------------------------------------


def _boom(request):
    raise RuntimeError("synthetic-sentinel-for-header-test")


def test_an_unexpected_error_response_carries_the_security_headers():
    inner = Starlette(routes=[Route("/boom", _boom)])
    stack = main.UnexpectedErrorBoundary(SecurityHeadersMiddleware(inner.build_middleware_stack()))
    client = TestClient(stack, raise_server_exceptions=False)

    response = client.get("/boom")

    assert response.status_code == 500
    assert "synthetic-sentinel-for-header-test" not in response.text
    for name, value in API_HEADERS.items():
        assert response.headers[name] == value


def test_headers_the_application_already_set_are_preserved():
    async def app(scope, receive, send):
        response = Response("ok", headers={"X-Frame-Options": "SAMEORIGIN"})
        await response(scope, receive, send)

    client = TestClient(SecurityHeadersMiddleware(app))

    response = client.get("/")

    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_non_http_scopes_pass_through_unchanged():
    seen = {}

    async def app(scope, receive, send):
        seen["scope"] = scope
        seen["send"] = send

    async def send(message):
        pass

    middleware = SecurityHeadersMiddleware(app)
    asyncio.run(middleware({"type": "lifespan"}, None, send))

    assert seen["send"] is send


# --- unexpected errors, precedence and access events --------------------------------------


def _error_client(origins):
    inner = Starlette(routes=[Route("/boom", _boom)])
    stack = main.UnexpectedErrorBoundary(
        wrap_with_http_policy(inner.build_middleware_stack(), origins)
    )
    return TestClient(stack, raise_server_exceptions=False)


def test_an_allowed_origin_receives_the_sanitized_unexpected_error_with_cors_headers():
    client = _error_client((PORTAL,))

    response = client.get("/boom", headers={"Origin": PORTAL})

    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == PORTAL
    assert "synthetic-sentinel-for-header-test" not in response.text
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-security-policy"] == API_CONTENT_SECURITY_POLICY


def test_a_disallowed_origin_receives_the_sanitized_error_without_cors_headers():
    client = _error_client((PORTAL,))

    response = client.get("/boom", headers={"Origin": "https://evil.example.net"})

    assert response.status_code == 500
    assert "access-control-allow-origin" not in response.headers
    assert "synthetic-sentinel-for-header-test" not in response.text


def test_an_unexpected_error_writes_exactly_one_access_event(caplog):
    client = _error_client((PORTAL,))

    with caplog.at_level("INFO", logger="medibridge.access"):
        client.get("/boom", headers={"Origin": PORTAL})

    events = [r.getMessage() for r in caplog.records if r.name == "medibridge.access"]
    assert len(events) == 1
    assert "status=500" in events[0]
    assert "synthetic-sentinel-for-header-test" not in events[0]


def test_sensitive_responses_override_an_incompatible_public_cache_directive():
    async def app(scope, receive, send):
        await Response("ok", headers={"Cache-Control": "public, max-age=300"})(scope, receive, send)

    sensitive = TestClient(SecurityHeadersMiddleware(app))
    ordinary = TestClient(SecurityHeadersMiddleware(app))

    assert sensitive.post("/auth/login").headers["cache-control"] == "no-store"
    assert ordinary.get("/public").headers["cache-control"] == "public, max-age=300"


def test_the_real_application_allows_the_vite_development_origin_preflight(client):
    response = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-credentials" not in response.headers
