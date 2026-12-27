# Local deployment (Docker Compose)

Target of ADR 0005. Everything runs on one machine at zero cost. Read section 8 first: it states what
has and has not been verified.

## 1. Run it

Prerequisites are in `tooling-checklist.md`. Then, from the repository root:

```
python scripts/make_local_secrets.py     # once; writes ./secrets/ (git-ignored), never overwrites
docker compose up --build                # builds three images, initialises the database, starts everything
```

Open `http://127.0.0.1:8080`. Stop with `docker compose down` (data is kept in the `pgdata` volume);
`docker compose down -v` deletes the data.

**Restarts.** The long-running services use `restart: on-failure`: a crashed container is started again, and
after a clean stop of the Docker daemon the stack is normally not started again; start it with
`docker compose up -d`. This is not a guarantee. A container that exited with an error, or was running when
the daemon or the machine stopped abruptly, may still be started with the daemon. Run `docker compose stop`
before shutting down to make that unlikely. Containers created before this setting keep their old policy
until they are recreated.

Create the first account, interactively (the tool refuses a non-interactive terminal):

```
docker compose run --rm -it api python provision_user.py --database medibridge --username <name> --email <email> --role admin --confirm-admin
```

## 2. Architecture

```mermaid
flowchart LR
  browser([Browser on this machine]) -- "http://127.0.0.1:8080" --> web
  subgraph edge[edge network]
    web[web: nginx, static site and /api proxy]
  end
  subgraph backend[backend network: internal, no internet]
    web -- "/api/* (prefix removed)" --> api[api: uvicorn + FastAPI]
  end
  subgraph data[data network: internal, no internet]
    api -- "app role" --> db[(db: PostgreSQL 18)]
    migrate[migrate: alembic, migrator role] --> db
    post[post-migrate: psql] --> db
  end
  secrets[(./secrets files)] -.-> db & migrate & post & api
```

Start order is enforced by Compose: `db` healthy, then `migrate`, then `post-migrate`, then `api` (healthy
when `GET /ready` is 200), then `web`.

## 3. Trust boundaries

| Boundary | Control |
|---|---|
| Host to stack | one published port, `127.0.0.1:8080`, so other machines cannot connect |
| Proxy to API | `backend` network is internal; the API has no published port |
| Proxy to database | no shared network: `db` is on `data`, which `web` does not join |
| API to database | internal `data` network; the application role only; passwords are required over TCP, also on loopback inside the container |
| Containers to the internet | none from `backend` or `data`; `web` is also on `edge` for the published port, so it alone does have outbound access |
| Image contents | non-root users, read-only root filesystems with a `/tmp` tmpfs, all capabilities dropped, `no-new-privileges`; no secrets or `.env` in images |

## 4. Same-origin routing and headers

nginx serves the static build and proxies `/api/` to the API, removing the prefix (as the Vite
development proxy does). The frontend is built with `VITE_API_BASE_URL=/api`, so no CORS configuration
is needed and production keeps CORS closed. Static responses carry a CSP (`default-src 'self'`,
`frame-ancestors 'none'`, and the rest in `deploy/nginx/security-headers.conf`), `nosniff`,
`Referrer-Policy: no-referrer`, `X-Frame-Options: DENY` and a restrictive `Permissions-Policy`. HSTS is not
sent: the stack serves plain HTTP on the loopback address only. nginx replaces `X-Forwarded-For` with the
connecting address, and the API trusts it only from the proxy's fixed address (`172.28.0.10`).

## 5. Secrets

`scripts/make_local_secrets.py` writes four random values into `./secrets/` (a 0700 directory, git-ignored and
excluded from images; the files are 0644 so the non-root container user can read them, see `static-review.md` S5): the PostgreSQL superuser password, the two role passwords and the JWT signing key. Compose mounts them
under `/run/secrets/`; `deploy/entrypoint.sh` reads `DB_PASSWORD_FILE` and `JWT_SECRET_KEY_FILE` into the
environment the application expects and never prints a value. The application's production checks
(strong signing key, non-empty password) therefore still apply. Rotation: delete a file, rerun the script,
and for a database password also run `ALTER ROLE` inside the database; rotating the signing key signs everyone out.
Limits: the files are readable by anyone who can read the repository directory, and the values exist in
container environments; this is a local-development secrets model, not a vault.

## 6. Database roles (verified)

`deploy/db/roles.sql` creates `medibridge_migrator` (owns the database, schema and tables; runs Alembic) and
`medibridge_app` (SELECT, INSERT, UPDATE and DELETE on tables, USAGE on sequences, via default
privileges; nothing else). `deploy/db/post-migrate.sql` then removes the application role's write access to
`alembic_version`. Neither role is superuser, can create databases or roles, or bypass row security.

