# Cloudflare

Cloudflare hosts the **frontend and the document bucket**, and sends the
account mail. It does not host the backend.

| Component | Where | Notes |
| --- | --- | --- |
| Frontend (Astro) | **Workers + static assets** | Build/dev config in `frontend/wrangler.jsonc`, production worker deploy via `frontend/wrangler.deploy.jsonc`, custom domain `myntos.no`. Deploy with `pnpm run deploy` from `frontend/`. Pages is maintenance-mode; don't use it. |
| Bilag PDFs | **R2, `jurisdiction=eu`** | `wrangler r2 bucket create <name> --jurisdiction eu`. Jurisdiction is **immutable after creation** and uses the dedicated S3 endpoint `https://<ACCOUNT_ID>.eu.r2.cloudflarestorage.com`. Location *hints* are not a compliance mechanism. |
| Account mail | **Email Sending**, on `myntos.no` | Address confirmation, password reset and invitations, sent by the backend through `send_raw` with `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_EMAIL_TOKEN` (`core/config.py`, `core/mail.py`). `wrangler email sending enable` wrote and maintains the SPF, DKIM and DMARC records. Unlike R2 it makes **no EEA promise**, which is why no message carries accounting data: [ARCHITECTURE.md § What the mail provider sees](../../docs/ARCHITECTURE.md#what-the-mail-provider-sees). |
| Inbound invoice mail | **Email Routing + Email Worker** (`email-worker/`) | Catch-all Worker `myntos-inbound-email` on `myntos.no` (specific rules like `kontakt@myntos.no` keep priority). Signs each incoming message with HMAC-SHA256 (`INBOUND_EMAIL_WEBHOOK_SECRET`) and forwards to `POST /api/v1/webhooks/inbound-email` for per-company email bilagsmottak ([docs/integrations/mottak.md](../../docs/integrations/mottak.md)). |
| Edge status monitor (optional) | **Workers + Cron + KV** (`status-worker/`) | Independent 30-minute external prober (`myntos-status-monitor`, aligned with Neon scale-to-zero) that records 90-day uptime rollups in Workers KV and serves `/status.json` so `myntos.no/status/` stays accurate even during full origin downtime. |

## The backend used to live here

It was a Cloudflare Container behind a Worker, with configuration injected as
secret bindings through a `FORWARDED_ENV` allow-list in `backend/worker.js`.
That is gone: the backend now runs on a machine the team operates, under
systemd with Caddy terminating TLS for `api.myntos.no`. `backend/worker.js`
and `backend/wrangler.jsonc` were deleted with it (`backend/Dockerfile` was
later re-introduced strictly for standalone self-hosting via Docker Compose).

This section exists because the removed setup had a failure mode worth
remembering. Configuration reached the container only if its name appeared in
`FORWARDED_ENV`, and a name missing from that list produced no error anywhere:
the API simply behaved as though the setting had never been set. It cost a
silent regression in bilag extraction (`LOYND_KEY`) and, later, an ID-porten
integration that reported itself as "not set up" while every local check
passed. If the backend is ever containerised again, an allow-list that fails
open like that should not come back with it.

The backend keeps no state, so moving it is still cheap: everything durable is
in Postgres and R2.

## Cost expectations

Only Workers, R2 and Email Sending now. Egress NA/EU $0.025/GB with 1 TB
included. The container line item (roughly $7-27/month depending on instance
type) is gone.
