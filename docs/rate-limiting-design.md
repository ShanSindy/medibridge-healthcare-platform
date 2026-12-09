# Rate limiting and pagination: review and deployment recommendation

Status: review of existing behaviour, with a recommendation. No behaviour changed in this document's pull
request. The tests in `tests/test_rate_limit_topology.py` pin the facts stated here.

## What exists

`rate_limit.py` is a pure-ASGI layer that counts requests per client address in fixed 60-second
windows: 300 per minute for every request and 10 per minute for `POST /auth/login`. State is in memory,
bounded to 10,000 keys. Over the limit a request gets `429` with `Retry-After` and is not forwarded, so a
refused login reads no body and checks no credentials. See `docs/security.md` for the full description.

## Findings by deployment shape

| Shape | Behaviour today (tested) | Consequence |
|---|---|---|
| Direct, no proxy | The peer address is the key. `X-Forwarded-For` is ignored, so a client cannot choose its own key by sending it. | Correct and spoof-resistant. |
| Behind one reverse proxy, proxy **not** listed in `TRUSTED_PROXY_IPS` | Every client has the proxy's address, so all clients share one bucket. | One heavy client, or the 10 per minute login limit, locks everyone out. Always list the proxy. |
| Behind one reverse proxy, proxy listed | The header is read from the right, skipping trusted proxies, to the first untrusted address. Entries a client writes on the left are never used. Repeated header lines are read as one chain. Equivalent IPv6 spellings give one key. | Correct, provided the proxy **appends** the peer address and does not pass a client-supplied header through as if it were its own. |
| Trusted proxy that sends no header | The proxy's own address is the key. | Same as an unlisted proxy. Treat as a misconfiguration. |
| Malformed or all-trusted chain | Falls back to the direct peer. | Fails towards one shared bucket, never towards "unlimited". |
| Several users behind one shared address (office, campus, carrier NAT) | The key is the address only, not the account name. They share one login budget. | A busy site can lock out its own users for up to a minute. Varying account names gains an attacker nothing. |
| Several application instances | Each process has its own counters. | The effective limit is the configured limit times the number of instances (pinned by a test). |
| Restart or deploy | Counters reset. | A burst can be repeated after each restart. |

## Recommendation

1. **Keep the in-process limiter** as the last line of defence at the application. It adds no
   dependency and no external service, and it already fails safe. Do not weaken the login limit to
   compensate for shared addresses.
2. **Enforce the real budget at the edge.** For the first deployment, run **one** application
   instance and a single trusted proxy (load balancer or CloudFront origin). The limiter is then exact.
   If more than one instance is needed, set per-instance limits to roughly the intended global limit
   divided by the instance count, and add an edge rate rule (for example an AWS WAF rate-based rule on
   `/auth/login`) as the authoritative control. WAF is a cloud service and is **not provisioned or tested**
   by this repository.
3. **Configure `TRUSTED_PROXY_IPS` exactly.** Use the proxy's fixed private addresses. Managed load
   balancers have changing addresses; list the subnet's addresses only when the service can reach the
   container solely through that load balancer (security group), because a trusted peer can set any
   client address. CIDR ranges are supported (for example the Compose subnet `172.28.0.0/24`), but
   `/0` and ranges wider than IPv4 `/8` or IPv6 `/32` are refused and a range with host bits set is
   rejected as a probable typo. Prefer the narrowest range that covers the proxy; every address in a
   listed range can set any client address.
4. **Do not add a shared store (Redis) yet.** It needs a new runtime dependency and an external
   service, which are not authorised, and a single instance does not need one. Revisit when horizontal
   scaling is required; the limiter's `FixedWindowLimiter` is the single place to replace.
5. **Account lockout is a separate decision** and is not part of this review. Per-address limiting does
   not stop a distributed guessing attack on one account.

## Open items that need a maintainer decision

- Whether the first deployment is allowed to be single-instance (the recommendation above assumes yes).
- Whether account lockout or a per-account login delay is wanted, with the denial-of-service trade-off it
  introduces for a targeted account.

## Pagination

Lists that can be filtered or searched (`/patients`, `/providers`, `/appointments`) return
`X-Total-Count` when any paging or filter parameter is used. The audit log (`GET /audit-logs`) and HL7
message (`GET /hl7/messages`) lists deliberately return **no total**: they are append-only and
large, a `COUNT(*)` over them costs a scan that grows with the table, and an operator reading them
needs the next page, not a count. They page with `limit` (1 to 100, default 50) and `offset`. This
review keeps that design; no total was added.

Known trade-off: offset paging over an append-only table can skip or repeat rows when new events are
written between page requests, and a very large `offset` still scans. If audit or HL7 volume grows,
the recommended next step is keyset paging on `(created_at, id)`, which is a contract change and needs
a separate decision.
