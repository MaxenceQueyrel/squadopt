FROM oven/bun:1 AS base
WORKDIR /app

# ── Development ──────────────────────────────────────────────────────────────
FROM base AS dev
COPY package.json bun.lock ./
RUN bun install
COPY . .
EXPOSE 3000
CMD ["bun", "run", "dev", "--host"]

# ── Build ─────────────────────────────────────────────────────────────────────
# The built app is static files, so a multi-arch build runs this stage once, on
# the native platform, rather than again under QEMU emulation for each target.
FROM --platform=$BUILDPLATFORM oven/bun:1 AS builder
WORKDIR /app
COPY package.json bun.lock ./
RUN bun install --frozen-lockfile
COPY . .
RUN bun run build

# ── Production (nginx) ────────────────────────────────────────────────────────
# Runs as the image's non-root nginx user (UID 101), which can't bind below
# 1024, hence port 8080.
FROM nginxinc/nginx-unprivileged:stable-alpine AS production
COPY --from=builder /app/dist /usr/share/nginx/html
# The image's entrypoint renders it to conf.d/default.conf at startup, replacing
# the environment variables it names.
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
# No trailing slash: nginx would then strip /api/ from the proxied paths.
ENV BACKEND_URL=http://backend:8000
EXPOSE 8080
CMD ["nginx", "-g", "daemon off;"]
