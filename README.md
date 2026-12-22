<h1 align="center">
  <img src="docs/assets/squadopt-logo.svg" alt="SquadOpt" width="460">
</h1>

<p align="center"><em>Prescriptive analytics engine for team formation — blending HR management with Operations Research.</em></p>

Instead of guessing who works best where, SquadOpt treats team formation as a **multi-objective MILP**: it allocates each person's time, in 0.2-FTE steps, to the skills a project needs, and lets managers tune objective weights to reflect their priorities.

What the app covers:

- **Organizations** — every person, project, team, skill, role and assignment belongs to an organization; users create organizations and add registered users as members by email.
- **People** — skills and levels, growth targets, preferences, affinities, weekly working pattern, vacations and availability windows, CSV import/export, and a capacity timeline.
- **Projects** — per-skill FTE needs, optional phases, an optional flexible start window, and CSV import/export.
- **Optimization** — an optimal team plus ranked alternatives, a coverage breakdown, and a batch mode that staffs several projects jointly by priority.
- **Staffing** — applying a proposed team replaces the project's assignments, which then count as committed load for every other project.

---

## Repository layout

```
squadopt/
├── frontend/          React 19 + TypeScript + Vite  (managed with bun)
├── backend/           Python 3.12 + FastAPI          (managed with uv)
├── optimizer/         Pure-Python OR engine          (managed with uv)
├── infra/
│   ├── docker-compose.dev.yml   local development
│   ├── docker-compose.yml       production
│   ├── docker-compose.e2e.yml   throwaway Postgres for the e2e suite
│   ├── helm/squadopt/           Helm chart for Kubernetes
│   ├── k3d/                     local Kubernetes cluster
│   └── terraform/               placeholder
├── scripts/
│   └── test-e2e.sh    runs Playwright against an isolated stack
├── .github/workflows/ci.yml   CI pipeline
├── Tiltfile           dev loop on the local Kubernetes cluster
├── lefthook.yml       git pre-commit hooks
├── pyproject.toml     uv workspace root (backend + optimizer)
└── mise.toml          toolchain versions and developer tasks
```

Each module has its own README:

- [frontend/README.md](frontend/README.md)
- [backend/README.md](backend/README.md)
- [optimizer/README.md](optimizer/README.md)
- [infra/README.md](infra/README.md)

---

## Prerequisites

