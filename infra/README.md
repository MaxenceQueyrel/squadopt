# Infra

How SquadOpt is packaged and deployed: the container images, the Docker Compose stacks, the Helm chart, the local k3d cluster and the Tilt dev loop. The commands that run each setup are in the root README, under [Running SquadOpt](../README.md#running-squadopt).

---

## Directory layout

```
infra/
├── docker-compose.dev.yml   Hot-reload development stack
├── docker-compose.yml       Production stack
├── docker-compose.e2e.yml   Throwaway Postgres for the e2e suite
├── .env.prod.example        Production secrets template (copy to .env.prod, git-ignored)
├── helm/squadopt/           Helm chart, with values-dev.yaml for Tilt
├── k3d/                     Local Kubernetes cluster
└── terraform/               IaC modules & environments (future)
```

The [Tiltfile](../Tiltfile) sits at the repo root, and the Dockerfiles next to the code they build: [backend/Dockerfile](../backend/Dockerfile) and [frontend/Dockerfile](../frontend/Dockerfile).

---

## Images

Each Dockerfile has two targets:

| Target | Backend | Frontend |
|--------|---------|----------|
| `dev` | Runs `uvicorn --reload` through `uv run`, as root | Runs Vite's dev server on port 3000, as root |
| `production` | Installs from `uv.lock` without the dev dependencies, runs uvicorn as UID 10001. Its entrypoint migrates the database first (see [Migrations](#migrations)) | Builds the static app and serves it with nginx on port 8080, as UID 101 |

The backend's build context is the repo root, since it needs both `optimizer/` and `backend/`. Its ignore file is [backend/Dockerfile.dockerignore](../backend/Dockerfile.dockerignore).

The production nginx config, which serves the frontend and proxies `/api/` to the backend, is [frontend/nginx.conf.template](../frontend/nginx.conf.template). The container renders it at startup with the backend's address from `BACKEND_URL`.

### Published images

Both `production` images are published to GitHub Container Registry for `linux/amd64` and `linux/arm64`:

- `ghcr.io/maxencequeyrel/squadopt-backend`
- `ghcr.io/maxencequeyrel/squadopt-frontend`

The production compose file and the Helm chart both name these images. Pull requests never publish anything.

| Tag | Published by | Moves? | Points to |
|-----|--------------|--------|-----------|
| `X.Y.Z` | A `vX.Y.Z` tag ([release.yml](../.github/workflows/release.yml)) | No | That release |
| `X.Y` | A `vX.Y.Z` tag | Yes | The latest patch release of `X.Y` |
| `latest` | A `vX.Y.Z` tag | Yes | The latest release |
| `sha-<short>` | A push to `dev` or `main` whose checks pass ([ci.yml](../.github/workflows/ci.yml)) | No | That commit, by its 7-character short SHA |
| `dev`, `main` | A push to that branch whose checks pass | Yes | The branch's latest commit that passed its checks |

Pre-releases such as `1.1.0-rc.1` get only their full version, not `X.Y` or `latest`. A branch push is published only once every CI check on it has passed, the e2e suite included on `main`, so a push whose checks fail publishes nothing. See [Releasing](../README.md#releasing) for how a release is cut.

Branch builds are for trying unreleased code, not for running in production: `dev` and `main` move with every push, and a `sha-<short>` tag is only as tested as CI. To run the latest `dev` build with the production stack:

```bash
SQUADOPT_VERSION=dev docker compose -f infra/docker-compose.yml pull
SQUADOPT_VERSION=dev docker compose -f infra/docker-compose.yml up -d
```

Pull again to get a newer build, or pin a `sha-<short>` tag to stay on one commit. The backend migrates the database at startup, so a branch build may move its schema past what the last release understands.

### Published chart

Each release also publishes the [Helm chart](#helm-chart) to `oci://ghcr.io/maxencequeyrel/charts/squadopt`, with both its version and its `appVersion` set to the release's `X.Y.Z`, taken from the tag. The chart's images default to its `appVersion`, so chart `X.Y.Z` runs images `X.Y.Z`. [Chart.yaml](helm/squadopt/Chart.yaml) stays at `0.0.0-dev` in the repository. Branch pushes don't publish the chart.

### Making packages public

GHCR creates each package private on its first push, and anonymous pulls of a private package fail. Once, after the first push of each package, open it from the GitHub profile's **Packages** tab, then **Package settings → Change visibility → Public**. There are three:

- `squadopt-backend` and `squadopt-frontend`, first pushed by a branch push or a release, whichever comes first;
- `charts/squadopt`, first pushed by the first release.

---

## Docker Compose

### Development stack

[docker-compose.dev.yml](docker-compose.dev.yml) builds the `dev` targets and mounts the source directories, so code changes reload without rebuilding images.

- **frontend** runs `bun run dev --host` and mounts `frontend/`. Vite HMR streams changes to the browser.
- **backend** runs uvicorn with `--reload` and mounts both `optimizer/` and `backend/`. It waits on **postgres**'s healthcheck before starting, and doesn't migrate the database itself.
- **postgres** persists to the `postgres_data` named volume and holds all the data (see [backend/README.md](../backend/README.md#database)). It's published on `localhost:5432`, which the backend tests use too.

### Production stack

[docker-compose.yml](docker-compose.yml) builds the `production` targets, or pulls the [published images](#published-images) of the tag in `SQUADOPT_VERSION` (default `latest`). It runs as its own compose project (`squadopt`), so its containers and volumes never mix with the dev stack's.

- **postgres** has no published port, persists to the `postgres_data` volume and is reachable only by the backend. Its healthcheck gates the backend's start.
- **backend** runs `alembic upgrade head` once in its entrypoint (see [Migrations](#migrations)), then starts uvicorn with `WEB_CONCURRENCY` workers (2 here). It refuses to start while `JWT_SECRET` is the default `change-me`.
- **frontend** is nginx serving the built app and proxying `/api/` to the backend. It listens on 8080 inside the container, published on host port 80.

Secrets (`POSTGRES_PASSWORD`, `DATABASE_URL`, `JWT_SECRET`) come from `infra/.env.prod`, the other settings from the compose file. Compose reads `SQUADOPT_VERSION` from the shell or from `infra/.env`, never from `.env.prod`, which only reaches the containers.

A host only needs `docker-compose.yml` and `.env.prod` in an `infra/` directory, not the whole repository. A local build tags its result with the same image name as the published one, so it replaces the pulled image of that tag until the next `pull`.

### Migrations

The backend image's entrypoint ([backend/scripts/docker-entrypoint.sh](../backend/scripts/docker-entrypoint.sh)) runs `alembic upgrade head` before starting the server when `RUN_MIGRATIONS` is `true`, the default. With a single backend container, as in this stack, the database is migrated on every start, before uvicorn forks its workers.

With several backend replicas, every replica would migrate at startup and race on the schema. They need `RUN_MIGRATIONS=false`, and the migration then runs once as its own step. Any value other than `true` skips it. The Helm chart does this itself (see [Migrations and upgrades](#migrations-and-upgrades)).

---

## Helm chart

The chart in [helm/squadopt/](helm/squadopt/) runs the same two images as the production stack. Its options are documented in [values.yaml](helm/squadopt/values.yaml).

### What the cluster needs

- Helm 3 or 4, and a namespace to install into.
- A way in, either of:
  - a [Gateway API](https://gateway-api.sigs.k8s.io/) controller and an existing `Gateway` (the default). The chart attaches an `HTTPRoute` to it and never creates a `Gateway`.
  - an Ingress controller.
- A database, either of:
  - a Postgres you already have (the default), whose URL is in a secret;
  - the [CloudNativePG](https://cloudnative-pg.io/) operator, which runs Postgres in the cluster for you (`postgresql.enabled`).
- A secret with the `JWT_SECRET`. The chart never creates secrets.

### What it creates

| Object | Role |
|--------|------|
| backend `Deployment` and `Service` | uvicorn on port 8000. An init container holds each pod until the database is migrated |
| frontend `Deployment` and `Service` | nginx on port 8080, behind service port 80 |
| migration `Job` | Runs `alembic upgrade head`, once per install or upgrade |
| `HTTPRoute`, or `Ingress` | Sends `/api`, `/health` and `/ready` to the backend, everything else to the frontend |
| CloudNativePG `Cluster` | Only with `postgresql.enabled`. Its generated credentials replace the database secret |

Every container runs as non-root with no capabilities (`containerSecurityContext`). The `HTTPRoute` allows 300 s per `/api` request, so long solves aren't cut off (see [Solver time limits](#solver-time-limits)). `Ingress` has no standard timeout setting, so its controller's own read timeout must be raised: ingress-nginx's 60 s default cuts off long solves.

### Migrations and upgrades

The migration Job is a plain Job, not a Helm hook. A pre-install hook would run before the release creates the CloudNativePG database, and `helm install --wait` would never reach a post-install one, since it waits for the backend pods, which wait for the migrations.

On each upgrade, the new backend pods wait for the new Job while the old ones keep serving, so for a short time the old version runs on the new schema. If the migration fails, the old pods stay in place. Migrations never run at the same time: a second Job waits for the first one's lock on the database ([backend/alembic/env.py](../backend/alembic/env.py)).

`helm rollback` brings back the previous images but doesn't undo migrations. The older version then runs on the newer schema, and its migration Job fails with `Can't locate revision`, which is harmless.

`helm uninstall` keeps the CloudNativePG `Cluster`, and so the data: installing again under the same name picks it up.

### Dev values

[values-dev.yaml](helm/squadopt/values-dev.yaml) is what Tilt installs: the `dev` images, with Postgres from CloudNativePG and the shared Gateway of the local cluster. The dev images need a few chart settings that the published ones don't:

- `containerSecurityContext.runAsNonRoot: false`, because they run as root;
- `backend.extraEnv` puts the image's venv on `PATH`, because the chart calls `python` and `alembic` directly where the dev image would use `uv run`. It also sets `DEBUG=true`;
- `backend.command` adds `--reload-dir` for both `backend/src` and `optimizer/src`, because by default uvicorn only watches its working directory;
- `frontend.containerPort: 3000` for Vite.

---

## Local Kubernetes

A [k3d](https://k3d.io/) cluster named `squadopt`, defined in [k3d/](k3d/), for trying the Helm chart and running Tilt on your machine. `mise run cluster-up` creates it, or finishes setting it up, and switches `kubectl` to the `k3d-squadopt` context.

| | |
|---|---|
| Nodes | One server and one agent, running the k3s image pinned in [k3d/cluster.yaml](k3d/cluster.yaml) |
| Gateway API | k3s's built-in Traefik with its Gateway API provider on ([k3d/traefik-config.yaml](k3d/traefik-config.yaml)), and the standard Gateway API CRDs that k3s ships |
| Shared Gateway | `shared` in namespace `gateway-system` ([k3d/gateway.yaml](k3d/gateway.yaml)). It accepts HTTP routes from every namespace and answers on <http://localhost:8080> |
| Database | The [CloudNativePG](https://cloudnative-pg.io/) operator, in namespace `cnpg-system` |
| Registry | `k3d-squadopt-registry`. Images are pushed to `localhost:5005` and pulled from inside the cluster as `k3d-squadopt-registry:5000` |

An app is exposed by attaching its `HTTPRoute` to the shared Gateway, which for the chart is `httpRoute.parentRefs: [{name: shared, namespace: gateway-system}]`. Ports 8080 and 5005 must be free on the host.

### Versions

The k3s image tag also sets the Traefik and Gateway API CRD versions, because k3s bundles them. That's why the CRDs aren't installed separately: a second copy would conflict with the one k3s manages. When the image is bumped, `kubectl` in [mise.toml](../mise.toml) must stay on the same minor version. The CloudNativePG chart version is pinned in the `cluster-up` task.

---

## Tilt dev loop

The [Tiltfile](../Tiltfile) runs the app on the local cluster with hot reload. It refuses to start unless `kubectl`'s context is `k3d-squadopt`. It:

- builds the `dev` targets of both Dockerfiles and pushes them to the cluster's registry, which Tilt finds on its own;
- deploys the Helm chart with [values-dev.yaml](helm/squadopt/values-dev.yaml) as release `squadopt` in namespace `squadopt`. It also creates the JWT secret, and the namespace if needed;
- serves the app at <http://localhost:8080> through the shared Gateway.

| Edit | What happens |
|------|--------------|
| `backend/src`, `optimizer/src` | Copied into the backend container; uvicorn reloads |
| `frontend/src` | Copied into the frontend container; Vite hot-reloads the browser |
| `backend/alembic` | Copied into the backend container, to be applied with the `migrate` button |
| Anything else the images are built from, such as `pyproject.toml`, `uv.lock`, `package.json` or `bun.lock` | The image is rebuilt and the pods replaced |

The Tilt UI groups the resources into backend, frontend and db. In db, `migrations` is the chart's Job and `migrate` is a button that runs `alembic upgrade head` in the backend pod. The Job runs on `tilt up` only: it uses the backend image but has no running container to copy edits into, so following edits would rebuild the image on every save.

`tilt down` deletes everything Tilt created, the database included, but keeps the namespace. A release installed by hand as `squadopt` in namespace `squadopt` creates the same objects as Tilt, so the two can't run at once.

---

## Environment variables

Local development reads the `.env` file at the repo root (copy `.env.example`). The production stack reads its secrets from `infra/.env.prod` (copy `infra/.env.prod.example`); the other values are set in `docker-compose.yml`.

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
| `RUN_MIGRATIONS` | _(unused)_ | `true` | Whether the production backend image migrates the database at startup (see [Migrations](#migrations)) |
| `SQUADOPT_VERSION` | _(unused)_ | `latest` | Tag of the [published images](#published-images) the production stack pulls, such as `1.0.0` or `dev`. Read by Compose from the shell or `infra/.env`, not from `.env.prod` |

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
