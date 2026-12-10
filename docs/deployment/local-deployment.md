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

**Rollback of a bad release.** Check out the previous commit and `docker compose up --build`. Restore a backup if
the schema changed incompatibly.

**Abuse and cost.** Nothing is exposed beyond the loopback address, there is no registration endpoint (accounts
are created by an operator), login is limited to 10 per minute per client address, and nothing can incur a charge.

## 8. Verified and not verified

| Item | State |
|---|---|
| `roles.sql` and `post-migrate.sql` on real PostgreSQL 18: roles created, Alembic head runs as the migrator, the application role can read and write rows but cannot create, drop, alter or truncate, cannot change the schema version, cannot create roles, has no elevated attributes; an unrelated role cannot connect | **Verified locally**, 20 of 20 checks, evidence `real-roles-verification` |
| The real API in production mode as the restricted role: user creation, `/ready`, login, a patient write with its audit event, list | **Verified locally** (same run) |
| Backup with `pg_dump -Fc` and restore with `pg_restore` into a new database: row counts, schema version, ownership and privileges identical; the API runs against the restored database; elapsed time 0.4 s and 0.5 s for a database of 26 KB | **Verified locally**, 12 of 12 checks, evidence `real-restore-verification`; times are for a tiny synthetic database and say nothing about larger ones |
| Application production start-up checks, readiness, rate limiting, frontend build separation | **Verified locally** by the existing test suite and earlier runs |
| `compose.yaml`, `deploy/api.Dockerfile`, `deploy/web.Dockerfile`, nginx configuration, `entrypoint.sh`, `10-roles.sh` | **Not built or run**: no container runtime and no nginx on the development machine. A static review (`static-review.md`) found and fixed three high-severity defects (migration command, database readiness check, line endings); expect more on first run |
| Network isolation, port binding, read-only filesystems, capability drops, healthchecks | **Not verified** (needs a container engine) |
| Header scan of the served site | **Not verified** |

## 9. Acceptance criteria for the first real run (maintainer, after installing the tooling)

The step-by-step procedure with commands, expected results, security checks, failure behaviour, observability, backup
and recovery is `first-run-verification.md`; the list below is the short form.

1. `docker compose up --build` completes; all services healthy; the page loads at `http://127.0.0.1:8080`.
2. `curl -I http://127.0.0.1:8080/` shows the headers in section 4; `curl http://127.0.0.1:8080/api/ready` returns 200.
3. The API port and database port are not reachable from the host (`curl http://127.0.0.1:8000` fails).
4. `docker compose exec api id` shows a non-root user; the root filesystem is read-only.
5. The application role cannot run DDL inside the container (`psql` attempt fails).
6. A backup and restore round trip passes the checks in section 7.
7. `docker compose down -v && docker compose up` recreates everything from the repository alone.

Report any deviation as a defect; this file's section 8 is updated with the result.
