# Architecture diagrams

Diagrams are Mermaid text, rendered by GitHub. They were written from the code and the Compose files and have
**not** been rendered or visually checked in this environment; if one fails to render, the text above it
still states the facts. The local stack diagram describes `compose.yaml`, which was built and run locally on
2026-12-09.

## 1. System context

```mermaid
flowchart LR
  user["Browser user (clinic staff role)"] -->|HTTPS in a real deployment, HTTP on 127.0.0.1 locally| web["Web: nginx serving the React app"]
  web -->|same-origin /api| api["API: FastAPI"]
  api --> db[("PostgreSQL 18")]
  ext["HL7 v2 / FHIR clients (synthetic)"] --> api
```

## 2. Local Compose stack (docs/deployment/local-deployment.md)

```mermaid
flowchart TB
  host["Host 127.0.0.1:8080"] --> web
  subgraph edge["edge network"]
    web["web (nginx, 172.28.0.10)"]
  end
  subgraph backend["backend network (internal, no outbound)"]
    web --> api["api (uvicorn, non-root)"]
  end
  subgraph data["data network (internal, no outbound)"]
    api --> db[("db (postgres:18)")]
    migrate["migrate (alembic, migrator role)"] --> db
    post["post-migrate (grants to app role)"] --> db
  end
  secrets["Secret files (mounted, never in images)"] -.-> api
  secrets -.-> db
```

Start order: db healthy, then migrate, then post-migrate, then api, then web. The optional monitoring overlay
(`compose.observability.yaml`) adds a probe exporter, Prometheus and Grafana on internal networks, with Grafana
reachable only through a proxy on `127.0.0.1:3000`; none of them can reach the database.

## 3. Request path and trust boundaries

```mermaid
sequenceDiagram
  participant B as Browser
  participant N as nginx
  participant R as Rate limiter
  participant A as Auth and permission check
  participant S as Service layer
  participant P as PostgreSQL
  B->>N: request (same origin)
  N->>R: forwarded with X-Forwarded-For
  R-->>B: 429 if over limit
  R->>A: bearer token
  A-->>B: 401 or 403
  A->>S: validated input
  S->>P: parameterised SQL, timeouts, version check
  S->>P: audit event in the same transaction
  P-->>B: result (409 on a stale version)
```

Trust boundaries: browser to nginx (untrusted network input); nginx to API (only a listed proxy may set the
client address, `TRUSTED_PROXY_IPS`); API to database (least-privilege `medibridge_app` role in the Compose
stack; the migration role is used only by the migrate service).

## 4. Hypothetical AWS reference (not deployed, not costed, not tested)

See `docs/deployment/reference-architecture.md`. It is a design document only; the project spends nothing.
