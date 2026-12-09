"""Rate limiting under deployment shapes: reverse proxy, shared addresses and several instances.

These tests pin the behaviour that exists today so a deployment decision (see
docs/rate-limiting-design.md) rests on tested facts, not assumptions.
The CIDR-range tests at the end cover the range support added later.
"""

import pytest

from rate_limit import ConfigurationError, RateLimiter, client_address, parse_trusted_proxies

PROXY = "10.0.0.1"
TRUSTED = frozenset({PROXY})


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


def _via_proxy(forwarded: bytes, path="/auth/login", method="POST"):
    return _scope(
        path=path, method=method, client=(PROXY, 1), headers=[(b"x-forwarded-for", forwarded)]
    )


def test_rotating_spoofed_left_entries_behind_a_trusted_proxy_do_not_evade_the_limit():
    # The proxy appends the real peer on the right; anything a client puts on the left is ignored.
    limiter = RateLimiter(login_limit=3, trusted_proxies=TRUSTED, clock=FakeClock())
    results = [limiter.check(_via_proxy(f"192.0.2.{n}, 203.0.113.9".encode())) for n in range(1, 6)]
    assert results[:3] == [0, 0, 0]
    assert all(retry > 0 for retry in results[3:])


def test_spoofed_entries_are_ignored_when_the_peer_is_not_a_trusted_proxy():
    limiter = RateLimiter(login_limit=2, trusted_proxies=TRUSTED, clock=FakeClock())
    results = [
        limiter.check(
            _scope(
                path="/auth/login",
                method="POST",
                client=("203.0.113.9", 1),
                headers=[(b"x-forwarded-for", f"192.0.2.{n}".encode())],
            )
        )
        for n in range(1, 5)
    ]
    assert results[:2] == [0, 0]
    assert all(retry > 0 for retry in results[2:])


def test_repeated_forwarded_header_lines_are_read_as_one_chain():
    scope = _scope(
        client=(PROXY, 1),
        headers=[(b"x-forwarded-for", b"192.0.2.99"), (b"x-forwarded-for", b"203.0.113.9")],
    )
    assert client_address(scope, TRUSTED) == "203.0.113.9"


def test_equivalent_ipv6_spellings_share_one_key():
    spellings = [b"2001:DB8::1", b"2001:db8:0:0:0:0:0:1"]
    keys = {client_address(_via_proxy(text), TRUSTED) for text in spellings}
    assert keys == {"2001:db8::1"}


def test_a_trusted_proxy_that_sends_no_forwarded_header_collapses_all_clients_to_its_own_key():
    # The failure shape of a misconfigured proxy: every user then shares one budget.
    limiter = RateLimiter(login_limit=2, trusted_proxies=TRUSTED, clock=FakeClock())
    bare = _scope(path="/auth/login", method="POST", client=(PROXY, 1))
    assert [limiter.check(bare) for _ in range(2)] == [0, 0]
    assert limiter.check(bare) > 0


def test_users_sharing_one_address_share_one_login_budget_whatever_the_account():
    # The key is the address only. A shared egress address (office, campus, carrier NAT) therefore
    # shares the login limit, and varying the account name does not buy extra attempts.
    limiter = RateLimiter(login_limit=3, clock=FakeClock())
    shared = _scope(path="/auth/login", method="POST", client=("203.0.113.50", 1))
    assert [limiter.check(shared) for _ in range(3)] == [0, 0, 0]
    assert limiter.check(shared) > 0
    other = _scope(path="/auth/login", method="POST", client=("203.0.113.51", 1))
    assert limiter.check(other) == 0


def test_the_budget_returns_when_the_window_ends():
    clock = FakeClock()
    limiter = RateLimiter(login_limit=1, clock=clock)
    login = _scope(path="/auth/login", method="POST")
    assert limiter.check(login) == 0
    retry = limiter.check(login)
    assert retry > 0
    clock.now += retry
    assert limiter.check(login) == 0


