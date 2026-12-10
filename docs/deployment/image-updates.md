# Updating the pinned images

Every external image of the local deployment is named as `tag@digest`. The tag says what the
image is. The digest decides what is pulled, so a tag that moves upstream changes nothing here
until someone updates the pin.

## What is pinned

| Image | Version verified | Where |
|---|---|---|
| `postgres:18` | PostgreSQL 18.7 | `compose.yaml` (`db`, `post-migrate`) |
| `python:3.14-slim` | Python 3.14.11 | `deploy/api.Dockerfile` |
| `node:26-slim` | Node 26, build stage only | `deploy/web.Dockerfile` |
| `nginxinc/nginx-unprivileged:1.30-alpine` | nginx 1.30.6 | `deploy/web.Dockerfile`, `compose.observability.yaml` (`grafana-proxy`) |
| `prom/prometheus:v3.16.0` | 3.16.0 | `compose.observability.yaml` |
| `prom/blackbox-exporter:v0.30.0` | 0.30.0 | `compose.observability.yaml` |
| `grafana/grafana-oss:13.0.2` | 13.0.2 | `compose.observability.yaml` |

The versions are those of the images verified on one Windows 11 host with Docker Desktop on
the `linux/amd64` platform. Other platforms were not run.

CI is separate: its database service uses the `postgres:18` tag without a digest.

## When to update

Pins do not move by themselves and nothing in this repository proposes updates, so someone has
to look. Look at least monthly while the deployment is in use, and when an advisory names one of
these images or the software inside it. A pinned image keeps its known vulnerabilities until it
is replaced. This project has not scanned these images for vulnerabilities.

## How to update one image

1. Pull the tag and read the digest it resolves to:

   ```
   docker pull postgres:18
   docker images --digests postgres
   ```

2. Replace the digest, and the tag if the version changes, in every place the table names.
3. Rebuild and start: `docker compose --env-file deploy/demo.env up -d --build --wait`.
4. Run the checks in [first-run-verification.md](first-run-verification.md). A new PostgreSQL
   major version needs a data migration and is not a pin update; back up first
   ([local-deployment.md](local-deployment.md), "Backup and restore").
5. Run `pytest tests/test_deploy_image_pins.py`, update the table above, and publish the change
   as its own pull request.

To go back, revert that commit and rebuild.
