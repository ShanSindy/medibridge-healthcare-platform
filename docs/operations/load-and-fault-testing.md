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
`read-mix`, `login-burst` and `concurrent-writers`. Usage is in its docstring. For sustained runs raise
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

## Fault injection (local)

| # | Fault | Expected |
|---|---|---|
| F1 | Stop the database | `/ready` 503 within about 2 s, `/health` 200, no process crash, recovery without restart when the database returns |
| F2 | Block the network to the database (drop packets) | requests fail within the connect, statement or pool timeouts; no unbounded hang |
| F3 | Hold a row lock | writes fail with the lock timeout, not hang |
| F4 | Exhaust the pool with slow queries | `/ready` 503, requests wait at most the pool timeout |
| F5 | Kill the API task | the platform replaces it; readiness gates traffic |
| F6 | Failing migration in the deploy pipeline | traffic unchanged |

F1 and F4 were exercised locally on a disposable database by `tests/test_readiness.py` and a
real-backend run; the rest are unperformed.

## Report

For each run: date, commit, environment shape, scenario, raw numbers, objective comparison, and
anything surprising. Failures are findings, not retries until green.
