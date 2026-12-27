# Runbooks for the local stack

Status: **each runbook was exercised once on the local container stack on 2026-12-09** by the same automation that
wrote it, on one Windows machine with Docker Desktop. R7 was exercised only as far as reading disk use; nothing was
deleted and no disk was filled. No person other than the author has followed these steps. Record later drills with the
template in `runbooks-and-incident-templates.md`.

With the demonstration database, add `--env-file deploy/demo.env` to every `docker compose` command and use
`medibridge_synth` where a command names the database `medibridge`.

## Start, stop and status

```
docker compose up -d --wait        # start, or apply a change
docker compose ps                  # status
docker compose logs --tail 100 api # logs of one service
docker compose stop                # stop, keep containers and data
docker compose down                # remove containers and networks, keep data
```

Add `-f compose.yaml -f compose.observability.yaml` to include monitoring. `down -v` also deletes the data volumes.

## R1. `/ready` returns 503

1. `curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/api/health` - 200 means the API process is up and the problem is the database path; anything else is R2.
2. `docker compose ps` - is `db` healthy? If not: `docker compose logs --tail 50 db`.
3. Database up but `/ready` still 503: the pool may be held by blocked queries. Look for sessions waiting on locks:
   `docker compose exec -T db psql -U postgres -d medibridge -c "select pid, state, wait_event_type, left(query,60) from pg_stat_activity where datname='medibridge' and state <> 'idle'"`.
   A long-lived `idle in transaction` session is the usual cause; terminating it frees the pool
   (`select pg_terminate_backend(<pid>)`). Observed locally: a held table lock made writes fail at the 5 s lock timeout and made `/ready` 503 once the pool was held.
4. After the cause is removed `/ready` recovers on its own; no API restart is needed (observed after a database restart and after killed connections).
5. Credentials changed? The API logs a connection failure; fix the secret and `docker compose up -d --force-recreate api`.

To find the session that is blocking the others:
`select pid, state, left(query,60) from pg_stat_activity where pid in (select unnest(pg_blocking_pids(pid)) from pg_stat_activity)`.
In the drill a held table lock made `/ready` 503 within about 10 s while `/health` stayed 200; ending the blocker
restored both. Of 40 reads queued behind it, 30 succeeded and 10 got a 500 at the lock timeout.

**A frozen database** (paused or hung, connections still open) behaves differently from a stopped one: a request that
already holds an open connection gets no answer until the proxy gives up with **504** after 35 s, while later requests
get 503 after the 10 s connect timeout. Nothing in the API bounds a read on a live TCP connection.

Expected behaviour to confirm, not to "fix": during a database outage API routes that need the database return **503 with `Retry-After`** (after the connect or pool timeout), and `/health` stays 200. A 500 during an outage points to something else, or to a connection lost during a commit (outcome unknown; check the record before retrying the write). `/ready` also fails while the pool is held, even if PostgreSQL is up: readiness means "can serve requests".

## R2. API process down or restarting

`docker compose ps api`, `docker compose logs --tail 100 api`. A start-up configuration error (missing secret, bad
`TRUSTED_PROXY_IPS`, wrong `DB_*`) stops the process; the restart policy starts it again, so `ps` shows `Restarting`
and the same error repeats in the log. The proxy answers 502 meanwhile. Fix the cause, then
`docker compose up -d --wait api`.

## R3. Failed migration

`migrate` exits non-zero and the API does not start (by design). `docker compose logs migrate` shows the error.
Do not edit the schema by hand. Fix forward with a new revision; there is no downgrade. If the cause is a wrong
`expected_database` argument, the tool refuses to run and changes nothing. In the drill a failing `migrate` made
`up` exit 1 and left the running API and web containers serving as before.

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
In this stack every browser and script on the host reaches nginx from the same Docker gateway address, so they
**share one login bucket**: during a flood a correct sign-in from this machine is refused too. Signed-in sessions keep
working. Wait 60 s after the loop stops. (If clients on different addresses also share a bucket, `TRUSTED_PROXY_IPS`
does not list the web proxy, `172.28.0.10`.)

## R7. Disk full

