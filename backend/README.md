# Backend

Python 3.12 + FastAPI application layer, managed with **uv** as part of a uv workspace.

The backend depends on the `optimizer` workspace package — install from the **repo root**, not from this directory.

---

## Prerequisites

| Tool | Minimum version |
|------|----------------|
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | 0.5 |
| Python | 3.12 (installed automatically by uv) |

---

## Install dependencies

Run from the **repo root** (installs the full workspace: backend + optimizer):

```bash
mise run install-backend   # runs: uv sync --all-groups
```

This installs both runtime and dev dependencies (pytest, ruff, httpx) for all workspace members.

---

## Run the API server

```bash
# From repo root (recommended)
mise run run-backend

# Or manually from the backend directory
cd backend
DEBUG=true uv run uvicorn api.main:app --reload --port 8000
```

API is available at <http://localhost:8000>.  
Interactive docs: <http://localhost:8000/docs> (Swagger UI) / <http://localhost:8000/redoc>.

---

## Environment variables

Export them, or set them in `backend/.env` (copy from `.env.example`), which the backend reads from the directory it runs in:

| Variable | Default | Description |
|----------|---------|-------------|
| `DEBUG` | `false` | Enable debug mode (`.env.example` sets `true` for local development) |
| `CORS_ORIGINS` | `http://localhost:3000` | Comma-separated allowed origins |
| `DATABASE_URL` | `postgresql+psycopg://team_manager:team_manager@localhost:5432/team_manager` | Postgres connection string — auth and business data, see [Database](#database) |
| `JWT_SECRET` | `change-me` | Signing secret for access/refresh tokens. The backend refuses to start with the default unless `DEBUG=true` |
| `JWT_ACCESS_TTL_MINUTES` | `15` | Access token lifetime |
| `REFRESH_TTL_DAYS` | `30` | Refresh token lifetime |
| `SOLVER_TIME_LIMIT_SECONDS` | `10` | Time limit of each CBC call. A call that times out without any solution fails the solve with 503 |
| `SOLVER_START_SCAN_BUDGET_SECONDS` | `60` | Time budget of the start-date scan of a project with a `start_window`; `0` evaluates the first start only. See [infra/README.md](../infra/README.md#solver-time-limits) for how both relate to the proxy timeout |

---

## Project structure

```
backend/
├── src/api/
│   ├── main.py             FastAPI app + middleware setup
│   ├── core/
│   │   └── config.py       Pydantic Settings (reads env vars)
│   ├── db/                 SQLAlchemy layer (Postgres)
│   │   ├── base.py         Declarative Base
│   │   ├── session.py      Engine, SessionLocal, get_db() and Transaction dependencies
│   │   └── models.py       User, Role, Permission, RefreshToken, ...
│   ├── models/             Pydantic domain models (Person, Project, Skill, Team)
│   ├── schemas/
│   │   └── auth.py         Pydantic request/response models for the auth router
│   ├── repositories/
│   │   ├── catalog_repository.py     Skills/roles/tags on Postgres (CatalogRepository)
│   │   ├── person_repository.py      People and their skill/tag/affinity links
│   │   ├── project_repository.py     Projects, phases, requirements, excluded tags
│   │   ├── assignment_repository.py  Assignments and the per-organization lock
│   │   └── team_repository.py        Saved teams
│   ├── v1/                 API v1 routers
│   │   ├── router.py       Aggregates all v1 routes under /api/v1
│   │   ├── auth.py         Register/login/refresh/logout/me + user management
│   │   ├── people.py
│   │   ├── projects.py
│   │   ├── roles.py
│   │   ├── skills.py
│   │   ├── tags.py
│   │   ├── teams.py
│   │   └── optimization.py
│   └── utils/
├── alembic/                Migrations (auth and business data)
│   └── versions/
├── scripts/
│   ├── bootstrap_manager.py  One-off CLI to promote the first manager account
│   ├── create_test_db.py     Creates the test database (used by mise run test-api)
│   ├── import_json_data.py   One-off copy of the legacy JSON data files into the business tables
│   └── wait_for_db.py        Waits for the database or its migrations (used by the Helm chart)
└── tests/
```

---

## API endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/health` | Liveness check: always 200 while the process is up (no auth) |
| GET | `/ready` | Readiness check: 200 if Postgres answers `SELECT 1`, else 503 (no auth) |
| POST | `/api/v1/auth/register` | Create a user account (assigned the `employee` role) |
| POST | `/api/v1/auth/login` | Verify credentials, issue an access token + refresh cookie |
| POST | `/api/v1/auth/refresh` | Rotate the refresh cookie, issue a new access token |
| POST | `/api/v1/auth/logout` | Revoke the current refresh token |
| GET | `/api/v1/auth/me` | Current user + roles/permissions |
| GET | `/api/v1/auth/users` | List accounts (manager only) |
| POST | `/api/v1/auth/users/{id}/roles` | Grant/revoke a role on a user (manager only) |
| GET/POST | `/api/v1/people` | List / create people |
| GET/PUT/DELETE | `/api/v1/people/{id}` | Read / update / delete a person |
| GET/POST | `/api/v1/projects` | List / create projects |
| GET/PUT/DELETE | `/api/v1/projects/{id}` | Read / update / delete a project |
| GET/POST/PUT/DELETE | `/api/v1/skills` | Manage skills (deleting one a person has or a phase requires returns 409) |
| GET/POST/PUT/DELETE | `/api/v1/roles` | Manage roles (deleting one a person has returns 409) |
| GET/POST/PUT/DELETE | `/api/v1/tags` | Manage person tags (deleting one removes it from every person and project exclusion) |
| GET/POST | `/api/v1/teams` | List / create teams |
| POST | `/api/v1/teams/{id}/apply` | Replace the project's assignments for the phases a team covers (every phase for a solved team) with the team's |
| POST | `/api/v1/optimization/solve` | Run the assignment solver (422 for a completed project, 409 if no team is feasible, 503 if the solver fails or times out) |

Full schema available at <http://localhost:8000/docs> when the server is running.

---

## Tests

```bash
# From repo root (needs Postgres: mise run infra)
mise run test-api

# Or manually, once mise run test-api has created and migrated team_manager_test
cd backend
uv run pytest tests/ -v
```

The tests use their own `team_manager_test` database, never the dev `team_manager` one. `tests/conftest.py` defaults `DATABASE_URL` to it and aborts if `DATABASE_URL` names any other database.

Each test runs in one transaction that is rolled back at teardown: every session the app or the test opens joins it through a savepoint, so handlers still commit and roll back as usual. Tests marked `@pytest.mark.commits` (concurrent requests, scripts run as a subprocess) commit for real and delete the users and organizations they created at teardown. Either way the suite leaves no rows behind.

---

## Linting

```bash
# From repo root
mise run lint-backend

# Or manually
uv run ruff check backend/src
```

---

## Data layer

All business data is in Postgres (`api.db.business`). Each entity group has a repository in `src/api/repositories/` that has a `list/get/create/update/delete` interface and maps between the API's Pydantic models and the rows:

- `CatalogRepository`: the skills, roles and tags catalogs (`skills`, `job_roles`, `tags`).
- `PersonRepository`: `people`, with `person_skills`, `person_tags` and `person_affinities` link rows and JSONB value objects (vacations, availability windows, preferences, growth targets).
- `ProjectRepository`: `projects`, with `project_phases` and `phase_skill_requirements` in `position` order, and `project_excluded_tags`. `update` changes the kept phases in place and deletes only the removed ones, since a phase's assignments are deleted with it.
- `AssignmentRepository`: `assignments`, and `lock()`, a per-organization `pg_advisory_xact_lock`.
- `TeamRepository`: `teams`, with members and coverage as JSONB solver snapshots.

A handler gets a repository through `Depends(get_<entity>_repo)`. All of them are built on the request's `Transaction` session (`src/api/db/session.py`), which commits once after the handler returns and before the response is sent, and rolls back if the handler raises, so a request's writes land together or not at all. Repository writes flush, so a constraint violation raises `IntegrityError` inside the handler. `apply_team`, `apply_teams` and assignment create/update take the organization's assignment lock before reading anything, so concurrent ones run one after another and the over-allocation check sees the other's committed assignments.

Skill descriptions are stored only in the catalog: a person's skills and a phase's requirements are returned with the catalog's description. Link rows have no order, so a person's skills and tags and a project's excluded tags are returned sorted by id. People and projects list by name, assignments by start date, teams oldest first.

References are checked with readable 400s before writing: unknown role, skills, tags, manager or affinity people on a person; unknown person, project or phase on an assignment; unknown project or members on a team. A skill a project phase requires that is not in the catalog yet is added to it, as phase requirements were never limited to the catalog.

Deletes follow the foreign keys:

| Deleted | Effect |
|---|---|
| Person | Their assignments, skills, tags and affinities (both directions) are deleted. People they managed get `manager_id = NULL`. Saved teams that include them are deleted. |
| Project | Its phases, assignments and teams are deleted. |
| Skill or role in use | Refused with 409, naming the people (and, for a skill, the project phases) that use it. |
| Tag | Removed from people and project exclusions. |
| Organization | All of its business data, in one transaction. |

---

## Database

Postgres holds the **auth data** (`users`, `roles`, `permissions`, `role_permissions`, `user_roles`, `refresh_tokens`) and the business-data tables (`api.db.business`) via SQLAlchemy 2.0 + Alembic. All business data is served from Postgres, see [Data layer](#data-layer).

Start local Postgres first:

```bash
# Full dev stack (from repo root)
mise run dev

# Or just the database, if running the API locally
docker compose -f infra/docker-compose.dev.yml up -d postgres
```

`DATABASE_URL` (see [Environment variables](#environment-variables)) already points at this service by default. All commands below run from `backend/`, with `DEBUG=true` exported (or in `backend/.env`) or a real `JWT_SECRET`, since the settings refuse the default secret otherwise:

```bash
# Apply all migrations (creates the schema + seeds manager/employee roles);
# `mise run migrate` from the repo root does the same
uv run alembic upgrade head

# Roll back one migration / everything
uv run alembic downgrade -1
uv run alembic downgrade base

# Generate a new migration from ORM model changes in db/models.py
uv run alembic revision --autogenerate -m "describe the change"

# Inspect current revision / history
uv run alembic current
uv run alembic history
```

Inside the Docker dev stack, run them in the running `backend` container instead:

```bash
docker compose -f infra/docker-compose.dev.yml exec backend uv run alembic upgrade head
```

`alembic/env.py` reads the connection string from `Settings.database_url` (`.env`-driven), not from `alembic.ini`, so no separate DB URL configuration is needed.

`get_db()` (in `src/api/db/session.py`) is a synchronous SQLAlchemy session `Depends()` — the first `Depends()` pattern in this codebase — for any route handler that needs auth-schema access.

### Bootstrapping the first manager

`POST /api/v1/auth/users/{id}/roles` (how a `manager` grants roles to other accounts) requires an existing manager caller. On a fresh database there isn't one yet, so promote the first account directly:

```bash
# Register a normal account first via POST /api/v1/auth/register, then:
cd backend
uv run python scripts/bootstrap_manager.py <email>
```

Every promotion after that can go through the API.

In the production stack, run it inside the backend container:

```bash
docker compose -f infra/docker-compose.yml exec backend python scripts/bootstrap_manager.py <email>
```

### Importing the JSON data into Postgres

Business data used to be stored as JSON files (`<entity>.json`, by default in `backend/data/`). `scripts/import_json_data.py` copies the files of the directory given as `--json-dir` into the Postgres tables, in one transaction. Records in a shape older than phases (a project with top-level `skill_requirements`/`date_ranges`, an assignment without `phase_id`, a team whose members or coverage have no `phase_id`) are converted on the way in; the API models no longer accept them. The script never changes the files. Rows that already exist are skipped, so it is safe to run again.

```bash
cd backend
uv run python scripts/import_json_data.py --json-dir data --dry-run   # validate and print the report only
uv run python scripts/import_json_data.py --json-dir data --entities skills,roles,tags
uv run python scripts/import_json_data.py --json-dir data             # every group, in foreign-key order
```

**Cutover.** The API reads and writes every entity group in Postgres only and never reads the JSON files. On deploying this version, run `alembic upgrade head` (the production entrypoint does it) and then the import (try it with `--dry-run` first). Until then every organization looks empty. Keep the files until the import report has been checked.

Entity groups are `skills`, `roles`, `tags`, `people`, `projects`, `assignments`, `teams`. Import them in that order, across runs too, since references are checked against what is already in the database. The report lists every record it drops (organization gone, invalid record, missing role/skill/person/project/phase), every reference it drops from a kept record (manager, affinity, tag), skills it adds to the catalog because a phase requires them, and assignments imported with `end` before `start`.

The dev stack kept the files in `backend/data/`. The production stack kept them on its `backend_data` volume, which it no longer mounts, and since its compose project was renamed to `squadopt` that volume survives under the old project's name, `infra_backend_data`. Copy the files out of it first:

```bash
docker run --rm -v infra_backend_data:/data -v "$PWD/json-backup":/out alpine sh -c 'cp /data/*.json /out'
```

Then copy them into the production backend container, e.g. `docker compose -f infra/docker-compose.yml cp ./json-backup backend:/tmp/json`, then `docker compose -f infra/docker-compose.yml exec backend python scripts/import_json_data.py --json-dir /tmp/json --dry-run`.

---

## Production database

The production stack (`mise run prod`, see [infra/README.md](../infra/README.md#production-stack)) runs Postgres as the `postgres` service with its data on the `postgres_data` volume. Secrets come from `infra/.env.prod` (copy `infra/.env.prod.example`). The backend image's entrypoint (`scripts/docker-entrypoint.sh`) runs `alembic upgrade head` once before uvicorn starts its workers, so a fresh volume is migrated on first start.

The entrypoint migrates only when `RUN_MIGRATIONS` is `true`, the default. With several backend replicas, set `RUN_MIGRATIONS=false` on them so they don't race on the schema, and run the migration once as its own step by overriding the command: `RUN_MIGRATIONS=false` with `alembic upgrade head` (see [infra/README.md](../infra/README.md#migrations)).

### Backups

Run from the repo root while the production stack is up:

```bash
# Write backups/team_manager-<YYYYmmdd-HHMMSS>.dump (pg_dump custom format)
mise run backup-db

# Replace the database with a dump. Stops the backend during the restore.
mise run restore-db backups/team_manager-20260101-030000.dump
```

`restore-db` drops and recreates every object in the dump, so it works on an empty database as well as on a populated one. On a new machine, start Postgres first (`docker compose -f infra/docker-compose.yml up -d postgres`), restore, then `mise run prod`.

`backups/` is git-ignored and lives on the same machine as the database: copy the dumps elsewhere to survive losing the host. For a daily backup at 03:00, add this line to the crontab (`crontab -e`) of a user that can run `docker`:

```cron
0 3 * * * cd /path/to/squadopt && $HOME/.local/bin/mise run backup-db >> backups/backup.log 2>&1
```

cron runs with a minimal `PATH`, so give the full path to `mise` (`which mise` prints it).
