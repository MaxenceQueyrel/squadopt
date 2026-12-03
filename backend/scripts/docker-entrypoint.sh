#!/bin/sh
# Production entrypoint: migrate once here, before uvicorn forks its workers,
# so they never race each other on the schema. With several replicas, set
# RUN_MIGRATIONS=false on them and run the migration once as its own step.
set -e
if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
    uv run --no-dev alembic upgrade head
fi
exec "$@"
