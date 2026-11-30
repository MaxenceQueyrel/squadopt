.PHONY: dev prod down down-prod logs build infra down-infra backup-db restore-db \
        sync install-backend install-frontend hooks-install \
        run-backend run-frontend \
        test test-optimizer test-api test-e2e test-e2e-headed test-e2e-ui \
        lint-backend typecheck-optimizer typecheck-backend lint-frontend format-frontend \
        clean

COMPOSE     = docker compose
DEV_FILE    = -f infra/docker-compose.dev.yml
PROD_FILE   = -f infra/docker-compose.yml

# Backend tests wipe users and organizations, so they get their own database
# on the dev Postgres server (make infra) instead of the dev `team_manager` one.
TEST_DATABASE_URL ?= postgresql+psycopg://team_manager:team_manager@localhost:5432/team_manager_test

# ── Docker ────────────────────────────────────────────────────────────────────

dev:              ## Start the full stack in development mode (hot-reload)
	$(COMPOSE) $(DEV_FILE) up

build:            ## Build production images without starting
	$(COMPOSE) $(PROD_FILE) build

prod:             ## Build and start the full stack in production mode
	$(COMPOSE) $(PROD_FILE) up --build

down:             ## Stop and remove dev containers
	$(COMPOSE) $(DEV_FILE) down

down-prod:        ## Stop and remove production containers
	$(COMPOSE) $(PROD_FILE) down

logs:             ## Tail logs from all dev containers
	$(COMPOSE) $(DEV_FILE) logs -f

infra:            ## Start only infrastructure (postgres) for local backend/frontend dev
	$(COMPOSE) $(DEV_FILE) up postgres

down-infra:       ## Stop and remove infrastructure containers
	$(COMPOSE) $(DEV_FILE) down postgres

# ── Production database backups ──────────────────────────────────────────────

# Dumps to a .part file first, so a failed pg_dump never leaves a truncated
# file that looks like a valid backup.
backup-db:        ## Dump the production database to backups/<timestamp>.dump
	@mkdir -p backups
	@f=backups/team_manager-$$(date +%Y%m%d-%H%M%S).dump; \
	  $(COMPOSE) $(PROD_FILE) exec -T postgres pg_dump -U team_manager -Fc team_manager > $$f.part && \
	  mv $$f.part $$f && echo "Wrote $$f"

restore-db:       ## Replace the production database with a dump: make restore-db FILE=backups/<file>.dump
	@test -f "$(FILE)" || { echo "Usage: make restore-db FILE=backups/<file>.dump"; exit 1; }
	$(COMPOSE) $(PROD_FILE) stop backend
	$(COMPOSE) $(PROD_FILE) exec -T postgres pg_restore -U team_manager -d team_manager \
	  --clean --if-exists --no-owner --single-transaction < $(FILE)
	$(COMPOSE) $(PROD_FILE) start backend

# ── Local development (without Docker) ───────────────────────────────────────

sync:             ## Sync Python workspace dependencies from lockfile (incl. dev)
	uv sync --all-groups

install-backend: ## Install backend dependencies
	cd backend && uv sync --active

install-frontend: ## Install frontend dependencies
	cd frontend && bun install

hooks-install:   ## Install git pre-commit hooks (lefthook)
	lefthook install

# DEBUG=true lets the backend start with the default JWT_SECRET.
run-backend:      ## Run the API server locally with hot-reload
	cd backend && DEBUG=true uv run uvicorn api.main:app --reload --port 8000

run-frontend:     ## Run the frontend dev server locally
	cd frontend && bun run dev

# ── Tests ─────────────────────────────────────────────────────────────────────

test:             ## Run all tests
	$(MAKE) test-optimizer test-api

test-optimizer:   ## Run optimizer unit tests
	cd optimizer && uv run pytest tests/ -v

test-api:         ## Run backend API tests on an isolated team_manager_test DB (created and migrated first)
	cd backend && export DATABASE_URL=$(TEST_DATABASE_URL) JWT_SECRET=test-secret && \
	  uv run python scripts/create_test_db.py && \
	  uv run alembic upgrade head && \
	  uv run pytest tests/ -v

test-e2e:         ## Run Playwright e2e tests on an isolated stack (:3001/:8001, tmpfs Postgres :5433)
	./scripts/test-e2e.sh

test-e2e-headed:  ## Run e2e tests with the browser window visible
	./scripts/test-e2e.sh headed

test-e2e-ui:      ## Run e2e tests in Playwright's interactive UI mode
	./scripts/test-e2e.sh ui

# ── Linting ───────────────────────────────────────────────────────────────────

lint-backend:     ## Lint optimizer + backend with ruff
	uv run ruff check optimizer/src backend/src

format-backend:  ## Format optimizer + backend with ruff
	uv run ruff format optimizer/src backend/src

typecheck-optimizer: ## Type-check the optimizer with ty
	cd optimizer && uv run ty check

typecheck-backend: ## Type-check the backend with ty
	cd backend && uv run ty check

lint-frontend:    ## Lint frontend with biome
	cd frontend && bun run lint

format-frontend:  ## Format frontend with biome
	cd frontend && bun run format

# ── Help ──────────────────────────────────────────────────────────────────────

help:             ## Show this help message
	@grep -E '^[a-zA-Z_-]+:.*##' $(MAKEFILE_LIST) | \
	  awk 'BEGIN {FS = ":.*##"}; {printf "  \033[36m%-22s\033[0m %s\n", $$1, $$2}'

clean:            ## Remove cache, build artifacts, and venv
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name ".pytest_cache" -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name ".ruff_cache" -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name "*.egg-info" -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete 2>/dev/null || true
