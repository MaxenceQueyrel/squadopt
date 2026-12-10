# Infra

Docker Compose configurations for local development and production deployment.

---

## Directory layout

```
infra/
├── docker-compose.dev.yml   Hot-reload development stack
├── docker-compose.yml       Production stack
├── .env.prod.example        Production secrets template (copy to .env.prod, git-ignored)
├── k8s/                     Kubernetes manifests (future)
└── terraform/               IaC modules & environments (future)
```

The production nginx config, which serves the frontend and proxies `/api/` to the backend, is [frontend/nginx.conf](../frontend/nginx.conf), built into the frontend image.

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

With more than one backend replica (`docker compose up --scale backend=2`, Kubernetes), every replica would migrate at startup and race on the schema. Set `RUN_MIGRATIONS=false` on the replicas and run the migration once, as its own step, before starting or upgrading them:

```bash
docker compose -f infra/docker-compose.yml run --rm -e RUN_MIGRATIONS=false backend alembic upgrade head
```

Any value other than `true` skips the migration.

### Volumes

- `postgres_data` holds the Postgres database.

---

## Environment variables

Local development reads the `.env` file at the repo root (copy `.env.example`). The production stack reads its secrets — `POSTGRES_PASSWORD`, `DATABASE_URL`, `JWT_SECRET` — from `infra/.env.prod` (copy `infra/.env.prod.example`); the other values are set in `docker-compose.yml`.

| Variable | Dev default | Prod default | Description |
|----------|------------|-------------|-------------|
| `DEBUG` | `true` | _(unset / false)_ | Enable debug mode |
| `CORS_ORIGINS` | `http://localhost:3000` | `http://localhost` | Allowed CORS origins |
| `WEB_CONCURRENCY` | _(unused, `--reload`)_ | `2` | Number of uvicorn worker processes in the production image. On Kubernetes, scale with replicas instead |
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

The production frontend proxies `/api/` with `proxy_read_timeout 300s` ([frontend/nginx.conf](../frontend/nginx.conf)). If a request outlasts it, nginx answers 504 while the backend keeps solving. When raising either solver variable, raise `proxy_read_timeout` above the new worst case, and do the same for any load balancer or ingress in front of the stack.

---

## Future

- **k8s/** — Kubernetes manifests and a Helm chart are planned.
- **terraform/** — Cloud provisioning modules are planned.
