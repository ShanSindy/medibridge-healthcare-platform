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
