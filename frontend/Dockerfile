# Myntos static web frontend + Caddy reverse proxy.
# Build context is the repository root (`.`) because Astro reads `docs/agents/`
# at build time for `/llms.txt` and inline help articles.
#
# Defaults to PUBLIC_API_BASE_URL="" (same-origin `/api/v1/*` proxied by Caddy),
# so the same built image works on localhost, LAN IPs, and any HTTPS domain
# without rebuilding the frontend.

FROM node:22-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070 AS builder

# `@astrojs/cloudflare` boots `workerd` during `pnpm build`, and `workerd`
# aborts on startup with "No CA certificates were loaded from the system"
# unless `ca-certificates` is installed in the slim Debian builder image.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && corepack enable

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
    PUBLIC_ANSATT_BASE_URL="${PUBLIC_ANSATT_BASE_URL}" \
    PUBLIC_TRUSTPILOT_URL="" \
    PUBLIC_STATUS_EDGE_URL="" \
    PUBLIC_CHATGPT_APP_URL=""

RUN pnpm build

FROM caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0 AS runtime

COPY --from=builder /app/frontend/dist/client /srv
COPY infra/docker/Caddyfile /etc/caddy/Caddyfile

EXPOSE 80 443

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:2019/config/ || exit 1
