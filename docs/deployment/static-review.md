# Static review of the local deployment files

Date: 2026-12-09. Scope: `compose.yaml`, `deploy/api.Dockerfile`, `deploy/web.Dockerfile`, the two per-Dockerfile
ignore files, `deploy/nginx/*`, `deploy/entrypoint.sh`, `deploy/db/*`, `scripts/make_local_secrets.py`.

**Method and limit.** This is a review by reading the files against the application's code and the documented behaviour
of the images. **Nothing here was built or run**: no container runtime, nginx or YAML parser exists on the development
machine. A defect found by reading is real; the absence of a finding is not evidence that something works. Items under
"Needs a real run" are the ones most likely to hide a problem.

**Later:** the files were built and run on 2026-12-09. That run found further defects; see
[first-run-verification.md](first-run-verification.md) and [local-deployment.md](local-deployment.md) section 8.
The rest of this page is the review as it was written.

## Findings and corrections

| # | Area | Finding | Severity | State |
|---|---|---|---|---|
| S1 | Migration behaviour | `alembic/env.py` refuses to run unless `-x expected_database=<name>` equals `DB_NAME`. The `migrate` service ran plain `alembic upgrade head`, so it would have failed at start and nothing after it would have run | **High** (stack would not start) | Fixed: the service and the image default now pass `-x expected_database=medibridge` |
| S2 | Startup ordering | The database healthcheck used the socket (`pg_isready` without a host). During first-time initialisation the image runs a temporary server that listens on the socket only, so the check could pass before the roles script had run and `migrate` could start against a database with no roles | **High** (race on first start) | Fixed: the check connects over TCP (`-h 127.0.0.1`), which only the final server accepts |
| S3 | Line endings | With `core.autocrlf=true` (as on the development machine) a checkout writes CRLF into `deploy/entrypoint.sh`, `10-roles.sh` and the SQL files. A CRLF shell script fails inside a Linux container (`\r: not found`) | **High** on Windows | Fixed: `.gitattributes` forces LF for the deployment files. The index already holds LF |
| S4 | Network | nginx resolved the name `api` once, at start. If the API container restarted and received a new address, the proxy kept sending to the old one until restarted | Medium | Fixed: Docker's resolver with a variable in `proxy_pass` re-resolves every 10 s; the `/api` prefix is removed with `rewrite` (query string kept) |
| S5 | Secrets handling | Secret files were written 0600. A file bind-mounted as a secret keeps the host mode and owner, so the non-root container user (10001) could not read it on a Linux host | Medium (platform dependent; Docker Desktop behaves differently) | Fixed: files are 0644 inside a 0700 directory, so other local users still cannot reach them. See the trade-off below |
| S6 | Health checks | `web` had no healthcheck, so a broken proxy looked healthy | Low | Fixed: `wget --spider` against the container's own port |
| S7 | Shutdown | uvicorn's graceful shutdown is 20 s but Compose sends SIGKILL after 10 s by default, so the setting could never take effect | Low | Fixed: `stop_grace_period: 25s` on the API |
| S8 | Build context | One `.dockerignore` served both images, so the API image carried the frontend sources and the web build saw backend files | Low | Fixed: per-Dockerfile ignore files (BuildKit); the web image gets `frontend/` only |

### Trade-off in S5

0644 files hold the same secrets with weaker file permissions than 0600. The directory is 0700, so on a single-user
development machine the exposure is the same user; on a shared host it is any process that can already enter that
directory, which only the owner and root can. If that is not acceptable, run the containers as the host user's uid
(`user:` in `compose.yaml`) or use Docker's long-form secret `mode`. Neither was tested.

## Reviewed and found consistent (by reading)

- **Network isolation.** `backend` is `internal: true`; only `web` is also on `edge` (and, with the observability overlay, `grafana-proxy`; Grafana itself stays internal); `db` and `api` publish no
  ports; the published port is `127.0.0.1:8080`. The API trusts `X-Forwarded-For` only from the proxy's fixed address,
  and nginx replaces (never appends) that header.
- **Database roles.** Verified against a real PostgreSQL (see `local-deployment.md` section 6). The init script
  validates both passwords before use and the SQL uses quoted identifiers and quoted literals.
- **Writable directories.** The API and migration images write nothing (`PYTHONDONTWRITEBYTECODE`, logs to
  stdout) and run with a read-only root plus `/tmp` tmpfs. nginx-unprivileged keeps its pid file and temporary
  paths under `/tmp`, which is a tmpfs. PostgreSQL writes only to its volume.
- **Privileges.** Non-root users, `cap_drop: ALL`, `no-new-privileges` on every service. The database container keeps
  the image defaults (its entrypoint starts as root and drops to the postgres user) apart from `no-new-privileges`.
- **Startup order.** `db` healthy, then `migrate`, then `post-migrate`, then `api` (healthy only when `/ready` is
  200), then `web`. A failed migration leaves the API unstarted.
- **Migration behaviour.** One shot per `up`, additive-only by convention, no downgrade. The application role gets
  access to new tables through default privileges; `post-migrate` removes its write access to `alembic_version`.
- **Secrets.** Read from files by the entrypoint, not printed, not in images (ignored by both ignore files and by
  `.gitignore`). The database container mounts all three database secrets because the init script needs them; it
  is the only container that holds the superuser password.

## Needs a real run (cannot be settled by reading)

1. Every image builds on the current base tags (`python:3.14-slim`, `node:26-slim`, `nginxinc/nginx-unprivileged:1.30-alpine`,
   `postgres:18`); none were pulled. Base images are not pinned to digests.
2. `10-roles.sh` is mounted from the host; the entrypoint of the PostgreSQL image runs a file if it is executable and
   sources it otherwise. Both should work here, but the first-start behaviour is untested.
3. The `rewrite ... break` plus variable `proxy_pass`, and the CSP: the build is expected to need no inline script, and
   React sets styles through the DOM (not blocked by `style-src 'self'`). Open the page with the browser console
   visible and look for CSP violations.
4. `wget` inside the nginx image, `urllib` healthcheck in the API image, and `pg_isready` over TCP in the database image.
5. Read-only root filesystems under real load, and Docker Desktop's behaviour for bind-mounted secret files.
6. Whether Compose accepts every key as written. No tool parsed the file; run `docker compose config` first.
