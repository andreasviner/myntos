# Myntos static web frontend + Caddy reverse proxy.
# Build context is the repository root (`.`) because Astro reads `docs/agents/`
# at build time for `/llms.txt` and inline help articles.
#
# Defaults to PUBLIC_API_BASE_URL="" (same-origin `/api/v1/*` proxied by Caddy),
# so the same built image works on localhost, LAN IPs, and any HTTPS domain
# without rebuilding the frontend.

FROM node:22-bookworm-slim AS builder

RUN corepack enable

WORKDIR /app/frontend

COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

COPY frontend ./
COPY docs/agents /app/docs/agents

ARG PUBLIC_API_BASE_URL=""
ARG PUBLIC_SITE_URL="https://myntos.no"
ARG PUBLIC_TIMELISTER_BASE_URL=""
ARG PUBLIC_ANSATT_BASE_URL=""

ENV PUBLIC_API_BASE_URL="${PUBLIC_API_BASE_URL}" \
    PUBLIC_SITE_URL="${PUBLIC_SITE_URL}" \
    PUBLIC_TIMELISTER_BASE_URL="${PUBLIC_TIMELISTER_BASE_URL}" \
    PUBLIC_ANSATT_BASE_URL="${PUBLIC_ANSATT_BASE_URL}"

RUN pnpm build

FROM caddy:2-alpine AS runtime

COPY --from=builder /app/frontend/dist/client /srv
COPY infra/docker/Caddyfile /etc/caddy/Caddyfile

EXPOSE 80 443
