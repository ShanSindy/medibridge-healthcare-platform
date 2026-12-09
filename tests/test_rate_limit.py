"""Bounded rate limiting: fixed windows, bounded state, trusted proxies and the 429 response."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

import main
from rate_limit import (
    DEFAULT_GENERAL_LIMIT,
    DEFAULT_LOGIN_LIMIT,
    MAX_TRACKED_KEYS,
    ConfigurationError,
    FixedWindowLimiter,
    RateLimiter,
    RateLimitMiddleware,
    client_address,
    parse_trusted_proxies,
    rate_limiter_from_environ,
)


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _scope(path="/health", method="GET", client=("198.51.100.7", 40000), headers=()):
    return {
        "type": "http",
        "method": method,
        "path": path,
        "headers": list(headers),
        "client": client,
    }


# --- fixed window ----------------------------------------------------------------------------


def test_hits_up_to_the_limit_are_allowed_then_refused_with_retry_after():
    clock = FakeClock()
    limiter = FixedWindowLimiter(3, window_seconds=60, clock=clock)
    assert [limiter.hit("a") for _ in range(3)] == [0, 0, 0]
    clock.now += 20
    assert limiter.hit("a") == 40  # 60 - 20 seconds remain in the window


def test_refused_hits_do_not_extend_the_window_or_count():
    clock = FakeClock()
    limiter = FixedWindowLimiter(1, window_seconds=60, clock=clock)
    assert limiter.hit("a") == 0
    clock.now += 10
    assert limiter.hit("a") == 50
    clock.now += 10
    assert limiter.hit("a") == 40  # the window still started at the first hit


def test_window_reopens_after_it_expires():
    clock = FakeClock()
    limiter = FixedWindowLimiter(1, window_seconds=60, clock=clock)
    assert limiter.hit("a") == 0
    assert limiter.hit("a") > 0
    clock.now += 60
    assert limiter.hit("a") == 0


def test_retry_after_is_at_least_one_second_for_a_sub_second_remainder():
    clock = FakeClock()
    limiter = FixedWindowLimiter(1, window_seconds=60, clock=clock)
    limiter.hit("a")
    clock.now += 59.5
    assert limiter.hit("a") == 1


def test_keys_are_independent():
    limiter = FixedWindowLimiter(1, clock=FakeClock())
    assert limiter.hit("a") == 0
    assert limiter.hit("b") == 0


# --- bounded state --------------------------------------------------------------------------


def test_tracked_keys_never_exceed_the_bound():
    limiter = FixedWindowLimiter(5, max_keys=3, clock=FakeClock())
    for index in range(20):
        limiter.hit(f"client-{index}")
        assert len(limiter) <= 3


def test_expired_windows_are_discarded_before_active_keys_are_evicted():
    clock = FakeClock()
    limiter = FixedWindowLimiter(5, window_seconds=60, max_keys=2, clock=clock)
    limiter.hit("old")
    clock.now += 61
    limiter.hit("fresh-1")
    limiter.hit("fresh-2")
    assert len(limiter) == 2
    # "old" expired and was dropped first; both fresh keys remain tracked and still count.
    for _ in range(4):
        assert limiter.hit("fresh-1") == 0
    assert limiter.hit("fresh-1") > 0


def test_the_least_recently_active_key_is_evicted_when_full():
    clock = FakeClock()
    limiter = FixedWindowLimiter(1, window_seconds=60, max_keys=2, clock=clock)
    limiter.hit("a")
    limiter.hit("b")
    limiter.hit("a")  # refused, but touches a: b is now least recently active
    limiter.hit("c")  # evicts b
    assert limiter.hit("a") > 0  # a is still tracked and still exhausted
    assert limiter.hit("b") == 0  # b was evicted and starts a new window


def test_default_bound_is_ten_thousand_keys():
    assert MAX_TRACKED_KEYS == 10_000


def test_reset_clears_all_state():
    limiter = FixedWindowLimiter(1, clock=FakeClock())
    limiter.hit("a")
    limiter.reset()
    assert limiter.hit("a") == 0


# --- configuration --------------------------------------------------------------------------


def test_defaults_are_the_engineering_limits():
    limiter = rate_limiter_from_environ({})
    assert limiter.login.limit == DEFAULT_LOGIN_LIMIT == 10
    assert limiter.general.limit == DEFAULT_GENERAL_LIMIT == 300
    assert limiter.trusted_proxies == frozenset()


def test_limits_can_be_configured_within_bounds():
    limiter = rate_limiter_from_environ(
        {"RATE_LIMIT_LOGIN_PER_MINUTE": " 4 ", "RATE_LIMIT_GENERAL_PER_MINUTE": "50"}
    )
    assert limiter.login.limit == 4
    assert limiter.general.limit == 50


@pytest.mark.parametrize("name", ["RATE_LIMIT_LOGIN_PER_MINUTE", "RATE_LIMIT_GENERAL_PER_MINUTE"])
@pytest.mark.parametrize("value", ["-0", "-1", "abc", "1.5", "1000001", "9" * 30])
def test_invalid_limits_are_refused_with_a_fixed_message(name, value):
    with pytest.raises(ConfigurationError) as raised:
        rate_limiter_from_environ({name: value})
    message = str(raised.value)
    assert name in message
    assert value not in message


def test_trusted_proxies_accept_ip_addresses_and_ranges_only():
    assert parse_trusted_proxies("10.0.0.1, ::1") == frozenset({"10.0.0.1", "::1"})
    for bad in ["proxy.internal", "*", "10.0.0.1:8080", "10.0.0.0/0"]:
        with pytest.raises(ConfigurationError) as raised:
            parse_trusted_proxies(bad)
        assert bad not in str(raised.value)


# --- client address -------------------------------------------------------------------------

TRUSTED = frozenset({"10.0.0.1"})


def test_forwarded_header_is_ignored_unless_the_peer_is_trusted():
    scope = _scope(client=("203.0.113.9", 1), headers=[(b"x-forwarded-for", b"192.0.2.5")])
    assert client_address(scope, TRUSTED) == "203.0.113.9"


def test_trusted_peer_uses_the_rightmost_untrusted_forwarded_address():
    scope = _scope(
        client=("10.0.0.1", 1),
        headers=[(b"x-forwarded-for", b"192.0.2.5, 198.51.100.2, 10.0.0.1")],
    )
    assert client_address(scope, TRUSTED) == "198.51.100.2"


def test_a_malformed_forwarded_value_falls_back_to_the_trusted_peer():
    scope = _scope(client=("10.0.0.1", 1), headers=[(b"x-forwarded-for", b"not-an-ip")])
    assert client_address(scope, TRUSTED) == "10.0.0.1"


def test_a_chain_of_only_trusted_addresses_falls_back_to_the_peer():
    scope = _scope(client=("10.0.0.1", 1), headers=[(b"x-forwarded-for", b"10.0.0.1")])
    assert client_address(scope, TRUSTED) == "10.0.0.1"


def test_missing_client_is_keyed_as_unknown():
    assert client_address({"type": "http", "headers": []}, frozenset()) == "unknown"


# --- per-request counting -------------------------------------------------------------------


def test_login_counts_against_both_limits_and_other_requests_only_the_general_limit():
    clock = FakeClock()
    limiter = RateLimiter(login_limit=2, general_limit=5, clock=clock)
    login = _scope(path="/auth/login", method="POST")
    assert [limiter.check(login) for _ in range(2)] == [0, 0]
    assert limiter.check(login) > 0  # login exhausted
    assert limiter.check(_scope(path="/auth/login", method="GET")) == 0
    assert limiter.login.hit("198.51.100.7") > 0  # GET did not count toward login


def test_the_general_limit_applies_to_every_request_from_one_client():
    limiter = RateLimiter(general_limit=3, clock=FakeClock())
    assert [limiter.check(_scope()) for _ in range(3)] == [0, 0, 0]
    assert limiter.check(_scope()) > 0
    assert limiter.check(_scope(client=("198.51.100.8", 1))) == 0


# --- ASGI middleware ------------------------------------------------------------------------


def _drive(app, scope):
    sent: list[dict] = []
    target = app
    while hasattr(target, "app"):  # follow the wrappers to the innermost recorded app
        target = target.app
    calls: list[str] = getattr(target, "calls", [])

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return sent, calls


def test_a_refused_request_gets_one_429_with_retry_after_and_is_not_forwarded():
    limiter = RateLimiter(general_limit=1, clock=FakeClock())
    inner = _inner_app()
    middleware = RateLimitMiddleware(inner, limiter)
    _drive(middleware, _scope())  # the allowed request reaches the application
    inner.calls.clear()
    sent, calls = _drive(middleware, _scope())
    starts = [m for m in sent if m["type"] == "http.response.start"]
    assert calls == []
    assert len(starts) == 1
    assert starts[0]["status"] == 429
    headers = dict(starts[0]["headers"])
    assert int(headers[b"retry-after"]) >= 1
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    assert json.loads(body) == {"detail": "Too many requests."}


def test_an_allowed_request_is_forwarded_unchanged():
    limiter = RateLimiter(general_limit=2, clock=FakeClock())
    middleware = RateLimitMiddleware(_inner_app(), limiter)
    sent, calls = _drive(middleware, _scope())
    assert calls == ["app"]
    assert [m["status"] for m in sent if m["type"] == "http.response.start"] == [200]


def test_non_http_scopes_pass_through_without_counting():
    limiter = RateLimiter(general_limit=1, clock=FakeClock())
    seen = []

    async def lifespan(scope, receive, send):
        seen.append(scope["type"])

    middleware = RateLimitMiddleware(lifespan, limiter)
    for _ in range(3):
        asyncio.run(middleware({"type": "lifespan"}, None, None))
    assert seen == ["lifespan"] * 3
    assert len(limiter.general) == 0


def _inner_app():
    calls: list[str] = []

    async def inner(scope, receive, send):
        calls.append("app")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    inner.calls = calls
    return inner


# --- real application -----------------------------------------------------------------------


@pytest.fixture
def client():
    return TestClient(main.app, raise_server_exceptions=False)


def test_real_app_general_limit_returns_429_with_policy_headers(client, monkeypatch):
    monkeypatch.setattr(main.RATE_LIMITER.general, "limit", 3)
    statuses = [client.get("/health").status_code for _ in range(3)]
    refused = client.get("/health")
    assert statuses == [200, 200, 200]
    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) >= 1
    assert refused.headers["x-content-type-options"] == "nosniff"
    assert refused.json() == {"detail": "Too many requests."}


def test_real_app_login_limit_refuses_before_the_body_is_read(client, monkeypatch):
    # An oversized declared body is refused by the body limit without touching the database, so
    # these requests exercise only the rate limit and the layer order.
    monkeypatch.setattr(main.RATE_LIMITER.login, "limit", 2)
    oversized = b"x" * (16 * 1024 + 1)
    headers = {"content-type": "application/x-www-form-urlencoded"}
    first = client.post("/auth/login", content=oversized, headers=headers)
    second = client.post("/auth/login", content=oversized, headers=headers)
    third = client.post("/auth/login", content=oversized, headers=headers)
    assert first.status_code == 413
    assert second.status_code == 413
    assert third.status_code == 429
    assert third.json() == {"detail": "Too many requests."}


def test_real_app_refusal_writes_exactly_one_access_event(client, monkeypatch, caplog):
    monkeypatch.setattr(main.RATE_LIMITER.general, "limit", 1)
    client.get("/health")
    with caplog.at_level("INFO", logger="medibridge.access"):
        caplog.clear()
        response = client.get("/health")
    assert response.status_code == 429
    events = [r.getMessage() for r in caplog.records if r.name == "medibridge.access"]
    assert len(events) == 1
