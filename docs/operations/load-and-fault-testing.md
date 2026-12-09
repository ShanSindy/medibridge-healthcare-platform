# Load and fault-injection test strategy (proposed)

Status: **strategy only; no load or fault test has been run.** Use synthetic data only, a
disposable or staging environment, and never the primary development database.

## Principles

- Test against production-like settings (`MEDIBRIDGE_ENV=production`, real PostgreSQL, one API instance), locally: the Compose stack, or a plain local server and a disposable database. No cloud environment exists or is needed.
- Record the environment shape (instance size, database size, row counts) with every result; numbers
  without it are not comparable.
- Do not test against a public address you do not own, and do not exceed the rate limiter's intent:
  run the load generator from an address listed for it, or raise the limits only inside the test
  environment and record that change.
- Tool: a dependency-free script using the standard library (roadmap 8.3, not yet written). Locust or k6 are free
  and open source but need approval to install.

## Scenarios

| # | Scenario | Pass condition |
|---|---|---|
| L1 | Baseline: 10 virtual users, mixed reads, 10 minutes | objectives in `service-levels.md` met |
| L2 | Ramp to 5x baseline until latency or errors exceed the objective | knee point recorded; no crash |
| L3 | Soak at baseline for 2 hours | no growth in memory, connections or latency |
| L4 | Concurrent writers on the same appointment | exactly one writer succeeds per version, the rest receive 409, no lost update |
| L5 | Login burst from one address | 429 with `Retry-After` after the limit; other addresses unaffected |
| L6 | Large lists (audit, HL7) paged to the end | latency reported by offset; confirms whether keyset paging is needed |

## Tool and first local results

`scripts/load_test.py` (standard library only, loopback targets only, password from the environment) runs
`read-mix`, `login-burst`, `concurrent-writers`, `write-mix`, `login-latency`, `soak` and `list-paging`. Usage is in its
docstring. For sustained runs raise
`RATE_LIMIT_GENERAL_PER_MINUTE` on the test server and say so in the report.

One run on 2026-12-09, on the development machine (20 logical CPUs): one uvicorn process in development mode, pool
size 10, local PostgreSQL 18, a superuser database role, 500 synthetic patients and 20 providers, load generator and
server on the same host. These numbers describe that setup only.

| Scenario | Result |
|---|---|
| L1-style read mix, 8 clients, 20 s | 9,905 requests, 495 per second, p50 20 ms, p95 27 ms, p99 30 ms, no errors |
| L2-style read mix, 32 clients, 20 s | 8,204 requests, 409 per second, p50 92 ms, p95 138 ms, p99 165 ms, no errors; throughput fell as clients rose, so the single process is the limit |
| L4 concurrent writers, 8 clients x 20 rounds, and 32 clients x 10 rounds | every round: exactly one winner and the rest 409; no lost update |
| L5 login burst, default limits | 10 answers of 401, then 429 from attempt 11 with `Retry-After: 60` |
| Non-loopback target | refused |

Against the proposed objectives (`service-levels.md`): read p95 under 300 ms held at both loads. Write, login and
soak (L3) latency were not measured, L6 was not run, and none of this covers the Compose stack, a production role,
or a database larger than the test set. The first run also **found a defect**: `/ready` answered 503 to overlapping
probes against a healthy database (8.7 percent and 13.6 percent of requests); it was fixed by letting overlapping
probes share one result, and the rerun shows no errors. A failure found this way is a finding, not noise.

### Second run (2026-12-09, same machine, commit 5e9798f plus the extended tool)

Same setup, a fresh database with 500 patients, 20 providers, 50,000 synthetic audit rows and 20,000 synthetic HL7
rows. Each figure is one run; nothing here is a guarantee.

| Scenario | Result |
|---|---|
| Write mix, 8 clients, 20 s (create patient, create appointment, reschedule, cancel) | 6,880 requests, 344 per second, p50 23 ms, p95 28 ms, p99 30 ms, no errors, no unexpected 4xx; every operation p95 under 29 ms |
| Login latency, 4 clients x 25 successful logins (login limit raised) | p50 67 ms, p95 71 ms (Argon2 hashing dominates); all 200 |
| L6 paging, 100 rows per page | `/audit-logs`: 15 ms at offset 0, 14 ms at 1,000, 17 ms at 10,000, 29 ms at 49,900. `/hl7/messages`: 10 to 12 ms at every offset. Deep audit paging costs about twice the shallow cost at 50,000 rows; keyset paging is not shown to be needed at this size |
| L3-style soak, 9 windows of 20 s at 8 clients (3 minutes, not the 2 hours of the plan) | requests per second 491 to 533, p95 24.8 to 28.7 ms, first-to-last p95 ratio 0.98, no errors; PostgreSQL connections for the database 9 before and 9 after |

**Not valid:** the process memory sample in this run (about 4 MB) read the launcher process, not the server. A
separate run below corrected that. The three-minute soak is not the two-hour L3 run, which has not been done.