def test_separate_instances_do_not_share_counters_so_the_effective_limit_scales_with_instances():
    # State is per process. N instances behind a load balancer allow up to N times the configured
    # limit to one client. This is the documented limitation, pinned so it cannot change silently.
    clock = FakeClock()
    instances = [RateLimiter(login_limit=2, clock=clock) for _ in range(3)]
    login = _scope(path="/auth/login", method="POST", client=("203.0.113.9", 1))
    allowed = sum(1 for instance in instances for _ in range(5) if instance.check(login) == 0)
    assert allowed == 6


# --- CIDR ranges for trusted proxies -------------------------------------------------------------


def test_cidr_ranges_are_accepted_alongside_exact_addresses():
    parsed = parse_trusted_proxies("10.0.0.1, 172.28.0.0/24, fd00:1234::/48")
    assert parsed == frozenset({"10.0.0.1", "172.28.0.0/24", "fd00:1234::/48"})


@pytest.mark.parametrize(
    "bad",
    [
        "0.0.0.0/0",  # everything
        "::/0",
        "10.0.0.0/7",  # IPv4 wider than /8
        "fd00::/16",  # IPv6 wider than /32
        "10.0.0.5/24",  # host bits set: probably a mistake about which range is meant
        "10.0.0.0/33",
        "10.0.0.0/",
        "10.0.0.0/abc",
        "proxy.internal/24",
    ],
)
def test_unsafe_or_malformed_ranges_are_refused_without_echoing_the_value(bad):
    with pytest.raises(ConfigurationError) as raised:
        parse_trusted_proxies(bad)
    assert bad not in str(raised.value)


def test_a_peer_inside_a_trusted_range_is_a_proxy_and_its_forwarded_chain_is_read():
    trusted = parse_trusted_proxies("172.28.0.0/24")
    scope = _scope(
        client=("172.28.0.77", 1),
        headers=[(b"x-forwarded-for", b"192.0.2.9, 203.0.113.9, 172.28.0.10")],
    )
    # 172.28.0.10 is inside the range, so it is skipped; the first address outside it is the client.
    assert client_address(scope, trusted) == "203.0.113.9"


def test_a_peer_outside_every_trusted_range_cannot_choose_its_address():
    trusted = parse_trusted_proxies("172.28.0.0/24, 10.0.0.1")
    scope = _scope(client=("172.29.0.5", 1), headers=[(b"x-forwarded-for", b"192.0.2.9")])
    assert client_address(scope, trusted) == "172.29.0.5"


def test_an_ipv4_mapped_ipv6_peer_matches_an_ipv4_range_and_keys_as_ipv4():
    trusted = parse_trusted_proxies("10.0.0.0/8")
    scope = _scope(
        client=("::ffff:10.1.2.3", 1), headers=[(b"x-forwarded-for", b"::ffff:203.0.113.9")]
    )
    assert client_address(scope, trusted) == "203.0.113.9"
    assert client_address(_scope(client=("::ffff:203.0.113.9", 1)), trusted) == "203.0.113.9"


def test_ranges_do_not_change_the_login_limit_for_clients_behind_the_proxy():
    limiter = RateLimiter(
        login_limit=2, trusted_proxies=parse_trusted_proxies("10.0.0.0/8"), clock=FakeClock()
    )
    via = _scope(
        path="/auth/login",
        method="POST",
        client=("10.9.9.9", 1),
        headers=[(b"x-forwarded-for", b"203.0.113.9")],
    )
    other = _scope(
        path="/auth/login",
        method="POST",
        client=("10.9.9.9", 1),
        headers=[(b"x-forwarded-for", b"203.0.113.10")],
    )
    assert [limiter.check(via) for _ in range(2)] == [0, 0]
    assert limiter.check(via) > 0
    assert limiter.check(other) == 0  # a different client behind the same proxy
