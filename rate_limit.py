"""
Bounded, in-process request rate limiting.

Two fixed windows are applied per trusted client address:

- every HTTP request counts against the general limit (300 per 60 seconds by default);
- `POST /auth/login` also counts against the login limit (10 per 60 seconds by default).

A request over either limit receives `429 Too Many Requests` with a fixed JSON body and a
`Retry-After` header giving whole seconds until the window ends. The request is not forwarded to the
application, so a refused login reads no body and checks no credentials.

State is held in memory in one process. It is bounded: at most `RATE_LIMIT_MAX_KEYS` (10,000) client
keys are tracked. Expired windows are discarded first; when the table is still full, the
least recently active key is dropped. This is an engineering control against bursts from a
single client, not a distributed or multi-process guarantee.

Client address: the direct peer address is used unless it is listed in `TRUSTED_PROXY_IPS` (exact
addresses or CIDR ranges; /0 and ranges wider than IPv4 /8 or IPv6 /32 are refused). Only
then is `X-Forwarded-For` read, and it is walked from the right, skipping trusted proxies, to the
first untrusted address. A malformed forwarded value falls back to the direct peer. By default no
forwarded header is trusted.

The layer is pure ASGI. It never buffers a body and it passes non-HTTP scopes through unchanged.
"""

from __future__ import annotations

import contextlib
import ipaddress
import math
import time
from collections import OrderedDict
from collections.abc import Callable
from functools import lru_cache

from starlette.types import ASGIApp, Receive, Scope, Send

DEFAULT_LOGIN_LIMIT = 10
DEFAULT_GENERAL_LIMIT = 300
WINDOW_SECONDS = 60
MAX_TRACKED_KEYS = 10_000
LOGIN_PATH = "/auth/login"
TOO_MANY_BODY = b'{"detail":"Too many requests."}'


class ConfigurationError(ValueError):
    """Invalid configuration. Messages are fixed and never echo a configured value."""