| Tool | Purpose |
|------|---------|
| [Docker](https://docs.docker.com/get-docker/) + [Compose](https://docs.docker.com/compose/) (Docker 24+) | Postgres, the Compose stacks, the k3d cluster, e2e tests |
| [mise](https://mise.jdx.dev/getting-started.html) | Installs the rest of the toolchain and runs the developer tasks |

[mise.toml](mise.toml) pins the other tools, which `mise install` installs:

| Tool | Version | Purpose |
|------|---------|---------|
| Python | 3.12 | Backend and optimizer runtime |
| [uv](https://docs.astral.sh/uv/) | 0.13 | Python workspace (backend + optimizer) |
| [bun](https://bun.sh/) | 1 | Frontend package manager & dev server |
| [lefthook](https://lefthook.dev/) | 2 | Git pre-commit hooks (ruff, ty, biome) |
| [k3d](https://k3d.io/) | 5.9.0 | Local Kubernetes cluster |
| [kubectl](https://kubernetes.io/docs/reference/kubectl/) | 1.37.4 | Kubernetes CLI |
| [Helm](https://helm.sh/) | 4.3.3 | Installs the chart and the CloudNativePG operator |
| [Tilt](https://tilt.dev/) | 0.38.0 | Dev loop on the local cluster |

After cloning, install the tools:

```bash
mise install
```

[Activate mise](https://mise.jdx.dev/getting-started.html#activate-mise) in your shell so these tools are on your `PATH`, including when git runs the pre-commit hooks.

---

## Running SquadOpt

There are four ways to run the app. Each section below has every command it needs, and [infra/README.md](infra/README.md) explains how each setup is built.

| Way | What runs where | App at | Good for |
|-----|-----------------|--------|----------|
| [Locally with uv and bun](#run-locally-with-uv-and-bun) | API and frontend on your machine, Postgres in Docker | <http://localhost:3000> | Day-to-day development, debuggers |
| [With Docker Compose](#run-with-docker-compose) | Everything in containers: a hot-reload dev stack, or the production stack | <http://localhost:3000> (dev), <http://localhost> (prod) | A full stack in one command, running a release on a server |
| [On Kubernetes with k3d](#run-on-kubernetes-with-k3d) | The production images, installed with the Helm chart on a local cluster or your own | <http://localhost:8080> (k3d) | Trying the chart, deploying to Kubernetes |
| [With Tilt](#run-with-tilt) | The dev images on the local k3d cluster, through the Helm chart, with hot reload | <http://localhost:8080> | Developing against Kubernetes |

Whichever way you choose, open the app, register an account (new accounts get the `manager` role), then create an organization: all other pages are scoped to the active organization.

---

## Run locally with uv and bun

Postgres still runs in Docker; the API and frontend run on your machine.

```bash
# 1. Clone & enter
git clone <repo-url> squadopt
cd squadopt

# 2. Install Python dependencies (backend + optimizer)
mise run install-backend

# 3. Install frontend dependencies
mise run install-frontend

# 4. Install git pre-commit hooks (lefthook: ruff, ty, biome)
mise run hooks-install

# 5. In a first terminal — Postgres on :5432
mise run infra

# 6. Create the database schema
mise run migrate

# 7. In a second terminal — API server
mise run run-backend      # runs on http://localhost:8000

# 8. In a third terminal — Frontend dev server
mise run run-frontend     # runs on http://localhost:3000
```

The Vite dev server proxies `/api` to `http://localhost:8000`, so the frontend needs no extra configuration. Stop Postgres with `mise run down-infra`.

---

## Run with Docker Compose

### Development stack

Hot reload for the frontend, backend and optimizer, with Postgres:

```bash
# Start (from the repo root)
mise run dev              # docker compose -f infra/docker-compose.dev.yml up

# In a second terminal, once the stack is up — create the database schema
docker compose -f infra/docker-compose.dev.yml exec backend uv run alembic upgrade head

mise run logs             # tail the logs
mise run down             # stop and remove the containers
```

| Service  | URL |
|----------|-----|
| Frontend | <http://localhost:3000> |
| Backend  | <http://localhost:8000> |
| API docs | <http://localhost:8000/docs> |
| Postgres | `localhost:5432` |

### Production stack

Create the secrets file (git-ignored) and replace every value in it:

```bash
cp infra/.env.prod.example infra/.env.prod
```

Then build and start the stack from your checkout:

```bash
mise run build            # build the images only
mise run prod             # build and start: docker compose -f infra/docker-compose.yml up --build
mise run down-prod        # stop and remove the containers
```

The frontend is served on <http://localhost:80> and the backend on <http://localhost:8000>. The backend migrates the database each time it starts.

### Run a published release

To run a [published release](infra/README.md#published-images) without building, pull its images. The host only needs `infra/docker-compose.yml` and `infra/.env.prod`, not the whole repository:

```bash
SQUADOPT_VERSION=1.0.0 docker compose -f infra/docker-compose.yml pull
SQUADOPT_VERSION=1.0.0 docker compose -f infra/docker-compose.yml up -d
```

Set `SQUADOPT_VERSION` in your shell or in `infra/.env` (not in `.env.prod`). Pin an exact version so a later `pull` doesn't upgrade you unexpectedly, and read the release notes before raising it, since the backend migrates the database at startup.

### Several backend replicas

Every replica would migrate at startup and race on the schema (`docker compose up --scale backend=2`). Set `RUN_MIGRATIONS=false` on the backend service, and run the migration once, as its own step, before starting or upgrading the replicas:

```bash
docker compose -f infra/docker-compose.yml run --rm -e RUN_MIGRATIONS=false backend alembic upgrade head
```

### Back up and restore

```bash
mise run backup-db                                        # writes backups/team_manager-<timestamp>.dump
mise run restore-db backups/team_manager-20260101-030000.dump
```

See [backend/README.md](backend/README.md#backups) for what these do.

---

## Run on Kubernetes with k3d

### Create the local cluster

The cluster needs only Docker and the tools `mise install` installs. Ports 8080 and 5005 must be free on the host.

```bash
mise run cluster-up       # create the cluster, or finish setting it up; safe to run again
mise run cluster-down     # delete the cluster and its registry
```

`cluster-up` takes a minute or two the first time, and switches `kubectl` to the `k3d-squadopt` context. See [infra/README.md](infra/README.md#local-kubernetes) for what's in the cluster.

### Install the chart on the local cluster

Build the production images from your checkout and push them to the cluster's registry:

```bash
TAG=$(git rev-parse --short HEAD)
docker build --target production -t localhost:5005/squadopt-backend:$TAG -f backend/Dockerfile .
docker build --target production -t localhost:5005/squadopt-frontend:$TAG frontend
docker push localhost:5005/squadopt-backend:$TAG
docker push localhost:5005/squadopt-frontend:$TAG
```

Create the JWT secret, then install the chart with Postgres from CloudNativePG, attached to the cluster's Gateway:

```bash
kubectl create namespace squadopt
kubectl -n squadopt create secret generic squadopt-jwt \
  --from-literal=JWT_SECRET="$(openssl rand -hex 32)"

helm install squadopt infra/helm/squadopt -n squadopt --wait \
  --set postgresql.enabled=true \
  --set 'httpRoute.parentRefs[0].name=shared' \
  --set 'httpRoute.parentRefs[0].namespace=gateway-system' \
  --set backend.image.repository=k3d-squadopt-registry:5000/squadopt-backend \
  --set backend.image.tag=$TAG \
  --set frontend.image.repository=k3d-squadopt-registry:5000/squadopt-frontend \
  --set frontend.image.tag=$TAG
```

The app is at <http://localhost:8080>. To deploy a code change, build and push under a new `TAG`, then run the same command with `helm upgrade` instead of `helm install`. To remove it, database included:

```bash
helm uninstall squadopt -n squadopt
kubectl -n squadopt delete clusters.postgresql.cnpg.io squadopt-postgresql
kubectl -n squadopt delete secret squadopt-jwt
```

Uninstall it before you run [Tilt](#run-with-tilt), which uses the same names.

### Install on your own cluster

Check [what the cluster needs](infra/README.md#what-the-cluster-needs) first. Then create the secrets:

```bash
kubectl create namespace squadopt

# Signs access and refresh tokens
kubectl -n squadopt create secret generic squadopt-jwt \
  --from-literal=JWT_SECRET="$(openssl rand -hex 32)"

# Only with your own Postgres. URL-encode special characters in the password.
kubectl -n squadopt create secret generic squadopt-database \
  --from-literal=DATABASE_URL='postgresql+psycopg://user:password@host:5432/squadopt'
```

To use other names, set `jwt.existingSecret` and `database.existingSecret`. Write your settings to a `my-values.yaml`:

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

Or, to go through an Ingress controller instead of a Gateway:

```yaml
httpRoute:
  enabled: false
ingress:
  enabled: true
  className: nginx
  host: squadopt.example.com
  annotations:
    # Long solves need more than ingress-nginx's 60 s default
    nginx.ingress.kubernetes.io/proxy-read-timeout: "300"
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

The backend pods stay in `Init` until the database is up and migrated. If they don't get past it, read the migration's logs:

```bash
kubectl -n squadopt logs -l app.kubernetes.io/component=migration --all-containers
```

To upgrade, back up the database first if you may need to return to the old schema: [`helm rollback`](infra/README.md#migrations-and-upgrades) doesn't undo migrations.

```bash
helm upgrade squadopt oci://ghcr.io/maxencequeyrel/charts/squadopt --version X.Y.Z \
  -n squadopt -f my-values.yaml --wait
```

`helm uninstall squadopt -n squadopt` keeps the CloudNativePG database, and installing again under the same name picks it up. To delete the database **and its data**:

```bash
kubectl -n squadopt delete clusters.postgresql.cnpg.io squadopt-postgresql
```

---

## Run with Tilt

Runs the dev images on the local k3d cluster, deployed through the Helm chart, with hot reload. It needs the [local cluster](#create-the-local-cluster), without a release [installed by hand](#install-the-chart-on-the-local-cluster):

```bash
mise run cluster-up       # once: create the cluster
mise run tilt             # or plain `tilt up`
```

Tilt builds the images, deploys them with a CloudNativePG database, migrates it and serves the app at <http://localhost:8080>. Edits under `backend/src`, `optimizer/src` and `frontend/src` reach the running containers without an image rebuild.

- Press space to open the Tilt UI, or go to <http://localhost:10350>.
- After writing a migration, click the `migrate` button in the UI, or run `tilt trigger migrate`.
- Ctrl-C stops Tilt but leaves the app running.
- `tilt down` deletes the app and its database.

See [infra/README.md](infra/README.md#tilt-dev-loop) for what each kind of edit does.

---

## All mise tasks

Run a task with `mise run <task>`, or several in parallel with `mise run <task> ::: <task>`.

```
mise run dev                 Start full stack in dev mode (Docker, hot-reload)
mise run build               Build production images without starting them
mise run prod                Build and start production stack (Docker)
mise run down                Stop dev containers
mise run down-prod           Stop production containers
mise run logs                Tail dev container logs
mise run infra               Start only Postgres (for local backend/frontend dev)
mise run down-infra          Stop the Postgres container
mise run backup-db           Dump the production database to backups/
mise run restore-db <file>   Replace the production database with a dump
mise run cluster-up          Create the local k3d cluster
mise run cluster-down        Delete the local k3d cluster and its registry
mise run tilt                Run the app on the local cluster with hot reload (Tilt)

mise run sync                Sync the whole Python workspace from the lockfile (all groups)
mise run install-backend     Install backend + optimizer dependencies (uv sync)
mise run install-frontend    Install frontend dependencies (bun install)
mise run hooks-install       Install git pre-commit hooks (lefthook)
mise run migrate             Apply database migrations to the dev database
mise run run-backend         Run API server locally with hot-reload
mise run run-frontend        Run frontend dev server locally

mise run test                Run all tests (optimizer + API)
mise run test-optimizer      Run optimizer unit tests only
mise run test-api            Run backend API tests only (needs Postgres: mise run infra)
mise run test-e2e            Run frontend Playwright end-to-end tests
mise run test-e2e-headed     Run e2e tests with the browser window visible
mise run test-e2e-ui         Run e2e tests in Playwright's interactive UI mode

mise run lint-backend        Lint optimizer + backend with ruff
mise run format-backend      Format optimizer + backend with ruff
mise run typecheck-optimizer Type-check the optimizer with ty
mise run typecheck-backend   Type-check the backend with ty
mise run lint-frontend       Lint frontend with biome
mise run lint-chart          Lint the Helm chart and render it with its default, dev and Ingress values
mise run format-frontend     Format frontend with biome

mise tasks                   List tasks with their descriptions
mise run clean               Remove caches and build artifacts
```

### Backend tests use their own database

`mise run test-api` runs against a separate `team_manager_test` database on the dev Postgres (`:5432`, started by `mise run infra`). It never touches the dev `team_manager` database. The task creates the test database if it doesn't exist, applies the Alembic migrations, then runs pytest. Each test's writes are rolled back at teardown, but a few tests commit for real, so [backend/tests/conftest.py](backend/tests/conftest.py) aborts the run if `DATABASE_URL` names any other database.

To use another Postgres server, override the test URL (the database name must stay `team_manager_test`): `TEST_DATABASE_URL=postgresql+psycopg://user:pass@host:5433/team_manager_test mise run test-api`. `mise run test-api` ignores `DATABASE_URL`.

### End-to-end tests run in their own stack

`mise run test-e2e` (and its `-headed` / `-ui` variants) never touches the app you run by hand, so you can keep `mise run run-backend` + `mise run run-frontend` up while it runs:

| | Manual app | E2E run |
|---|---|---|
| Frontend (Vite) | `:3000` | `:3001` |
| Backend (uvicorn) | `:8000` | `:8001` |
| Postgres | `:5432`, persistent volume | `:5433`, `tmpfs` ([infra/docker-compose.e2e.yml](infra/docker-compose.e2e.yml)), removed after the run |

[scripts/test-e2e.sh](scripts/test-e2e.sh) starts the e2e Postgres, applies the Alembic migrations, runs the backend on `:8001` and lets Playwright start its own Vite on `:3001`. Docker must be running.

---

## Continuous integration

Every pull request (and every push to `main`/`dev`) runs [.github/workflows/ci.yml](.github/workflows/ci.yml), which mirrors the mise tasks above as independent, parallel jobs:

| Job | What it runs |
|-----|--------------|
| `lint-backend` | `mise run lint-backend` (ruff) |
| `format-backend` | `ruff format --check` over `optimizer/src` and `backend/src` |
| `typecheck-optimizer` | `mise run typecheck-optimizer` (ty) |
| `typecheck-backend` | `mise run typecheck-backend` (ty) |
| `test-optimizer` | `mise run test-optimizer` (pytest) |
| `test-api` | `mise run test-api` against a Postgres service container (creates and migrates `team_manager_test`, then runs pytest) |
| `lint-frontend` | `mise run lint-frontend` (biome) |
| `format-frontend` | `biome format` check (no `--write`) over the frontend source |
| `build-frontend` | `bun run build` (`tsc -b && vite build`) |
| `build-images` | Builds the `production` targets of both images for `linux/amd64`, without pushing them |
| `lint-chart` | `mise run lint-chart` (`helm lint` and `helm template`) |
| `install-chart` | Creates the k3d cluster with `mise run cluster-up`, imports the images from `build-images`, installs the chart with CloudNativePG, then checks that `/ready` answers and `/` serves the frontend through the Gateway on `localhost:8080` |
| `e2e` | `mise run test-e2e` (Playwright), which provisions its own Postgres — only on pushes to `main` or a manual [workflow dispatch](../../actions/workflows/ci.yml), since it spins up the full stack |

`build-images`, `lint-chart` and `install-chart` run only on pull requests, and only when they change `backend/`, `frontend/`, `optimizer/`, `infra/`, `pyproject.toml`, `uv.lock`, `mise.toml` or the workflow itself: a docs-only change skips them. `install-chart` starts once `build-images` has built both images.

Pull requests also get a `license/cla` check from the [CLA Assistant](https://cla-assistant.io) GitHub App, which checks that every commit author has signed the [Contributor License Agreement](CLA.md) (see [CONTRIBUTING.md](CONTRIBUTING.md)).

A job failing blocks the PR from merging once branch protection on `main`/`dev` requires these checks (Settings → Branches → Branch protection rules → "Require status checks to pass").

---

## Releasing

Pushing a `vX.Y.Z` tag runs [.github/workflows/release.yml](.github/workflows/release.yml). It builds the `production` targets of `backend/Dockerfile` and `frontend/Dockerfile` for `linux/amd64` and `linux/arm64`, pushes them to `ghcr.io/maxencequeyrel/squadopt-backend` and `ghcr.io/maxencequeyrel/squadopt-frontend` tagged `X.Y.Z`, `X.Y` and `latest`. It then pushes the Helm chart to `oci://ghcr.io/maxencequeyrel/charts/squadopt` with version and `appVersion` `X.Y.Z`, and creates a GitHub Release with generated notes. A pre-release tag (`vX.Y.Z-rc.1`) is pushed under its full version only, without `X.Y` or `latest`, and its GitHub Release is marked as a pre-release.

1. On `main`, set the new version in all three manifests: `version` in `backend/pyproject.toml` and `optimizer/pyproject.toml`, and in `frontend/package.json`. The API reads its version (`/docs`, `/openapi.json`) from the installed `squadopt-api` package, so there's nothing else to edit.
2. Run `uv lock` so `uv.lock` records the new workspace versions. The backend image installs with `uv sync --frozen`, which never updates the lockfile itself.
3. Commit, then tag and push:

   ```bash
   git tag -a v1.0.0 -m "v1.0.0"
   git push origin v1.0.0
   ```

Pushes to `dev` and `main` also publish images, tagged `sha-<short>` and with the branch name, once their checks pass (see [Published images](infra/README.md#published-images)). GHCR creates each package private, so after its first push make it public: both images and the chart (see [Making packages public](infra/README.md#making-packages-public)). See [Run a published release](#run-a-published-release) and [Install on your own cluster](#install-on-your-own-cluster).

---

## Configuration

The defaults match the local stack, except that the backend refuses to start with the default `JWT_SECRET` unless `DEBUG=true`. `mise run run-backend` and the Docker dev stack set `DEBUG=true`; local `alembic` and `backend/scripts/*.py` commands need it too (prefix the command with `DEBUG=true`, or put it in `backend/.env`), or a real `JWT_SECRET`. [.env.example](.env.example) lists every variable:

```dotenv
# Backend
DEBUG=true
CORS_ORIGINS=http://localhost:3000
DATABASE_URL=postgresql+psycopg://team_manager:team_manager@localhost:5432/team_manager
# Must be changed whenever DEBUG=false: the backend refuses to start with it.
JWT_SECRET=change-me
JWT_ACCESS_TTL_MINUTES=15
REFRESH_TTL_DAYS=30
# Time limit of each CBC call, and the time budget of a solve's start-date scan.
# Keep the frontend nginx proxy_read_timeout above the worst-case request time.
SOLVER_TIME_LIMIT_SECONDS=10
SOLVER_START_SCAN_BUDGET_SECONDS=60

# Frontend (prefix with VITE_ to expose to the browser)
VITE_API_URL=http://localhost:8000
```

To override a value, export it as an environment variable. The backend also reads a `.env` file from the directory it runs in, which is `backend/` for `mise run run-backend`. Vite reads its own `.env` from `frontend/`. The Docker stacks set their variables in the compose files.

All data is in **Postgres** (`DATABASE_URL`): users, roles, permissions, refresh tokens, organizations and organization members, and each organization's business data (skills, roles, tags, people, projects, assignments, teams), managed with SQLAlchemy + Alembic — see [backend/README.md](backend/README.md#data-layer).

---

## Optimization model

The solver (`optimizer/`) formulates team formation as a **Mixed-Integer Linear Program (MILP)** solved with [PuLP](https://coin-or.github.io/pulp/) / CBC. It decides how many days per week each person gives to each required skill. A project is staffed through its **phases** (at least one), and each phase is a **scope** with its own skill requirements and optional date range. The model below describes one scope; multiple phases, alternatives, start windows and portfolios extend it.

### Allocation grid

Every allocation is a whole number of **steps** of 0.2 FTE, one working day per week; 5 steps make one full-time person. Each skill requirement $k$ has:

- a minimum level $m_k \in [0, 5]$,
- an FTE need $f_k \in [0.2, 5]$ on the grid, i.e. $D_k = 5 f_k$ steps,
- a split limit $n_k$ (`max_people`) between $\lceil f_k \rceil$ and $D_k$, defaulting to $\lceil f_k \rceil$, so the need goes to as few people as possible.

Because of the grid, 1 FTE across two people is 0.8 + 0.2 or 0.6 + 0.4, never 0.5 + 0.5.

### Sets and indices

| Symbol | Definition |
|--------|-----------|
| $P$ | Feasible candidates of the scope (see [Availability and feasibility](#availability-and-feasibility)) |
| $K$ | Skill requirements of the scope |
| $P_k \subseteq P$ | Candidates qualified for skill $k$: $l_{ik} \geq m_k$ |
| $i, j$ | Indices over persons in $P$ |
| $k$ | Index over skills in $K$ |

### Parameters

| Symbol | Definition |
|--------|-----------|
| $D_k,\, n_k,\, m_k$ | Steps needed, split limit and minimum level of skill $k$ |
| $A_i$ | Person $i$'s availability in steps over the scope: $\lfloor 5 \cdot \text{avail}_i \rfloor$ (see [Availability and feasibility](#availability-and-feasibility)) |
| $l_{ik}$ | Person $i$'s proficiency in skill $k$, from 0 to 5 (0 if absent) |
| $c_i$ | Person $i$'s cost efficiency from seniority: junior 1, mid 2/3, senior 1/3, lead 0 |
| $G_i,\, R_i$ | Skill IDs person $i$ wants to grow in, and prefers to work on |
| $a_{ij}$ | Affinity between persons $i$ and $j$, in $[-5, +5]$: the mean of both directions (see [Constraints](#constraints)) |
| $N$ | Steps the scope must staff (see [Need](#need)) |
| $w_\text{perf},\, w_\text{chem},\, w_\text{grow},\, w_\text{cost},\, w_\text{pref},\, w_\text{hand}$ | Objective weights in $[0, 1]$ (defaults 0.25, 0.25, 0.25, 0.25, 0, 0) |
| $\varepsilon$ | Headcount tie-break, $10^{-3}$ |

### Decision variables

$$d_{ik} \in \{0, \dots, \min(A_i, D_k)\} \quad \forall k \in K,\; i \in P_k \qquad \text{(steps person } i \text{ gives to skill } k\text{)}$$

$$y_{ik} \in \{0, 1\} \quad \forall k \in K,\; i \in P_k \qquad \text{(1 if person } i \text{ fills skill } k \text{ at all)}$$

$$x_i \in \{0, 1\} \quad \forall i \in P \qquad \text{(1 if person } i \text{ is selected)}$$

$$w_{ij} \geq 0 \quad \forall i < j,\; a_{ij} > 0 \qquad \text{(FTE the pair shares; only when } N > 5\text{)}$$

$$z_{ij} \geq 0 \quad \forall i < j,\; a_{ij} < 0 \qquad \text{(1 when both are selected)}$$

People below a skill's minimum level get no variable for it, so `min_level` is a hard rule.

### Per-share score

Each step a person gives to a skill earns:

$$\sigma_{ik} = w_\text{perf} \cdot \frac{l_{ik}}{5} \;+\; w_\text{grow} \cdot [k \in G_i] \;+\; w_\text{cost} \cdot c_i \;+\; w_\text{pref} \cdot [k \in R_i]$$

The performance term rewards higher levels in the skill actually filled. The cost term favours less senior, cheaper staff when they are qualified enough.

### Objective function (maximisation)

$$\max \quad \underbrace{\sum_{k \in K} \sum_{i \in P_k} \sigma_{ik} \cdot \tfrac{d_{ik}}{5} \;+\; w_\text{chem} \!\!\sum_{a_{ij} > 0}\!\! a_{ij}\, w_{ij} \;+\; w_\text{chem} \!\!\sum_{a_{ij} < 0}\!\! a_{ij}\, z_{ij}}_{\text{quality (the reported score)}} \;-\; \varepsilon \Bigl(\sum_{i} x_i + \sum_{i,k} y_{ik}\Bigr)$$

Scores are weighted by FTE, so the score reflects the capacity delivered, not headcount. Every quality term is headcount-neutral, so the small $\varepsilon$ penalty breaks ties towards fewer people and fewer, fuller shares, without ever overriding quality.

### Constraints

**Allocation** — linking, skill need, split limit and personal capacity:

$$y_{ik} \leq d_{ik} \leq \min(A_i, D_k) \cdot y_{ik} \qquad \forall k,\; i \in P_k$$
$$\sum_{i \in P_k} d_{ik} \leq D_k \qquad\qquad \sum_{i \in P_k} y_{ik} \leq n_k \qquad \forall k \in K$$
$$\sum_{k \,:\, i \in P_k} d_{ik} \leq A_i \qquad \forall i \in P$$

One person may fill several skills; their shares add up within their availability.

**Selection** — a person is selected exactly when they fill at least one skill:

$$y_{ik} \leq x_i \leq \sum_{k \,:\, i \in P_k} y_{ik}$$

**Staffing** — the scope staffs exactly its need:

$$\sum_{k \in K} \sum_{i \in P_k} d_{ik} = N$$

**Chemistry** — positive affinity rewards the FTE two people share, with each person's shared FTE over all their pairs capped by their own allocation:

$$\sum_{j \,:\, a_{ij} > 0} w_{ij} \leq \frac{1}{5} \sum_{k} d_{ik} \qquad \forall i \in P$$

Total positive chemistry is therefore bounded by $N/10$ FTE and saturates at the smallest team, so adding people never creates extra pairs to reward. A need of at most one FTE ($N \leq 5$) is ideally one person, so it earns no chemistry bonus; otherwise friends would be rewarded for splitting it. Negative affinity is friction that doesn't shrink with a part-time share, so it is penalised whenever both people are selected:

$$z_{ij} \geq x_i + x_j - 1$$

Affinities are stored per person and can be one-way, so a pair's $a_{ij}$ is the mean of both directions, $(\text{aff}_i(j) + \text{aff}_j(i)) / 2$, where a missing entry counts as 0. It is symmetric, so the result doesn't depend on candidate order, and it stays within $[-5, +5]$.

### Need

The need $N$ is not simply $\sum_k D_k$: each skill is capped by what its qualified people can supply. It is computed by an auxiliary MILP that maximises $\sum d_{ik}$ under the allocation constraints only. It is solved jointly because one person's availability may be claimed by several skills. A short supply therefore becomes partial coverage instead of an error, and the staffing constraint can always be met. When phases of one project overlap, they share people, so the project's total need is sized the same way over every phase at once (see [Phased projects](#phased-projects)).

The result reports, per scope, the required, staffed and available FTE and each skill's covered FTE. It is `fully_covered` when every scope staffs its required FTE and meets every skill's FTE. `max_score` is an upper bound for the weights: every per-share factor at 1 over the whole need, plus all shared FTE at maximum affinity.

### Availability and feasibility

An allocation is flat: a person gives the same FTE on every day of the scope. So it must fit the person's tightest period, not their average. `POST /teams/{id}/apply` checks the same thing: it replaces the project's assignments for every phase the team covers, staffed or listed in its coverage (a solved team lists every phase, so it replaces them all), and rejects the team if a person's summed assignments, new and kept, exceed 1.0 FTE on any day.

Each day $d$ has a working ratio, vacations aside:

1. the day's capacity is the lowest ratio of the `availability_windows` covering $d$, or the base ratio $\min(\text{working\_days\_per\_week} / 5,\, 1)$ when no window covers it;
2. the person's committed assignments on other projects that day are subtracted from that capacity, floored at 0: $r_i(d) = \max(\text{capacity}_i(d) - \text{committed}_i(d),\, 0)$.

A window describes the person's working pattern (a part-time stint, say), so it replaces the base ratio but never hides load already committed elsewhere.

Commitments and windows are capped **per period**, while vacations are **averaged** over the scope. One week off doesn't rule someone out of a three-month phase. Instead, the capacity a vacation removes is spread evenly over the scope, as if it were a flat load:

$$v_i = \frac{\displaystyle\sum_{d \in \mathcal{D} \,\cap\, \text{vacations}_i} r_i(d)}{|\mathcal{D}|} \qquad\qquad \text{avail}_i = \max\Bigl(\min_{d \in \mathcal{D}} r_i(d) - v_i,\; 0\Bigr)$$

where $\mathcal{D}$ is the days of the scope's date range. $\text{avail}_i$ is the most FTE the person can hold flat over the scope (`availability.flat_availability`). When only vacations vary over the scope, it equals the day-weighted average of the daily ratios, vacation days counting as 0.

For example, take a four-week phase and a person booked at 0.6 FTE elsewhere in its first two weeks. Their day-weighted average is 0.7, but a flat 0.6 would put them at 1.2 FTE in those weeks. Their availability is 0.4. Someone booked full time for any part of a scope can't be staffed on it at all.

A person is feasible for a scope if $A_i = \lfloor 5 \cdot \text{avail}_i \rfloor \geq 1$. The `available_fte` reported per phase sums the candidates' $A_i / 5$ for that phase alone. A person counts in every phase they could staff, even when overlapping phases compete for them.

A scope without dates uses the base ratio and has no vacation share. It overlaps every other scope.

### Phased projects

Each phase $t$ is its own scope. All phases are solved in a **single MILP**. Variables become phase-indexed ($d_{ikt}$, $x_{it}$, …), and every phase keeps its own constraints and need $N_t$.

Phases may overlap in time, and overlapping phases **share each person's availability**. The phases a person can staff cut the timeline into periods at every phase boundary. In each period $\pi$ where two or more of them are active (the set $T_\pi$), the person's summed allocations must fit:

$$\sum_{t \in T_\pi} \sum_k d_{ikt} \;\leq\; \Bigl\lfloor 5 \cdot \max\Bigl(\min_{d \in \pi} r_i(d) - \max_{t \in T_\pi} v_{it},\; 0\Bigr) \Bigr\rfloor$$

Each phase's vacation share $v_{it}$ is spread over that phase, never over the period. When several phases are active, the largest share applies. A period with a single active phase needs no such constraint: that phase's own cap $A_{it}$ is already the lowest over its periods. A phase without dates is active in every period.

Two overlapping phases can then compete for the same person, so together they may staff less than $\sum_t N_t$. Each phase staffs at most its own need, $\sum_{i,k} d_{ikt} \leq N_t$, and the project staffs exactly its joint need:

$$\sum_t \sum_{i,k} d_{ikt} = N_\text{joint}$$

$N_\text{joint}$ is computed like $N$, but over every phase at once under these period constraints. Without overlaps it is $\sum_t N_t$, so every phase staffs exactly its need. With overlaps, the objective decides which phase gets a contested person, and the other phase is reported as not fully covered. `max_score` is still built from each phase's own $N_t$, so it stays an upper bound.

With $w_\text{hand} = 0$ and no overlapping phases, the objective is separable, so the optimum equals solving each phase alone. With $w_\text{hand} > 0$, the FTE a person keeps between consecutive phases is rewarded, for every person feasible in both:

$$h_{it} \geq 0, \qquad h_{it} \leq \frac{1}{5} \sum_k d_{ikt}, \qquad h_{it} \leq \frac{1}{5} \sum_k d_{ik,t+1}$$

$$\max \quad \sum_t \text{quality}_t \;+\; w_\text{hand} \sum_{t} \sum_{i} h_{it} \;-\; \varepsilon \cdot \text{headcount}$$

At the optimum $h_{it} = \min(a_{it}, a_{i,t+1})$, the smaller of the person's two allocations. Rewarding retained FTE rather than retained people avoids rewarding a need split across more people. Retention is rewarded, not required: the solver keeps someone across phases when they remain a good-enough fit, trading marginal per-phase quality for team stability.

### Alternatives

`solve_pool` returns the optimum and up to `n_alternatives` (default 2) ranked alternatives. After each solve, a no-good cut over the selected (phase, person) picks $S$ forces the next team to drop at least $\delta$ of them (`min_difference`, default 2):

$$\sum_{(i,t) \in S} x_{it} \leq |S| - \min(\delta, |S|)$$

Alternatives therefore differ in people, not merely in allocations, and phased projects are ranked by total project score.

Both `n_alternatives` (0–5) and `min_difference` (1–5) come from the `/optimization/solve` request; the optimization panel exposes `min_difference` as "Swap at least N assignments per alternative", an assignment being one (phase, person) pick. Every alternative must also staff exactly the optimum's need. In a tight pool, few teams can do that while dropping $\delta$ picks from every earlier team, so fewer alternatives than requested can come back, even none. The panel then says how many it found, and lowering `min_difference` to 1 admits teams that swap a single assignment.

### Flexible start window

When a project has a `start_window`, `solve_pool_over_starts` also picks the start date. Candidate starts are weekly from the window's start to its end; the API caps the window at 52 candidates. At each candidate, the whole schedule (every phase's date range) is shifted rigidly so its earliest date lands on the candidate, and the optimum is solved there. Candidates rank fully covered first, then highest score, then earliest start. The full pool of alternatives is built at the best start only. The scan has a 60 s budget by default (`SOLVER_START_SCAN_BUDGET_SECONDS`): once spent, the remaining starts are skipped and left out of the candidates, and the best start is chosen among those evaluated. If every start evaluated by then is infeasible, the solve reports the project as infeasible (409), even though a skipped later start might have been feasible.

### Portfolio (batch) solve

`solve_portfolio` staffs several projects that compete for the same people in **one model**:

- each scope may be staffed **below** its need ($\sum d \leq N$), so competing projects trade staffing instead of making the model infeasible;
- each person's allocations follow the same period rule as [phased projects](#phased-projects), applied across every scope of every project. Each scope is capped by its own $A_i$. In each period where two or more of the person's scopes are active, their summed allocations must fit that period's lowest working ratio, minus the largest vacation share among those scopes. A scope without dates overlaps everything. A single-project solve and a portfolio of that one project therefore agree on what a person can take on;
- the objective is **lexicographic** over priority tiers (`critical`, `high`, `medium`, `low`): first the staffed steps of critical projects are maximised and held as a floor, then those of the next tier, and so on, and finally the summed quality of every project minus the headcount tie-break. A higher tier is never short-staffed to benefit a lower one.

Chemistry and handover only count within a project. In the API's batch mode, the selected projects' own assignments are freed and re-optimised, and every other project's assignments count as committed load; projects with a start window are solved at their planned dates.

### Infeasibility diagnosis

The need is sized to what the pool can staff, so a single-project solve is not expected to be infeasible. Overlapping phases that compete for a person don't make it infeasible either: their joint need is sized under the same period constraints. As a safety net, if the hard constraints admit no team, the solver reports each phase that can't be staffed to its need on its own:

| Reason | Meaning |
|--------|---------|
| `fte_not_reachable` | The phase can't be staffed to its need; not expected to occur |

A portfolio solve can't be infeasible: staffing nothing meets every one of its constraints.

A solver failure is not infeasibility. Each CBC call has a 10 s time limit by default (`SOLVER_TIME_LIMIT_SECONDS`) and a 1e-5 relative gap. A call that times out with a feasible solution uses the best one found. If CBC fails or times out before finding any solution, the solver raises `SolverError`, and `/solve` and `/solve-batch` return **503** with the solver's message instead of a 409 with conflicts. When the optimum is found but the search for an alternative times out, `/solve` returns the teams found so far.

---

## License

Copyright (C) 2026 Maxence Queyrel.

The source code is released under the [GNU Affero General Public License v3.0](LICENSE) (SPDX: `AGPL-3.0-only`). You may use, modify and redistribute it, but if you run a modified version and let other people use it over a network, for example as a hosted service, you must offer them its complete source code under the same license.

Code published before the move to the AGPL stays available under the MIT License it was released with.

### Commercial license

Organizations that can't meet the AGPL's terms, for example to offer a modified SquadOpt as a closed-source hosted service or to ship it inside a proprietary product, can get a commercial license instead. To ask for one, [open an issue](https://github.com/MaxenceQueyrel/squadopt/issues/new) on this repository.

### Contributing

Outside contributions are accepted under a [Contributor License Agreement](CLA.md), which lets the project keep offering the code under both the AGPL and the commercial license. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Trademark

<img src="docs/assets/squadopt-icon.svg" alt="SquadOpt icon" width="64" align="right">

"SquadOpt" and the SquadOpt logo are trademarks of Maxence Queyrel. The AGPL covers the code only and grants no right to use the name or logo. You may fork and modify the code, but a redistributed or hosted fork must use a different name and logo and must not suggest that it is endorsed by the SquadOpt project.
