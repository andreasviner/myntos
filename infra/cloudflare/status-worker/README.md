# Myntos Independent Edge Status Monitor (`myntos-status-monitor`)

Cloudflare Worker running independently of the origin API server. Every five
minutes it probes `https://api.myntos.no/api/v1/status` and `https://myntos.no/`
from Cloudflare's edge and persists 90-day daily uptime rollups in Workers KV.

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