## 7. Operations

**Migrations.** `migrate` runs `alembic -x expected_database=medibridge upgrade head` on every `docker compose up` (the migration tool refuses to run without that argument). A failing migration stops
the start before the API runs. There is no downgrade; a schema change must be backward compatible for one
release (see the appointment migration's note), and a destructive change is split across releases.

**Backup** (custom format, while the stack is up; PowerShell or bash). Copy the file out with `docker compose cp`:
`>` in Windows PowerShell rewrites binary output and corrupts the dump.

```
docker compose exec -T db pg_dump -U postgres -Fc medibridge -f /tmp/medibridge.dump
docker compose cp db:/tmp/medibridge.dump backups/medibridge.dump
docker compose exec -T db rm /tmp/medibridge.dump
```

**Restore** into a new database, never over the live one. The two permission statements are needed: a dump does not
carry database-level permissions, and without them any role in the cluster may connect to the copy.

```
docker compose cp backups/medibridge.dump db:/tmp/restore.dump
docker compose exec -T db psql -U postgres -c 'CREATE DATABASE medibridge_restore OWNER medibridge_migrator'
docker compose exec -T db psql -U postgres -c 'REVOKE ALL ON DATABASE medibridge_restore FROM PUBLIC'
docker compose exec -T db psql -U postgres -c 'GRANT CONNECT ON DATABASE medibridge_restore TO medibridge_migrator, medibridge_app'
docker compose exec -T db pg_restore -U postgres --exit-on-error -d medibridge_restore /tmp/restore.dump
docker compose exec -T db rm /tmp/restore.dump
```

Check row counts, then point the stack at the copy and start it (PowerShell:
`$env:MEDIBRIDGE_DB='medibridge_restore'; docker compose up -d --wait`). `migrate` verifies the restored schema
before the API starts. Keep the old database until the restored one is verified, and remove the variable to switch
back. Backups hold synthetic data only, are not encrypted, and `backups/` is git-ignored.

**Rollback of a bad release.** Check out the previous commit and `docker compose up -d --build --wait`. If the newer
release added a migration that command fails and leaves the application down: follow `docs/operations/runbooks.md`, R8,
which for `0004` rolls back the application alone and loses no data.

**Abuse and cost.** Nothing is exposed beyond the loopback address, there is no registration endpoint (accounts
are created by an operator), login is limited to 10 per minute per client address, and nothing can incur a charge.

## 8. Verified and not verified

Verified on 2026-12-09 on one machine (Windows 11, Docker Desktop with Engine 29.10.1 and Compose v5.8.1,
`linux/amd64`). The step-by-step results are in [first-run-verification.md](first-run-verification.md).

| Item | State |
|---|---|
| Images build; the stack starts; migrations and role grants complete | Verified |
| Only `127.0.0.1:8080` (and `:3000` with monitoring) published; the machine's network address is refused | Verified |
| API and web run as non-root with read-only root filesystems and no capabilities | Verified |
| Application role cannot change the schema; password required over TCP | Verified |
| Response headers, trusted-proxy handling, sign-in rate limit through nginx | Verified |
| 503 with `Retry-After` while the database is stopped; recovery without an API restart | Verified |
| Backup, restore into a new database, application running on the copy | Verified, small synthetic database |
| Monitoring targets, alert rules firing, dashboard data | Verified; no notification channel exists |
| macOS, Linux hosts and `arm64` | **Not verified** |
| TLS, access from another machine | **Not provided**: the stack is for loopback use |
| Vulnerability scan of the images | **Not done** |

The first run found defects that static review had missed: the web image did not build, `alembic current` failed,
the web container could reach the database network, the database container accepted loopback connections without a
password, development files were in the API image, a restored database failed schema verification, a rotated secret
was not picked up without recreating the container, a disconnected database left requests waiting, and
`post-migrate` left an anonymous volume behind on every stop. All were corrected.

## 9. Acceptance criteria

Met on the run above; repeat them after any change to the deployment files.

1. `docker compose up --build` completes; all services healthy; the page loads at `http://127.0.0.1:8080`.
2. `curl -I http://127.0.0.1:8080/` shows the headers in section 4; `curl http://127.0.0.1:8080/api/ready` returns 200.
3. The API port and database port are not reachable from the host (`curl http://127.0.0.1:8000` fails).
4. `docker compose exec api id` shows a non-root user; the root filesystem is read-only.
5. The application role cannot run DDL inside the container (`psql` attempt fails).
6. A backup and restore round trip passes the checks in section 7.
7. `docker compose down -v && docker compose up` recreates everything from the repository alone.