**Twenty-minute soak with a valid memory sample** (same machine and setup, later the same day, 14 rounds of 60 s of
read mix at 8 clients followed by 30 s of write mix at 4 clients, sampled every 30 s from the process that listens on
the port): resident memory 90.8 MB at the start, 93.3 MB at the end, maximum 93.6 MB, flat after the first minutes;
PostgreSQL connections for the database constant at 9; read p95 19.5 ms in the first round and 22.0 ms in the last;
write p95 12.3 to 12.5 ms; no errors and no unexpected 4xx in any round. Throughput was higher than in the earlier run
(about 610 to 674 reads per second against 563), so figures vary between runs on this machine by 10 to 20 percent.
Twenty minutes shows no growth trend; it does not rule out a slow leak that needs hours.

**The throughput drop with more clients (investigation).** Read mix, same server, 15 s runs:

| Configuration | Requests per second | p95 |
|---|---|---|
| pool 10, 8 clients | 563 | 24 ms |
| pool 10, 16 / 32 / 64 clients | 450 / 457 / 467 | 74 / 123 / 220 ms |
| pool 10, two generator processes of 16 | 456 in total | 122 ms each |
| pool 40, 32 clients | 569 | 89 ms |
| two server worker processes, pool 10 each, 32 clients | 858 | 67 ms |

Reading: throughput does not fall away beyond 8 clients; it plateaus near 450 to 470 per second while latency grows
with queueing. Two generator processes give the same total, so the load generator is not the limit. A larger pool
recovers most of the difference (569 per second at 32 clients), which points to waiting for a pool connection
(pool 10 plus 5 overflow against 32 clients) as the cause of the earlier drop, and a second server process raises
the ceiling by about half, which points to the single Python process (global interpreter lock) as the limit above
that. These are inferences from one machine; they were not confirmed with a profiler.

Decision: the API stays a **single worker process with the default pool** (5 plus 5 overflow). The larger pool
and the second worker were experiments only; no default changed. Reasons: the measured ceiling (about 450 requests
per second on a shared development machine, with the load generator on the same host) is far above this project's
stated demonstration load; the rate limiter keeps its counters in process memory, so a second worker would give
each worker its own budget and quietly multiply every limit (`docs/rate-limiting-design.md`); and the
pool is also what protects PostgreSQL's connection limit. Scaling out would need a shared limiter store first and
is recorded in the roadmap, not done.

## Fault injection (local)

| # | Fault | Expected |
|---|---|---|
| F1 | Stop the database | `/ready` 503 within about 2 s, `/health` 200, no process crash, recovery without restart when the database returns |
| F2 | Block the network to the database (drop packets) | requests fail within the connect, statement or pool timeouts; no unbounded hang |
| F3 | Hold a row lock | writes fail with the lock timeout, not hang |
| F4 | Exhaust the pool with slow queries | `/ready` 503, requests wait at most the pool timeout |
| F5 | Kill the API task | the platform replaces it; readiness gates traffic |
| F6 | Failing migration in the deploy pipeline | traffic unchanged |

Fault injection was run on 2026-12-09 on a **private temporary PostgreSQL 18 cluster** (own data directory and
port, removed afterwards; the shared local service was not touched), with one API process, pool size 2, no overflow,
pool and connect timeouts 3 s, default 5 s lock timeout.

| # | Observed |
|---|---|
| F1 database stopped (immediate shutdown) | `/ready` 503 after 2.0 s, then 503 at once for later probes; `/health` 200; API routes that need the database answered **500** after the 3 s connect timeout, and a login took 3 s. No crash |
| F1 database started again, API not restarted | `/ready` 200 and authenticated reads and logins worked again with no restart |
| Backend connections terminated by an administrator while the API was up | the next four requests all succeeded (the pool replaced the dead connection); `/ready` 200 |
| F3 table lock held on `patients` | a write failed with 500 after 5.0 s (the lock timeout) instead of hanging; `/ready` stayed 200 (it does not touch application tables); recovery was immediate when the lock was released |
| F4 pool exhausted by reads blocked behind a lock (6 requests, pool of 2) | `/ready` 503 after 2.0 s while the pool was held; `/health` 200; four blocked requests failed 500 at the 3 s pool timeout and two at the 5 s lock timeout; a request for another table waited about 2 s and then succeeded |

Findings from this run:

1. **Database outages and pool timeouts surfaced as HTTP 500**, not 503 with `Retry-After`. The "500"
   observations above are the behaviour *before* the change that followed: pool timeouts, failed connects and
   connections lost before a commit now return `503` with `Retry-After` (`docs/api.md`, "Temporary database
   unavailability"). Lock timeouts, statement timeouts and a connection lost during the commit deliberately stay
   `500`. The new behaviour is covered by tests (`tests/test_db_unavailable.py` and two cases in
   `tests/test_write_infrastructure.py` against a disposable database); the fault runs above were not repeated.
2. **`/ready` reports 503 during a lock pile-up** that exhausts the pool, so an orchestrator would take the instance
   out of rotation during contention. This is retained on purpose: readiness represents the application's ability
   to serve requests, not merely database uptime. A 503 from `/ready` therefore does not always mean the database
   is down; check pool use and blocking sessions (`docs/operations/runbooks.md`, R1).
3. Recovery after a database restart or killed connections needed no process restart.

F2 (packet drop), F5 (kill the API task in a container) and F6 (failing migration in a pipeline) are unperformed;
they need container tooling or a network layer that is not available here.

## Report

For each run: date, commit, environment shape, scenario, raw numbers, objective comparison, and
anything surprising. Failures are findings, not retries until green.