`docker system df` shows images, containers, volumes and build cache for **everything on this machine**, not only
MediBridge. Remove only what you recognise: `docker image ls` and `docker image rm <name>` for old MediBridge images.
Avoid `docker system prune` and `docker volume prune`, which also remove other projects' resources. `docker builder
prune` clears the shared build cache; the next build is then slower. `docker compose down -v` deletes the database, so
back up first. Containers use Docker's `local` log driver, which rotates logs by default.

## R8. Roll back a release

1. Note the commit that is running (`git rev-parse HEAD`) and take a backup (R4).
2. Check out the previous commit, or open it as a separate worktree.
3. `docker compose up -d --build --wait`.
4. Confirm `/api/ready` and sign in.

These steps work only while both releases have the same schema head. There is no downgrade, and the older release's
`migrate` step refuses a newer revision, so a plain `up` fails at step 3. **The failed `up` also leaves the
application unreachable**, so decide which path applies first.

### Across migration `0004_hl7_message_digest`

The schema change is one nullable column, and the previous release's API works with it. Only its `migrate` step
refuses. Roll back the application and leave the database alone:

```
git checkout <previous commit>
docker compose up -d --build --no-deps --wait api web
```

`db` must already be running. Every write made since the upgrade is kept, and no restore is needed. Until you roll
forward again:

- Do not run a plain `docker compose up` on the old checkout: it runs `migrate` and fails.
- The previous release's behaviour is back, including what the newer one corrected (see "Compatibility with the
  previous release" in `interoperability.md`). Pause HL7 senders if that matters.
- A reused control ID with different content is answered as a duplicate again. Messages recorded during this time
  have no digest, so this stays true for them after rolling forward.

Roll forward with `git checkout <newer commit>` and `docker compose up -d --build --wait`. Prefer fixing forward to
rolling back. Rehearsed on 2026-12-27 in an isolated copy of the stack with synthetic data.

### Across migration `0005_source_identity`

The migration only adds tables, so the previous API starts. **It must not receive any HL7 message.** It
knows no namespaces or sender bindings, accepts HL7 from every admin and clinician account, and looks
identifiers up as unscoped only, so an `ADT^A04` for any patient with a scoped identifier (registered or
reconciled since the upgrade) creates a second record. Switching off feed accounts is not enough,
because any clinician can submit. Switch intake off at the proxy **first**, and roll back the API alone:

Stay on the current checkout: the running proxy mounts a file from it, and checking out an older commit
over it stops the proxy from restarting. Put the previous release in a second worktree and build only the
API from it (bash; in PowerShell set `$env:PREVIOUS_RELEASE` first):

```
git worktree add ../medibridge-previous <previous commit>
docker compose -f compose.yaml -f compose.hl7-off.yaml up -d --no-deps --wait web
PREVIOUS_RELEASE=../medibridge-previous docker compose -f compose.yaml -f compose.hl7-off.yaml \
    -f compose.rollback.yaml up -d --build --no-deps --wait api
```

Check that `POST /api/hl7/adt` answers 503 before and after. Do not run a plain `up` while rolled back: it
would let intake through to a release that must not receive it. Senders keep their messages and send them
again after roll-forward, which is `docker compose up -d --build --wait` from the current checkout; that
also switches intake back on.

After rolling forward, look for values held both ways; each needs investigation, and HL7 messages for
it are refused until it is resolved:

```
SELECT u.value, u.patient_id AS unscoped_patient, s.patient_id AS scoped_patient, s.system
FROM patient_identifiers u JOIN patient_identifiers s ON s.value = u.value AND s.system <> u.system
WHERE u.system = 'https://medibridge.example.org/mrn';
```

The query compares stored text only. The previous code can store the same MRN in another form (another
PID-3 repetition, or an escape left undecoded), so also check by hand every patient created while
rolled back.

After upgrading to `0005`, no HL7 message is accepted until each sender is configured (see "Patient
identity" in `interoperability.md`). Check every later migration.

### Across migration `0006_hl7_message_store`

The migration only adds tables, so the previous API works on the newer schema and records nothing in them.
Rolling back only this far needs no intake switch: run `git checkout <previous commit>` and
`docker compose up -d --build --no-deps --wait api web`. Messages handled while rolled back have no record.
The `0005` steps above apply only when rolling back past `0005`. Rehearsed on 2026-12-27 in an isolated copy
of the stack, rolling back the API alone.

### Across migration `0007_interface_credentials`

The previous API works on the newer schema, so the `0006` command applies. It has no
`/hl7/interface/adt` (credential senders get an error and must hold their messages) and it accepts account
tokens even for interfaces marked `require-credential`.

### Restoring a backup

Restore only if the data itself is wrong. Take a backup before every upgrade that adds a migration (R4). The
recovery point is that backup: **everything written after it is lost**, including patients, audit events and tracked
control IDs, so a message from that period that is sent again is applied as new. Follow section 7 of
`local-deployment.md` to restore into a new database with the previous release checked out, and check row counts and
`alembic current` before using it.

In the drill, rebuilding the previous build and
returning took about 20 s each with a warm build cache; a first build takes longer.

### Across migration `0008_hl7_payload_store`

The change adds one empty table. The previous release runs on the new schema and stores no payload,
and nothing expires the stored ones while it runs. If they should not outlive the rollback, run
`HL7_PAYLOAD_DAYS=0 docker compose up -d --no-deps --wait api`, then before rolling back
`docker compose run --rm api python hl7_sources.py --database medibridge purge-payloads --all --reason "rollback"`.
Backups taken after the upgrade, including the one taken for the rollback, can contain payloads.
Not rehearsed in the Compose stack.

### Across migration `0009_hl7_event_order`

The change adds an off-by-default column and an empty table. The previous release runs on the new
schema and applies updates in arrival order, **including for interfaces with ordering on**: hold
those senders' intake while it runs. Not rehearsed in the Compose stack.