class FixedWindowLimiter:
    """Counts hits per key in fixed windows, with a bounded number of tracked keys."""

    def __init__(
        self,
        limit: int,
        window_seconds: float = WINDOW_SECONDS,
        max_keys: int = MAX_TRACKED_KEYS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window = window_seconds
        self.max_keys = max_keys
        self._clock = clock
        # key -> (window start, hits). Entries are moved to the end when touched, so the front
        # holds the least recently active key.
        self._entries: OrderedDict[str, tuple[float, int]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._entries)

    def reset(self) -> None:
        self._entries.clear()

    def _expired(self, start: float, now: float) -> bool:
        return now - start >= self.window

    def hit(self, key: str) -> int:
        """Record one hit. Returns 0 when allowed, or the whole seconds to wait when refused."""
        now = self._clock()
        entry = self._entries.get(key)
        if entry is not None and not self._expired(entry[0], now):
            start, hits = entry
            # A refused hit still refreshes recency, so a client that keeps trying stays tracked.
            self._entries.move_to_end(key)
            if hits >= self.limit:
                remaining = self.window - (now - start)
                return max(1, math.ceil(remaining))
            self._entries[key] = (start, hits + 1)
            return 0

        if entry is None:
            self._make_room(now)
        self._entries[key] = (now, 1)
        self._entries.move_to_end(key)
        return 0

    def _make_room(self, now: float) -> None:
        """Keep room for one new key: drop expired windows from the front, then the oldest key."""
        if len(self._entries) < self.max_keys:
            return
        while self._entries and self._expired(next(iter(self._entries.values()))[0], now):
            self._entries.popitem(last=False)
        if len(self._entries) >= self.max_keys:
            self._entries.popitem(last=False)


def _parse_positive_int(raw: str | None, default: int, name: str) -> int:
    if raw is None or not raw.strip():
        return default
    text = raw.strip()
    if not text.isdigit() or int(text) < 1 or int(text) > 1_000_000:
        raise ConfigurationError(f"{name} must be a positive integer up to 1000000")
    return int(text)


MAX_IPV4_RANGE_WIDTH = 8  # shortest accepted IPv4 prefix: /8
MAX_IPV6_RANGE_WIDTH = 32  # shortest accepted IPv6 prefix: /32
_BAD_TRUSTED = (
    "TRUSTED_PROXY_IPS must contain only IP addresses or CIDR ranges (IPv4 /8 to /32, "
    "IPv6 /32 to /128, no host bits set) separated by commas"
)


def _normalize(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    """Canonical text; an IPv4-mapped IPv6 address is treated as the IPv4 address it carries."""
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return str(address.ipv4_mapped)
    return str(address)


def parse_trusted_proxies(raw: str | None) -> frozenset[str]:
    """Exact addresses and CIDR ranges. Over-broad ranges (/0, wider than /8 or /32) are refused."""
    if raw is None or not raw.strip():
        return frozenset()
    entries: set[str] = set()
    for item in raw.split(","):
        text = item.strip()
        try:
            if "/" in text:
                network = ipaddress.ip_network(text, strict=True)
                widest = MAX_IPV4_RANGE_WIDTH if network.version == 4 else MAX_IPV6_RANGE_WIDTH
                if network.prefixlen < widest:
                    raise ValueError
                entries.add(str(network))
            else:
                entries.add(_normalize(ipaddress.ip_address(text)))
        except ValueError:
            raise ConfigurationError(_BAD_TRUSTED) from None
    return frozenset(entries)


@lru_cache(maxsize=256)
def _networks(trusted: frozenset[str]) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    return tuple(ipaddress.ip_network(entry) for entry in trusted if "/" in entry)


def _is_trusted(address: str, trusted: frozenset[str]) -> bool:
    if address in trusted:
        return True
    ranges = _networks(trusted)
    if not ranges:
        return False
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(parsed.version == net.version and parsed in net for net in ranges)


def client_address(scope: Scope, trusted: frozenset[str]) -> str:
    client = scope.get("client")
    peer = str(client[0]) if client else "unknown"
    with contextlib.suppress(ValueError):
        peer = _normalize(ipaddress.ip_address(peer))
    if not _is_trusted(peer, trusted):
        return peer
    forwarded = [
        value.decode("latin-1")
        for name, value in scope.get("headers", [])
        if name.lower() == b"x-forwarded-for"
    ]
    if not forwarded:
        return peer
    chain = [part.strip() for part in ",".join(forwarded).split(",")]
    for candidate in reversed(chain):
        try:
            address = _normalize(ipaddress.ip_address(candidate))
        except ValueError:
            return peer
        if not _is_trusted(address, trusted):
            return address
    return peer


class RateLimiter:
    """The configured limits: general for every HTTP request, login for POST /auth/login."""

    def __init__(
        self,
        login_limit: int = DEFAULT_LOGIN_LIMIT,
        general_limit: int = DEFAULT_GENERAL_LIMIT,
        trusted_proxies: frozenset[str] = frozenset(),
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = MAX_TRACKED_KEYS,
    ) -> None:
        self.trusted_proxies = trusted_proxies
        self.general = FixedWindowLimiter(general_limit, max_keys=max_keys, clock=clock)
        self.login = FixedWindowLimiter(login_limit, max_keys=max_keys, clock=clock)

    def reset(self) -> None:
        self.general.reset()
        self.login.reset()

    def check(self, scope: Scope) -> int:
        """Record the request. Returns 0 when allowed, otherwise the Retry-After seconds."""
        key = client_address(scope, self.trusted_proxies)
        retry = self.general.hit(key)
        if scope.get("method") == "POST" and scope.get("path") == LOGIN_PATH:
            retry = max(retry, self.login.hit(key))
        return retry


def rate_limiter_from_environ(environ) -> RateLimiter:
    return RateLimiter(
        login_limit=_parse_positive_int(
            environ.get("RATE_LIMIT_LOGIN_PER_MINUTE"),
            DEFAULT_LOGIN_LIMIT,
            "RATE_LIMIT_LOGIN_PER_MINUTE",
        ),
        general_limit=_parse_positive_int(
            environ.get("RATE_LIMIT_GENERAL_PER_MINUTE"),
            DEFAULT_GENERAL_LIMIT,
            "RATE_LIMIT_GENERAL_PER_MINUTE",
        ),
        trusted_proxies=parse_trusted_proxies(environ.get("TRUSTED_PROXY_IPS")),
    )


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp, limiter: RateLimiter) -> None:
        self.app = app
        self.limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        retry_after = self.limiter.check(scope)
        if retry_after:
            await _send_too_many(send, retry_after)
            return
        await self.app(scope, receive, send)


async def _send_too_many(send: Send, retry_after: int) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": 429,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(TOO_MANY_BODY)).encode()),
                (b"retry-after", str(retry_after).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": TOO_MANY_BODY})
