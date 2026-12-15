# Infra

Docker Compose configurations for local development and production deployment, a Helm chart for Kubernetes, and a local k3d cluster to test it on.

---

## Directory layout

```
infra/
├── docker-compose.dev.yml   Hot-reload development stack
├── docker-compose.yml       Production stack
├── .env.prod.example        Production secrets template (copy to .env.prod, git-ignored)
├── helm/squadopt/           Helm chart (see Install on Kubernetes)
├── k3d/                     Local Kubernetes cluster (see Local Kubernetes)
└── terraform/               IaC modules & environments (future)
```

The production nginx config, which serves the frontend and proxies `/api/` to the backend, is [frontend/nginx.conf.template](../frontend/nginx.conf.template), built into the frontend image. The container renders it at startup with the backend's address from `BACKEND_URL`.

---

## Prerequisites

| Tool | Minimum version |
|------|----------------|
| [Docker](https://docs.docker.com/get-docker/) | 24 |
| [Docker Compose](https://docs.docker.com/compose/) | 2.20 (bundled with Docker Desktop) |

---

## Development stack

Mounts source directories as volumes so that code changes reload without rebuilding images.

```bash
# Start (from repo root)
mise run dev
# equivalent to: docker compose -f infra/docker-compose.dev.yml up

# Stop
mise run down
# equivalent to: docker compose -f infra/docker-compose.dev.yml down

# Tail logs
mise run logs
```

| Service | URL |
|---------|-----|
| Frontend | <http://localhost:3000> |
| Backend | <http://localhost:8000> |
| API docs | <http://localhost:8000/docs> |
| Postgres | `localhost:5432` (auth and business data — see [backend/README.md](../backend/README.md#database)) |

### How it works

- **Frontend** container runs `bun run dev --host` and mounts `frontend/` — Vite HMR streams changes to the browser instantly.
- **Backend** container runs uvicorn with `--reload` and mounts both `optimizer/` and `backend/` — Python code changes restart the server automatically. It waits on **postgres**'s healthcheck before starting.
- **postgres** container persists to the `postgres_data` named volume and is scoped to auth data (users/roles/permissions/refresh tokens) — People/Projects/Teams/Roles/Skills/Assignments still live on the JSON flat-file store.

---

## Production stack

Builds optimised images and serves the frontend through nginx. It runs as its own compose project (`squadopt`), so its containers and volumes never mix with the dev stack's.

Create the secrets file first (git-ignored) and replace every value in it:

```bash
cp infra/.env.prod.example infra/.env.prod
```

```bash
# Build images only
mise run build
# equivalent to: docker compose -f infra/docker-compose.yml build

# Build and start
mise run prod
# equivalent to: docker compose -f infra/docker-compose.yml up --build

# Stop
mise run down-prod
# equivalent to: docker compose -f infra/docker-compose.yml down
```

| Service | URL |
|---------|-----|
| Frontend (served by nginx) | <http://localhost:80> |
| Backend | <http://localhost:8000> |

### Prebuilt images

Each release publishes both images to GitHub Container Registry for `linux/amd64` and `linux/arm64`:

- `ghcr.io/maxencequeyrel/squadopt-backend`
- `ghcr.io/maxencequeyrel/squadopt-frontend`

They're tagged `X.Y.Z`, `X.Y` and `latest` (pre-releases such as `1.1.0-rc.1` get only their full version). The compose file names these images next to its `build:` sections, with the tag taken from `SQUADOPT_VERSION` (default `latest`). To run a release without building, pull the images instead:

```bash
SQUADOPT_VERSION=1.0.0 docker compose -f infra/docker-compose.yml pull
SQUADOPT_VERSION=1.0.0 docker compose -f infra/docker-compose.yml up -d
```

A host only needs `docker-compose.yml` and `.env.prod` in an `infra/` directory, not the whole repository. Set `SQUADOPT_VERSION` in your shell or in a `.env` file next to the compose file (Compose reads that one for variable substitution; `.env.prod` only reaches the containers). Pin an exact version in production so a later `pull` doesn't upgrade it unexpectedly, and read the release notes before raising it: the backend migrates the database at startup (see [Migrations](#migrations)).

`mise run prod` and `mise run build` still build from the checkout, and tag the result with the same image name, so a local build replaces the pulled image of that tag until the next `pull`.

### How it works

- **postgres** has no published port, persists to the `postgres_data` volume and is reachable only by the backend. Its healthcheck gates the backend's start.
- **backend** runs `alembic upgrade head` once in its entrypoint (unless `RUN_MIGRATIONS=false`, see [Migrations](#migrations)), then starts uvicorn with `WEB_CONCURRENCY` workers (2 here). It refuses to start while `JWT_SECRET` is the default `change-me`.
- **frontend** is nginx serving the built app and proxying `/api/` to the backend. It listens on 8080 inside the container, published on host port 80.
- Both images run as non-root users (backend UID 10001, frontend nginx UID 101) and install their dependencies from the lockfiles (`uv.lock`, `frontend/bun.lock`).
- `mise run backup-db` / `mise run restore-db …` dump and restore the database — see [backend/README.md](../backend/README.md#backups).

### Migrations

The backend image's entrypoint (`backend/scripts/docker-entrypoint.sh`) runs `alembic upgrade head` before starting the server when `RUN_MIGRATIONS` is `true`, which is the default. With a single backend container, as in this stack, leave it unset: the database is migrated on every start, before uvicorn forks its workers.

With more than one backend replica (`docker compose up --scale backend=2`), every replica would migrate at startup and race on the schema. Set `RUN_MIGRATIONS=false` on the replicas and run the migration once, as its own step, before starting or upgrading them:

```bash
docker compose -f infra/docker-compose.yml run --rm -e RUN_MIGRATIONS=false backend alembic upgrade head
```

Any value other than `true` skips the migration. The Helm chart does all this itself (see [Upgrade and roll back](#upgrade-and-roll-back)).

### Volumes

- `postgres_data` holds the Postgres database.

---

## Install on Kubernetes

The Helm chart in [helm/squadopt/](helm/squadopt/) runs the same two images as the production stack. Its options are documented in [values.yaml](helm/squadopt/values.yaml). To try it on your machine, see [Local Kubernetes](#local-kubernetes).

### What the cluster needs

- Helm 3 or 4, and a namespace to install into.
- A way in, either of:
  - a [Gateway API](https://gateway-api.sigs.k8s.io/) controller and an existing `Gateway` (the default). The chart attaches an `HTTPRoute` to it and never creates a `Gateway`.
  - an Ingress controller.
- A database, either of:
  - a Postgres you already have (the default);
  - the [CloudNativePG](https://cloudnative-pg.io/) operator, which runs Postgres in the cluster for you.

### Create the secrets

```bash
kubectl create namespace squadopt

# Signs access and refresh tokens
kubectl -n squadopt create secret generic squadopt-jwt \
  --from-literal=JWT_SECRET="$(openssl rand -hex 32)"

# Only with your own Postgres. URL-encode special characters in the password.
kubectl -n squadopt create secret generic squadopt-database \
  --from-literal=DATABASE_URL='postgresql+psycopg://user:password@host:5432/squadopt'
```

To use other names, set `jwt.existingSecret` and `database.existingSecret`.

### Install

Write your settings to a `my-values.yaml`:

```yaml
httpRoute:
  parentRefs:
    - name: my-gateway
      namespace: gateway-system
  hostnames: [squadopt.example.com]

# Omit to use the database in the squadopt-database secret
postgresql:
  enabled: true
```

Then install a release. Each one publishes the chart with the same version as the images:

```bash
helm install squadopt oci://ghcr.io/maxencequeyrel/charts/squadopt --version X.Y.Z \
  -n squadopt -f my-values.yaml --wait
```

Or install from a checkout. The chart's own version there is `0.0.0-dev`, which has no images, so choose a published tag:

```bash
helm install squadopt infra/helm/squadopt -n squadopt -f my-values.yaml --wait \
  --set backend.image.tag=X.Y.Z --set frontend.image.tag=X.Y.Z
```

The backend pods stay in `Init` until the database is up and migrated. If they don't get past it, read the migration's logs: `kubectl -n squadopt logs -l app.kubernetes.io/component=migration --all-containers`.

### Use an Ingress instead

```yaml
httpRoute:
  enabled: false
ingress:
  enabled: true
  className: nginx
  host: squadopt.example.com
  annotations:
    nginx.ingress.kubernetes.io/proxy-read-timeout: "300"
```

`Ingress` has no standard timeout setting, so raise your controller's own, as the annotation above does for ingress-nginx. Its 60 s default cuts off long solves. The `HTTPRoute` already allows 300 s (see [Solver time limits](#solver-time-limits)).

### Upgrade and roll back

```bash
helm upgrade squadopt oci://ghcr.io/maxencequeyrel/charts/squadopt --version X.Y.Z \
  -n squadopt -f my-values.yaml --wait
```

Every install and upgrade creates a Job that runs `alembic upgrade head`. The new backend pods wait for it before they start, while the old ones keep serving, so for a short time the old version runs on the new schema. If the migration fails, the old pods stay in place. Migrations never run at the same time: a second Job waits for the first one's lock on the database.

`helm rollback` brings back the previous images but doesn't undo migrations. The older version then runs on the newer schema, and its migration Job fails with `Can't locate revision`, which you can ignore. Back up the database before upgrading if you may need to return to the old schema.

### Uninstall

`helm uninstall squadopt -n squadopt` keeps the CloudNativePG database, and installing again under the same name picks it up. To delete the database **and its data**:

```bash
kubectl -n squadopt delete clusters.postgresql.cnpg.io squadopt-postgresql
```

---

## Local Kubernetes

A [k3d](https://k3d.io/) cluster, for trying the Helm chart and running Tilt on your machine. It needs only Docker and [mise](https://mise.jdx.dev/), which installs the pinned `k3d`, `kubectl`, `helm` and `tilt`:

```bash
mise install
mise run cluster-up     # create the cluster, or finish setting it up; safe to run again
mise run cluster-down   # delete the cluster and its registry
```

`cluster-up` returns once the Gateway is programmed and the CloudNativePG operator is running. The first run takes a minute or two, mostly to pull images. It switches `kubectl` to the `k3d-squadopt` context.

### What's in it

| | |
|---|---|
| Nodes | One server and one agent, running the k3s image pinned in [k3d/cluster.yaml](k3d/cluster.yaml) |
| Gateway API | k3s's built-in Traefik with its Gateway API provider on ([k3d/traefik-config.yaml](k3d/traefik-config.yaml)), and the standard Gateway API CRDs that k3s ships |
| Shared Gateway | `shared` in namespace `gateway-system` ([k3d/gateway.yaml](k3d/gateway.yaml)). It accepts HTTP routes from every namespace and answers on <http://localhost:8080> |
| Database | The [CloudNativePG](https://cloudnative-pg.io/) operator, in namespace `cnpg-system` |
| Registry | `k3d-squadopt-registry`. Push to `localhost:5005`, and pull from inside the cluster as `k3d-squadopt-registry:5000` |

To expose an app, attach its `HTTPRoute` to the shared Gateway. For the chart:

```yaml
httpRoute:
  parentRefs:
    - name: shared
      namespace: gateway-system
```

Ports 8080 and 5005 must be free on the host.

### Versions

The k3s image tag also sets the Traefik and Gateway API CRD versions, because k3s bundles them. That's why the CRDs aren't installed separately: a second copy would conflict with the one k3s manages. When you bump the image, keep `kubectl` in [mise.toml](../mise.toml) on the same minor version. The CloudNativePG chart version is pinned in the `cluster-up` task.

---

## Environment variables

Local development reads the `.env` file at the repo root (copy `.env.example`). The production stack reads its secrets — `POSTGRES_PASSWORD`, `DATABASE_URL`, `JWT_SECRET` — from `infra/.env.prod` (copy `infra/.env.prod.example`); the other values are set in `docker-compose.yml`.

| Variable | Dev default | Prod default | Description |
|----------|------------|-------------|-------------|
| `DEBUG` | `true` | _(unset / false)_ | Enable debug mode |
| `CORS_ORIGINS` | `http://localhost:3000` | `http://localhost` | Allowed CORS origins |
| `WEB_CONCURRENCY` | _(unused, `--reload`)_ | `2` | Number of uvicorn worker processes in the production image. On Kubernetes, scale with replicas instead |
| `BACKEND_URL` | _(unused)_ | `http://backend:8000` | Where the production frontend's nginx proxies `/api/`. No trailing slash |
| `DATABASE_URL` | `postgresql+psycopg://team_manager:team_manager@postgres:5432/team_manager` | _(required, `infra/.env.prod`)_ | Postgres connection string |
| `JWT_SECRET` | `change-me` | _(required, `infra/.env.prod`)_ | Token signing secret; the default is refused unless `DEBUG=true` |
| `POSTGRES_PASSWORD` | `team_manager` | _(required, `infra/.env.prod`)_ | Password of the `team_manager` Postgres role |
| `VITE_API_URL` | `http://localhost:8000` | _(baked into image at build time)_ | Backend URL used by the browser |
| `SQUADOPT_VERSION` | _(unused)_ | `latest` | Tag of the published images the production stack pulls (see [Prebuilt images](#prebuilt-images)). Read by Compose from the shell or `infra/.env`, not from `.env.prod` |

In the dev stack, Postgres itself (`POSTGRES_USER`/`POSTGRES_PASSWORD`/`POSTGRES_DB`) is configured directly in `docker-compose.dev.yml`, not via the repo-root `.env`.

---

## Solver time limits

Two backend variables bound how long an optimization request runs. In production, set them in `infra/.env.prod`; the backend reads that file.

| Variable | Default | Bounds |
|----------|---------|--------|
| `SOLVER_TIME_LIMIT_SECONDS` | `10` | Each CBC call. A call that times out with a solution keeps the best one found; one without any solution fails the request with 503 |
| `SOLVER_START_SCAN_BUDGET_SECONDS` | `60` | The start-date scan of a project with a `start_window`, as a whole. The start in progress and the final pool at the best start run past it |

A request makes several CBC calls, so its worst case is a multiple of the per-call limit. With `P` phases and `n_alternatives` alternatives:

- `POST /api/v1/optimization/solve` without a start window: about `max(P + 2 + n_alternatives, 2P + 1) × SOLVER_TIME_LIMIT_SECONDS`. The second term is the infeasible case, where the diagnosis re-solves each phase on its own.
- With a start window, add the scan: about `SOLVER_START_SCAN_BUDGET_SECONDS + (3P + 3 + n_alternatives) × SOLVER_TIME_LIMIT_SECONDS`, i.e. 230 s for 3 phases and 5 alternatives at the defaults. That is the budget, the start in progress when it runs out (up to `2P + 1` calls when that start is infeasible), and the pool at the best start.
- `POST /api/v1/optimization/solve-batch`: about `(total phases across the projects + 5) × SOLVER_TIME_LIMIT_SECONDS`.

These assume every call runs to its limit. Most calls (capacity models, small teams) take milliseconds, so real requests finish far sooner.

The production frontend proxies `/api/` with `proxy_read_timeout 300s` ([frontend/nginx.conf.template](../frontend/nginx.conf.template)). If a request outlasts it, nginx answers 504 while the backend keeps solving. When raising either solver variable, raise `proxy_read_timeout` above the new worst case, and do the same for any load balancer or ingress in front of the stack. On Kubernetes, the chart's `HTTPRoute` has the same 300 s limit, set in [httproute.yaml](helm/squadopt/templates/httproute.yaml).

---

## Future

- **terraform/** — Cloud provisioning modules are planned.
