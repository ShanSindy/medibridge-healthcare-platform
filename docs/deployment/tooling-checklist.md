# Free tooling installation checklist (request for approval)

Nothing here has been installed or changed. Global installs and Windows setting changes need the maintainer's
approval; this list says what would be needed, what it costs, and how to check it first.

## Already present on the development machine

| Tool | State |
|---|---|
| Python (gate virtual environment), Node 26 with npm, Git, GitHub CLI | present, in use |
| PostgreSQL 18 server and its `psql`, `pg_dump`, `pg_restore` | present (`C:\Program Files\PostgreSQL\18\bin`, not on `PATH`); used for the local verification runs |

## Needed to run the Compose stack

| Need | Free option | Notes |
|---|---|---|
| Container engine and Compose v2 | **Docker Desktop** (free for personal use, education, non-commercial open source and small businesses under 250 employees and 10 million USD revenue; a paid plan is required above that), or **Docker Engine** inside WSL 2 (open-source, no licence restriction), or **Podman** with a compose provider | Choose the option whose licence the maintainer is comfortable with. Docker Desktop on Windows needs WSL 2 or Hyper-V, which is a Windows feature change |
| WSL 2 (if the chosen engine needs it) | Windows feature (free) | Enabling it changes Windows settings and may need a restart: **approval required** |
| Disk space | roughly 3 to 5 GB for images and the database volume | check free space first |

Exact step-by-step instructions for Docker Desktop with WSL 2 are in `windows-docker-setup.md`.

### Pre-installation checks (read-only, safe to run)

- `wsl --status` and `wsl -l -v` (is WSL 2 already installed?).
- Windows edition and virtualization: Task Manager, Performance, CPU, "Virtualization: Enabled".
- Free disk space on the drive that will hold Docker's data.
- Read the Docker Desktop licence terms for your situation: <https://docs.docker.com/subscription-billing/desktop-license/>.

### After installation

1. `docker version` and `docker compose version` work without administrator rights.
2. Follow `docs/deployment/local-deployment.md`, section 9.
3. Report results; section 8 of that file is updated.

## Optional free tools (not required)

| Purpose | Tool | Condition |
|---|---|---|
| Metrics and dashboards | Prometheus and Grafana (open source, run as containers) | Needs a metrics endpoint in the API, which needs a client library: a new runtime dependency that requires separate approval |
| Load testing | Locust or k6 (open source) | Needs approval to install; a standard-library load script is planned (roadmap 8.3) and would need nothing |
| Infrastructure as code | Terraform or OpenTofu | Not needed for the local stack; only relevant to the hypothetical AWS reference |
| Linting Dockerfiles and Compose | hadolint, `docker compose config` | `docker compose config` ships with Compose |
