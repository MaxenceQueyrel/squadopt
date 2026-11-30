#!/bin/sh
# Production entrypoint: migrate once here, before uvicorn forks its workers,
# so they never race each other on the schema.
set -e
uv run --no-dev alembic upgrade head
exec "$@"
