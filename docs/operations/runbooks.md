# Runbooks for the local stack

Status: **written, not drilled.** The commands follow `docs/deployment/local-deployment.md` and the fault-injection
observations in `load-and-fault-testing.md`. Container commands have not been run (no container tooling yet); the
database behaviours they rely on were observed on a private PostgreSQL cluster. Use the template in
`runbooks-and-incident-templates.md` to record the first real drill of each runbook ("Last exercised: never").

## R1. `/ready` returns 503

1. `curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/api/health` - 200 means the API process is up and the problem is the database path; anything else is R2.
2. `docker compose ps` - is `db` healthy? If not: `docker compose logs --tail 50 db`.
3. Database up but `/ready` still 503: the pool may be held by blocked queries. Look for sessions waiting on locks:
   `docker compose exec -T db psql -U postgres -d medibridge -c "select pid, state, wait_event_type, left(query,60) from pg_stat_activity where datname='medibridge' and state <> 'idle'"`.
   A long-lived `idle in transaction` session is the usual cause; terminating it frees the pool
   (`select pg_terminate_backend(<pid>)`). Observed locally: a held table lock made writes fail at the 5 s lock timeout and made `/ready` 503 once the pool was held.
4. After the cause is removed `/ready` recovers on its own; no API restart is needed (observed after a database restart and after killed connections).
5. Credentials changed? The API logs a connection failure; fix the secret and `docker compose up -d api`.

Expected behaviour to confirm, not to "fix": during a database outage API routes that need the database return **503 with `Retry-After`** (after the connect or pool timeout), and `/health` stays 200. A 500 during an outage points to something else, or to a connection lost during a commit (outcome unknown; check the record before retrying the write). `/ready` also fails while the pool is held, even if PostgreSQL is up: readiness means "can serve requests".

## R2. API process down or restarting

`docker compose ps api`, `docker compose logs --tail 100 api`. A start-up configuration error (missing secret, bad
`TRUSTED_PROXY_IPS`, wrong `DB_*`) is printed once and the container exits. Fix the cause, then `docker compose up -d api`.

## R3. Failed migration

`migrate` exits non-zero and the API does not start (by design). `docker compose logs migrate` shows the error.
Do not edit the schema by hand. Fix forward with a new revision; there is no downgrade. If the cause is a wrong
`expected_database` argument, the tool refuses to run and changes nothing.

## R4. Restore a backup

Follow section 7 of `local-deployment.md` (restore into a **new** database, verify row counts and `alembic current`,
re-apply the database permissions, then set `MEDIBRIDGE_DB`, keep the old database until verified). Exercised in containers on 2026-12-09, including starting the
application on the restored copy.

## R5. Secret exposure or rotation

Compose does not notice that a secret file changed: `docker compose up -d` leaves the container running with the old
value. Every rotation therefore ends with `--force-recreate`. (Add `--env-file deploy/demo.env` to each command if the
demonstration database is in use.)

**JWT signing key** (everyone is signed out):

```powershell
Remove-Item secrets/jwt_secret_key
python scripts/make_local_secrets.py
docker compose up -d --wait --force-recreate api
```

**A database password** (here the application role; the same for `medibridge_migrator` with its own file):

```powershell
Remove-Item secrets/db_app_password
python scripts/make_local_secrets.py
"ALTER ROLE medibridge_app PASSWORD '$(Get-Content secrets/db_app_password -Raw)';" | docker compose exec -T db psql -U postgres -q
docker compose up -d --wait --force-recreate api
```

Verify that an old token is refused (after a JWT rotation) and that sign-in works, then review `docker compose logs web`
for unexpected access during the exposure window. Exercised in containers on 2026-12-09.

## R6. Login flood (429 answers on `/auth/login`)

Confirm it is a flood and not one locked-out user: the 429 body is fixed and `Retry-After` is 60. The stack is bound to
`127.0.0.1`, so an outside source is not expected; check whether a script on this machine is looping. Do not lower the limits.
If every user shares one bucket, `TRUSTED_PROXY_IPS` does not list the web proxy (`172.28.0.10` or `172.28.0.0/24`).

## R7. Disk full

`docker system df`; remove unused images and build cache with `docker system prune` (asks first). Never prune volumes
without a backup: `docker compose down -v` and `docker volume prune` delete the database.
