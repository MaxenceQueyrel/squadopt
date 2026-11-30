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
make install-backend   # runs: uv sync --all-groups
```

This installs both runtime and dev dependencies (pytest, ruff, httpx) for all workspace members.

---

## Run the API server

```bash
# From repo root (recommended)
make run-backend

# Or manually from the backend directory
cd backend
uv run uvicorn api.main:app --reload --port 8000
```

API is available at <http://localhost:8000>.  
Interactive docs: <http://localhost:8000/docs> (Swagger UI) / <http://localhost:8000/redoc>.

---

## Environment variables

Set in the repo-root `.env` (copy from `.env.example`):

| Variable | Default | Description |
|----------|---------|-------------|
| `DATA_DIR` | `./backend/data` | Directory for JSON data files |
| `DEBUG` | `false` | Enable debug mode (`.env.example` sets `true` for local development) |
| `CORS_ORIGINS` | `http://localhost:3000` | Comma-separated allowed origins |
| `DATABASE_URL` | `postgresql+psycopg://team_manager:team_manager@localhost:5432/team_manager` | Postgres connection string — auth data and the skills/roles/tags catalogs, see [Database (auth schema)](#database-auth-schema) |
| `JWT_SECRET` | `change-me` | Signing secret for access/refresh tokens. The backend refuses to start with the default unless `DEBUG=true` |
| `JWT_ACCESS_TTL_MINUTES` | `15` | Access token lifetime |
| `REFRESH_TTL_DAYS` | `30` | Refresh token lifetime |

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
│   │   ├── catalog_repository.py  Skills/roles/tags on Postgres (CatalogRepository)
│   │   └── file_repository.py  Generic JSON file-backed repository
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
├── data/                   JSON flat-file database (people, projects, assignments, teams)
│   ├── people.json
│   ├── projects.json
│   └── teams.json
├── alembic/                Migrations for the auth schema (Postgres)
│   └── versions/
├── scripts/
│   ├── bootstrap_manager.py  One-off CLI to promote the first manager account
│   ├── create_test_db.py     Creates the test database (used by make test-api)
│   └── import_json_data.py   One-off copy of data/*.json into the business tables
└── tests/
```

---

## API endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/health` | Health check |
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
| GET/POST/PUT/DELETE | `/api/v1/skills` | Manage skills |
| GET/POST/PUT/DELETE | `/api/v1/roles` | Manage roles |
| GET/POST/PUT/DELETE | `/api/v1/tags` | Manage person tags (deleting one removes it from every person and project exclusion) |
| GET/POST | `/api/v1/teams` | List / create teams |
| POST | `/api/v1/teams/{id}/apply` | Replace the project's staffing with a team's assignments |
| POST | `/api/v1/optimization/solve` | Run the assignment solver |

Full schema available at <http://localhost:8000/docs> when the server is running.

---

## Tests

```bash
# From repo root (needs Postgres: make infra)
make test-api

# Or manually, once make test-api has created and migrated team_manager_test
cd backend
uv run pytest tests/ -v
```

The tests use their own `team_manager_test` database, never the dev `team_manager` one. `tests/conftest.py` defaults `DATABASE_URL` to it and aborts if `DATABASE_URL` names any other database.

---

## Linting

```bash
# From repo root
make lint-backend

# Or manually
uv run ruff check backend/src
```

---

## Data layer

People/Projects/Teams/Assignments are stored as JSON files in `backend/data/`. The `FileRepository[T]` generic class handles CRUD over these files.

The skills, roles and tags catalogs are in Postgres (`skills`, `job_roles`, `tags`), behind `CatalogRepository` (`src/api/repositories/catalog_repository.py`), which keeps `FileRepository`'s `list/get/create/update/delete` interface. A handler gets one through `Depends(get_skill_repo)`, `Depends(get_role_repo)` or `Depends(get_tag_repo)`. They are built on the request's `Transaction` session (`src/api/db/session.py`), which commits once after the handler returns and before the response is sent, and rolls back if the handler raises. Repository writes flush, so a duplicate id raises `IntegrityError` inside the handler, which returns 409. Deleting an organization deletes its catalogs through the `organization_id` foreign key.

Auth data (users, roles, permissions, refresh tokens) lives in Postgres instead — see below.

---

## Database (auth schema)

Postgres holds the **auth data** (`users`, `roles`, `permissions`, `role_permissions`, `user_roles`, `refresh_tokens`) and the business-data tables (`api.db.business`) via SQLAlchemy 2.0 + Alembic. Of the business data, only the skills, roles and tags catalogs are served from Postgres so far; the rest stays on the JSON data layer described above.

Start local Postgres first:

```bash
# Full dev stack (from repo root)
make dev

# Or just the database, if running the API locally
docker compose -f infra/docker-compose.dev.yml up -d postgres
```

`DATABASE_URL` (see [Environment variables](#environment-variables)) already points at this service by default. All commands below run from `backend/`:

```bash
# Apply all migrations (creates the schema + seeds manager/employee roles)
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
docker compose -f infra/docker-compose.yml exec backend uv run --no-dev python scripts/bootstrap_manager.py <email>
```

### Importing the JSON data into Postgres

`scripts/import_json_data.py` copies the business data in `DATA_DIR/*.json` into the Postgres tables, in one transaction. It reads the files through the API models, so legacy shapes land converted, and it never changes the files. Rows that already exist are skipped, so it is safe to run again.

```bash
cd backend
uv run python scripts/import_json_data.py --dry-run            # validate and print the report only
uv run python scripts/import_json_data.py --entities skills,roles,tags
uv run python scripts/import_json_data.py                      # every group, in foreign-key order
```

**Cutover.** The API reads skills, roles and tags from Postgres only, so on deploying this version run `alembic upgrade head` (the production entrypoint does it) and then `uv run python scripts/import_json_data.py --entities skills,roles,tags`. Until then the catalogs look empty. The JSON files for them are no longer read or written.

Entity groups are `skills`, `roles`, `tags`, `people`, `projects`, `assignments`, `teams`. Import them in that order, across runs too, since references are checked against what is already in the database. The report lists every record it drops (organization gone, invalid record, missing role/skill/person/project/phase), every reference it drops from a kept record (manager, affinity, tag), skills it adds to the catalog because a phase requires them, and assignments imported with `end` before `start`.

In the production stack: `docker compose -f infra/docker-compose.yml exec backend uv run --no-dev python scripts/import_json_data.py --dry-run`.

---

## Production database

The production stack (`make prod`, see [infra/README.md](../infra/README.md#production-stack)) runs Postgres as the `postgres` service with its data on the `postgres_data` volume. Secrets come from `infra/.env.prod` (copy `infra/.env.prod.example`). The backend image's entrypoint (`scripts/docker-entrypoint.sh`) runs `alembic upgrade head` once before uvicorn starts its workers, so a fresh volume is migrated on first start.

### Backups

Run from the repo root while the production stack is up:

```bash
# Write backups/team_manager-<YYYYmmdd-HHMMSS>.dump (pg_dump custom format)
make backup-db

# Replace the database with a dump. Stops the backend during the restore.
make restore-db FILE=backups/team_manager-20260101-030000.dump
```

`restore-db` drops and recreates every object in the dump, so it works on an empty database as well as on a populated one. On a new machine, start Postgres first (`docker compose -f infra/docker-compose.yml up -d postgres`), restore, then `make prod`.

`backups/` is git-ignored and lives on the same machine as the database: copy the dumps elsewhere to survive losing the host. For a daily backup at 03:00, add this line to the crontab (`crontab -e`) of a user that can run `docker`:

```cron
0 3 * * * cd /path/to/squadopt && make backup-db >> backups/backup.log 2>&1
```
