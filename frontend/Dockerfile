# Myntos static web frontend + Caddy reverse proxy.
# Build context is the repository root (`.`) because Astro reads `docs/agents/`
# at build time for `/llms.txt` and inline help articles.
#
# Defaults to PUBLIC_API_BASE_URL="" (same-origin `/api/v1/*` proxied by Caddy),
# so the same built image works on localhost, LAN IPs, and any HTTPS domain
# without rebuilding the frontend.

FROM node:26-bookworm-slim@sha256:4a5807762790d6e489c993634938788d597859e636be4c5219f4f3690119ba2f AS builder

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

FROM caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0 AS runtime

COPY --from=builder /app/frontend/dist/client /srv
COPY infra/docker/Caddyfile /etc/caddy/Caddyfile

EXPOSE 80 443
