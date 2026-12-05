FROM python:3.12-slim AS base
WORKDIR /app
RUN pip install uv

# ── Development ───────────────────────────────────────────────────────────────
FROM base AS dev
COPY pyproject.toml ./
COPY optimizer/ ./optimizer/
COPY backend/ ./backend/
WORKDIR /app/backend
RUN uv sync --group dev
EXPOSE 8000
CMD ["uv", "run", "uvicorn", "api.main:app", "--reload", "--host", "0.0.0.0", "--port", "8000"]

# ── Production ────────────────────────────────────────────────────────────────
FROM base AS production
COPY pyproject.toml uv.lock ./
COPY optimizer/ ./optimizer/
COPY backend/ ./backend/
WORKDIR /app/backend
RUN uv sync --frozen --no-dev --no-cache
# A numeric UID lets Kubernetes' runAsNonRoot check it without a runAsUser.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home app
USER 10001:10001
# The venv's binaries run directly: `uv run` would check the sync and touch its
# cache at startup, which the non-root user can't write.
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
ENTRYPOINT ["scripts/docker-entrypoint.sh"]
# uvicorn reads its worker count from WEB_CONCURRENCY (default 1).
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
