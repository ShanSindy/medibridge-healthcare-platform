# First-run container verification procedure

> Since this run, revision `0004_hl7_message_digest` became the schema head. Where a step below expects
> `0003_appointment_version`, a current checkout reports `0004_hl7_message_digest`. The recorded results are unchanged.

Status: **run on 2026-12-09 and 2026-12-10; results in section 17.** The "Expected" lines were written without a container engine.
Where the run showed that a line described the tools wrongly, it was corrected and section 17 says so. In any later
run a difference is a finding: record it, do not adjust the expectation to match. Prerequisites and installation are in `windows-docker-setup.md`; the
design is in `local-deployment.md`; the static review that preceded this is `static-review.md`.

Cost: $0. Nothing here needs an account, a card or a cloud service. If any step asks for payment, stop.

Commands are for **Windows PowerShell 5.1** (the maintainer's shell) from the repository root, using `curl.exe`
(not the `curl` alias). Two PowerShell 5.1 habits are avoided on purpose: `>` redirection writes text, so it corrupts
a binary backup (files are copied with `docker compose cp` instead), and double quotes inside a quoted native
argument are stripped (so in-container commands use single-quoted strings without inner double quotes).

## 0. Rules for the run

1. **Isolation.** The stack publishes only `127.0.0.1:8080` (and, with the overlay, `127.0.0.1:3000`). It does not
   publish PostgreSQL, so it cannot touch the PostgreSQL service on the host, and it has its own data volume
   (`medibridge_pgdata`). Do not point the containers at a host database, do not copy `.env` or `.env.test` into
   the build, and do not run any test suite against the container database.
2. **Secrets.** Never print a secret value. Commands below read secrets inside the container, or check only that a
   file exists and its length. Do not paste `secrets\*` files, `docker compose config` output with environment
   expanded, or `docker inspect` output into an issue or chat without checking it first.
3. **Destruction.** Only steps 15 and 16 delete data (`down -v`). Never run `docker system prune` or delete
   volumes you did not create. Take the backup in step 13 first.
4. **Record as you go.** Section 17 is a results table. Copy command output into a local log, with secrets removed.
5. **Stop on a surprise.** A security check that does not behave as expected (a port reachable that should not be,
   a header missing, a privileged user) is a stop-and-record event, not something to fix on the spot.

## 1. Preconditions

```powershell
docker version                       # client and server both listed
docker compose version               # v2.x
git status --short                   # clean apart from known untracked files
git rev-parse HEAD                   # write this commit id in the log
Get-NetTCPConnection -LocalPort 8080,3000 -State Listen -ErrorAction SilentlyContinue   # nothing listening
```

Expected: engine running, ports 8080 and 3000 free. If something else uses a port, stop it or change nothing and
record the conflict.

## 2. Static pre-flight (nothing is started)

```powershell
python scripts/make_local_secrets.py
docker compose config --quiet
docker compose -f compose.yaml -f compose.observability.yaml config --quiet
```

Expected: the script prints `created secrets/<name>` four times on the first run and nothing is overwritten on a
second run; both `config --quiet` calls exit 0 with no output. `config` does not check that secret files exist, so
create `secrets\grafana_admin_password` (see `docs/operations/observability-local.md`) before starting the overlay.

```powershell
(Get-ChildItem secrets).Name
(Get-ChildItem secrets | Select-Object Name, Length | Format-Table | Out-String)
```

Expected: `db_superuser_password`, `db_migrator_password`, `db_app_password` (32 bytes each) and `jwt_secret_key`
(64 bytes). Do not open them.

Build-context check: the image must not contain local files that are meant to stay out.

```powershell
docker compose build api web migrate
docker compose run --rm --no-deps --entrypoint sh api -c 'ls -a /app | grep -E "^(\.env|secrets|backups|tests|frontend|verify_user_creation\.py|test_audit_manual\.py)$"; echo "exit=$?"'
```

Expected: the three builds succeed; the listing prints nothing and `exit=1` (grep found none). Any name printed is a
build-context leak: stop.

## 3. Start the stack

```powershell
docker compose up -d --build
docker compose ps
```

Expected within about two minutes: `db` healthy; `migrate` and `post-migrate` exited with code 0 (`docker compose ps -a`);
`api` healthy; `web` healthy. If the first start fails, run `docker compose logs --tail 80 <service>` and record it.

```powershell
docker compose logs migrate
docker compose logs db --tail 40
```

Expected: the migrate log is empty on success and holds no traceback (step 4 checks the revision); the database log shows the init script creating the two roles, once, on the first start only.

## 4. Migration checks

```powershell
docker compose exec -T db psql -U postgres -d medibridge -tAc 'select version_num from alembic_version'
docker compose run --rm migrate alembic -x expected_database=medibridge current
docker compose run --rm migrate
```

Expected: `0003_appointment_version` (the head; `alembic/versions` has `0001_baseline`, `0002_credentials_version`, `0003_appointment_version`); `current` prints the same revision
marked `(head)`; the last command re-runs the upgrade and changes nothing (idempotent). Then the safeguard:

```powershell
docker compose run --rm migrate alembic -x expected_database=not_this_one upgrade head
echo "exit=$LASTEXITCODE"
```

Expected: a refusal naming the mismatch, non-zero exit, and no change to the schema (re-run the first command above:
still `0003_appointment_version`). The migration tool must not run without a matching `expected_database`.

## 5. Application smoke test

```powershell
curl.exe -s -i http://127.0.0.1:8080/api/health
curl.exe -s -i http://127.0.0.1:8080/api/ready
curl.exe -s -o NUL -w "%{http_code}\n" http://127.0.0.1:8080/
curl.exe -s -o NUL -w "%{http_code}\n" http://127.0.0.1:8080/some/client/route
curl.exe -s -o NUL -w "%{http_code}\n" http://127.0.0.1:8080/api/patients
```

Expected: `200 {"status":"healthy",...}`; `200 {"status":"ready"}`; `200` for the page; `200` for an unknown client route
(it falls back to `index.html`); `401` for an unauthenticated API route.

Create the first administrator (interactive: the password is typed twice, never on the command line):

```powershell
docker compose run --rm -it api python provision_user.py --database medibridge --username <name> --email <name>@example.org --role admin --confirm-admin
```

Expected: the user is created. If the tool refuses because of how it detects its environment, record the exact
message; it was written for host use and this is its first run in a container. Then open `http://127.0.0.1:8080`,
sign in, create one **synthetic** patient, and open the audit log page. Expected: the patient appears, and the audit
log shows the create event. Use no real personal data anywhere.

## 6. Response headers

```powershell
curl.exe -s -D - -o NUL http://127.0.0.1:8080/
curl.exe -s -D - -o NUL http://127.0.0.1:8080/api/health
```

Expected on `/` (from `deploy/nginx/security-headers.conf`): `Content-Security-Policy` beginning
`default-src 'self'` and ending `frame-ancestors 'none'`; `X-Content-Type-Options: nosniff`; `Referrer-Policy:
no-referrer`; `X-Frame-Options: DENY`; `Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=()`;
`Cache-Control: no-cache`; `Server: nginx` **without a version number**. Expected absent: `Strict-Transport-Security`
(the stack is plain HTTP on loopback), `X-Powered-By`.

Expected on `/api/health`: the API's own `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options` and
`Content-Security-Policy` (`http_policy.py`); no nginx static-site CSP.

```powershell
$asset = (curl.exe -s http://127.0.0.1:8080/ | Select-String -Pattern '/assets/[^"]+' -AllMatches).Matches[0].Value
curl.exe -s -D - -o NUL "http://127.0.0.1:8080$asset"
```

Expected: `200`, `Cache-Control: public, max-age=31536000, immutable`, and the same five security headers (nginx
`add_header` does not inherit into a location that sets its own, which is why each location includes the file).
Browser console check: open the page with developer tools; there must be no Content-Security-Policy violation
messages.

## 7. Database roles

```powershell
docker compose cp deploy/checks/app-role.sql db:/tmp/app-role.sql
docker compose exec db sh -c 'PGPASSWORD=$(cat /run/secrets/db_app_password) psql -h 127.0.0.1 -U medibridge_app -d medibridge -f /tmp/app-role.sql'
docker compose exec db rm /tmp/app-role.sql
```

Expected (the file labels each result): `medibridge_app | medibridge`; `f f f f`; privileges `t t t t` then `f`;
`alembic_version` `t f f f`; then five `ERROR:` lines (permission denied, or must be owner). Anything else (a
superuser, a `t` where `f` is expected, a statement that succeeds) is a high-severity finding.

```powershell
docker compose exec db sh -c 'PGPASSWORD=wrong psql -h 127.0.0.1 -U medibridge_app -d medibridge -c "select 1"'
docker compose exec db sh -c 'psql -h 127.0.0.1 -U postgres -d medibridge -c "select 1"'
```

Expected: the first fails authentication. The second is a control: over TCP the superuser also needs its password,
so it should fail too; the superuser works only over the local socket (`psql -U postgres` with no `-h`). Record
which behaviour you see.

## 8. Network isolation and ports

```powershell
curl.exe -s -o NUL -w "%{http_code}\n" --max-time 5 http://127.0.0.1:8000/health
Test-NetConnection 127.0.0.1 -Port 5432 -InformationLevel Quiet
Test-NetConnection 127.0.0.1 -Port 8000 -InformationLevel Quiet
docker compose port web 8080
Get-NetTCPConnection -LocalPort 8080 -State Listen | Select-Object LocalAddress, LocalPort
```

Expected: `000` (connection refused) for the API port; `False` and `False` for 5432 and 8000 (if `5432` is `True`,
that is the host's own PostgreSQL, not the stack: confirm with `docker compose ps` that `db` lists no published
port); `127.0.0.1:8080`; the listener address `127.0.0.1` (Docker Desktop may also show `::1`). It must not be
`0.0.0.0` or `::`. From another device on your network the page must not load.

Egress from the internal network:

```powershell
docker compose exec api python -c 'import urllib.request; urllib.request.urlopen("http://example.com", timeout=5)'
docker compose exec -T db sh -c 'getent hosts example.com || echo "no name resolution"'
```

Expected: the first raises a connection or name-resolution error (the `backend` network is `internal`); the second
prints `no name resolution`. `web` is on `edge` by design, so it is not tested for egress.

## 9. Container hardening

```powershell
docker compose exec api id
docker compose exec api sh -c 'touch /app/zz 2>&1; touch /tmp/zz && echo tmp-writable'
docker compose exec api sh -c 'grep -E "^(CapEff|CapPrm|NoNewPrivs)" /proc/1/status'
docker compose exec web id
docker compose exec web sh -c 'touch /usr/share/nginx/html/zz 2>&1; touch /tmp/zz && echo tmp-writable'
docker inspect --format '{{.Name}} ReadOnly={{.HostConfig.ReadonlyRootfs}} CapDrop={{.HostConfig.CapDrop}} SecOpt={{.HostConfig.SecurityOpt}}' (docker compose ps -q api web migrate)
```

Expected: `api` runs as `uid=10001` (not root); writing under `/app` fails with `Read-only file system`;
`/tmp` is writable; `CapEff` and `CapPrm` are all zeros; `NoNewPrivs: 1`; the nginx process runs as a non-root
user; `ReadOnly=true`, `CapDrop=[ALL]`, `SecOpt=[no-new-privileges:true]` for each. `db` and `post-migrate` are
not read-only by design (PostgreSQL writes to its data directory).

## 10. Client address, trusted proxy and rate limiting

The API trusts `X-Forwarded-For` only from the proxy's fixed address `172.28.0.10`, and nginx replaces the header.

```powershell
1..12 | ForEach-Object { curl.exe -s -o NUL -w "%{http_code} " -X POST -d "username=nobody&password=wrong-$_" -H "X-Forwarded-For: 10.9.8.$_" http://127.0.0.1:8080/api/auth/login }
```

Expected: ten `401` and then `429` for the rest, in spite of a different spoofed `X-Forwarded-For` on every
request, because nginx overwrites it with the real client address. If every response is `401`, spoofed values are
reaching the API: high-severity finding. Wait 60 seconds before continuing, or the next steps may be limited too.

## 11. Failure behaviour (this includes the new 503 mapping)

Needs a token: sign in through the page's network tab, or `curl.exe -s -X POST -d "username=<name>&password=<pw>" http://127.0.0.1:8080/api/auth/login`
(the password is typed into your own shell history; use the browser if that matters). Put the token in
`$env:TOKEN` for this section only and clear it afterwards (`Remove-Item Env:TOKEN`).

```powershell
docker compose stop db
Start-Sleep -Seconds 3
curl.exe -s -i http://127.0.0.1:8080/api/ready
curl.exe -s -i -H "Authorization: Bearer $env:TOKEN" http://127.0.0.1:8080/api/patients
curl.exe -s -i http://127.0.0.1:8080/api/health
docker compose start db
Start-Sleep -Seconds 15
curl.exe -s -o NUL -w "%{http_code}\n" http://127.0.0.1:8080/api/ready
curl.exe -s -o NUL -w "%{http_code}\n" -H "Authorization: Bearer $env:TOKEN" http://127.0.0.1:8080/api/patients
docker compose ps api
```

Expected: `/api/ready` `503 {"status":"unavailable"}`; the patients request `503` with
`{"detail":"Service temporarily unavailable"}` and a `Retry-After` header, within about 3 seconds; `/api/health`
`200`; after the database returns, `200` and `200` with no API restart (`docker compose ps api` shows the same uptime
and no restart count). A `500` for the patients request would mean the 503 mapping does not apply to this failure
shape: record the exact status and the `api` log line.

```powershell
docker compose logs --tail 20 api
```

Expected: one fixed line `database unavailable reason=... method=GET route=/patients` (or the unexpected-error
line if it was a `500`), and no host name, password or SQL text anywhere.

## 12. Observability overlay (optional; run after steps 1 to 11 pass)

```powershell
python -c "import secrets,pathlib; p=pathlib.Path('secrets/grafana_admin_password'); p.exists() or p.write_text(secrets.token_hex(16))"
docker compose -f compose.yaml -f compose.observability.yaml up -d
docker compose -f compose.yaml -f compose.observability.yaml ps
curl.exe -s -o NUL -w "%{http_code}\n" http://127.0.0.1:3000/api/health
docker compose -f compose.yaml -f compose.observability.yaml exec prometheus wget -qO- http://127.0.0.1:9090/api/v1/targets
docker compose -f compose.yaml -f compose.observability.yaml exec grafana wget -T 5 -qO- http://example.com
```

Expected: all services running and `grafana-proxy` healthy; Grafana health `200`; Prometheus lists the four probe
targets, each `"health":"up"`; the last command fails (Grafana is on the internal network only). Sign in at
`http://127.0.0.1:3000` as `admin` with the generated password; Connections, Data sources, Prometheus, "Save & test"
reports success. Then:

```powershell
docker compose -f compose.yaml -f compose.observability.yaml stop api
```

Expected: after about three minutes the `NotReady` alert shows as firing (Prometheus `/alerts`, or Grafana's
alerting view reading the Prometheus rules); `docker compose ... start api` and it resolves. If a container exits at
start, `logs` names the setting it rejected: the image tags are newer than the configuration was written for.

## 13. Backup

```powershell
New-Item -ItemType Directory -Force backups | Out-Null
docker compose exec -T db pg_dump -U postgres -Fc medibridge -f /tmp/medibridge.dump
docker compose cp db:/tmp/medibridge.dump backups/medibridge-first-run.dump
docker compose exec -T db rm /tmp/medibridge.dump
(Get-Item backups/medibridge-first-run.dump).Length
docker compose exec -T db psql -U postgres -d medibridge -tAc 'select (select count(*) from patients), (select count(*) from users), (select count(*) from audit_logs)'
```

Expected: a non-zero file size (tens of kilobytes); the row counts, which you write down. `backups/` is git-ignored.

## 14. Restore into a new database (never over the live one)

```powershell
docker compose cp backups/medibridge-first-run.dump db:/tmp/restore.dump
docker compose exec -T db psql -U postgres -c 'CREATE DATABASE medibridge_restore OWNER medibridge_migrator'
docker compose exec -T db psql -U postgres -c 'REVOKE ALL ON DATABASE medibridge_restore FROM PUBLIC'
docker compose exec -T db psql -U postgres -c 'GRANT CONNECT ON DATABASE medibridge_restore TO medibridge_migrator, medibridge_app'
docker compose exec -T db pg_restore -U postgres --exit-on-error -d medibridge_restore /tmp/restore.dump
docker compose exec -T db psql -U postgres -d medibridge_restore -tAc 'select version_num from alembic_version'
docker compose exec -T db psql -U postgres -d medibridge_restore -tAc 'select (select count(*) from patients), (select count(*) from users), (select count(*) from audit_logs)'
docker compose exec -T db psql -U postgres -d medibridge_restore -tAc "select tablename, tableowner from pg_tables where schemaname='public' order by 1 limit 5"
docker compose exec -T db psql -U postgres -d medibridge_restore -tAc "select has_table_privilege('medibridge_app','patients','SELECT'), has_table_privilege('medibridge_app','alembic_version','UPDATE')"
```

Expected: `pg_restore` exits 0 with no error output; version `0003_appointment_version`; the three counts equal the live database's;
owners are `medibridge_migrator`; privileges `t|f`. (The last two commands use double quotes inside a single
PowerShell argument; if PowerShell 5.1 mangles them, run the SQL from an interactive `psql` session instead.)
Then remove the scratch database and file:

```powershell
docker compose exec -T db psql -U postgres -c 'DROP DATABASE medibridge_restore'
docker compose exec -T db rm /tmp/restore.dump
```

Optional end-to-end check (changes only the API container's database name for the test): override `DB_NAME` to
`medibridge_restore` for `api`, confirm `/api/ready` is 200 and the patient list matches, then restore the setting.
Skip this if it would mean editing `compose.yaml`; the counts and ownership checks above are the required ones.

## 15. Recovery without data loss

```powershell
docker compose down
docker compose up -d
docker compose ps
docker compose exec -T db psql -U postgres -d medibridge -tAc 'select count(*) from patients'
```

Expected: the stack stops and starts again from the repository alone; `migrate` finds the schema at head and changes
nothing; the patient count equals the one in step 13; you can still sign in.

## 16. Rebuild from nothing, then restore the backup (destructive: after step 13 only)

```powershell
docker compose down -v
docker compose up -d --build
docker compose exec -T db psql -U postgres -d medibridge -tAc 'select count(*) from patients'
```

Expected: an empty database, roles recreated by the init script, migrations applied (`0003_appointment_version`), count `0`. This is
acceptance criterion 7 of `local-deployment.md`. Restore the backup into a new database as in step 14 (it proves the
backup is usable on a fresh stack), check the counts, drop the scratch database, then:

```powershell
docker compose down
```

## 17. Results (2026-12-09; steps 15 and 16 on 2026-12-10)

Windows 11 Home, Docker Desktop 4.102.0, Engine 29.10.1, Compose v5.8.1, `linux/amd64`. Run by automation; no person
observed it. Raw logs are kept outside the repository. "Fixed" means the defect was corrected and the step repeated.

| Step | Check | Observed | Result |
|---|---|---|---|
| 2 | secrets and config | four files; `config` exits 0, also for the overlay without its secret | pass; expectation corrected |
| 2 | builds and image contents | web image did not build (ignore file); API image contained development files | two findings, fixed |
| 3 | start | database healthy, `migrate` and `post-migrate` exit 0, API and web healthy; `migrate` logs nothing | pass; expectation corrected |
| 4 | migration state and refusal | `0003_appointment_version`; wrong database name refused; `alembic current` crashed | one finding, fixed |
| 5 | smoke and accounts | 200, 200, 200, 200, 401; accounts created by `provision_user` code with the password on standard input | pass. **The interactive prompt itself was not run** |
| 6 | headers | the five headers on pages and assets, API policy on `/api`, `Server: nginx` without version, no HSTS | pass |
| 7 | roles | `medibridge_app`, no elevated attributes, five refusals; a wrong password was at first accepted over loopback | one finding, fixed |
| 8 | ports and egress | only `127.0.0.1:8080`; network address refused; API and database have no outbound network; web could reach the database | one finding, fixed |
| 9 | hardening | API and web non-root, read-only root, no capabilities, `NoNewPrivs`; database container writable and starting as root, by design | pass |
| 10 | forged forwarded header | 429 after ten attempts | pass |
| 11 | database stopped and started | 503 with `Retry-After` at once, `/health` 200, recovery in about 1 s without API restart | pass |
| 12 | monitoring | five targets up; Grafana has no egress and refuses anonymous and default credentials; alerts fired and cleared; data source checked by querying the dashboard panels, not by the "Save & test" button | pass |
| 13 to 14 | backup and restore | counts, schema version, ownership and privileges match; the application then refused to start on the copy | one finding, fixed |
| 15 to 16 | down, up, rebuild | after `down` and `up`, the same counts and a successful sign-in; after `down -v`, an empty database at `0003_appointment_version`; the backup restored into a new database with matching counts, ownership and privileges. One volume survived `down -v`: `post-migrate` was leaving an anonymous volume behind | one finding, fixed |

What a pass does and does not show: it shows this configuration starts and behaves as described on one Windows
machine with one Docker Desktop version. It is not a penetration test, a performance test, or proof of anything
about a production environment, and it does not change the README's statement that verification is primarily
automated and AI-assisted rather than independently human-verified.
After a later run, update `local-deployment.md` section 8 with the observed facts.
