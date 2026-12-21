# Myntos Independent Edge Status Monitor (`myntos-status-monitor`)

Cloudflare Worker running independently of the origin API server. On its Cron
trigger (default every 30 minutes, matching the backend's aligned sweep window
so serverless PostgreSQL can scale to zero between checks) it probes
`https://api.myntos.no/api/v1/status` and `https://myntos.no/` from Cloudflare's
edge and persists 90-day daily uptime rollups in Workers KV.

> **Serverless PostgreSQL note:** `GET /api/v1/status` runs a live `SELECT 1`
> and reads 90-day uptime history from PostgreSQL. Avoid setting the Cron
> faster than your database's scale-to-zero idle timeout (e.g. `*/5 * * * *`
> against Neon's 5-minute auto-suspend keeps compute billed 24/7); if you need
> 5-minute edge liveness without waking the database, probe DB-free
> `GET /api/v1/health` instead.

When configured on the frontend (`PUBLIC_STATUS_EDGE_URL`), `/status/` stays
accurate with full 90-day external uptime history even if the origin API server
is completely unreachable.

## First-time deploy

1. Create the KV namespace:

   ```bash
   cd infra/cloudflare/status-worker
   npx wrangler kv namespace create STATUS_KV
   ```

2. Uncomment and populate `kv_namespaces` and `routes` (for example
   `status-api.myntos.no`) in `wrangler.jsonc`.

3. Deploy the worker:

   ```bash
   npx wrangler deploy
   ```

4. Point the frontend build at the edge JSON feed by setting
   `PUBLIC_STATUS_EDGE_URL=https://status-api.myntos.no/status.json` in
   `frontend/.env.production` and redeploying the frontend.

## Privacy

This worker stores only aggregate check counts, status codes, millisecond
latencies, and public service notices. Zero user data, cookies, IP addresses, or
accounting records are collected or stored.
