---
title: Self-host Myntos on your own server
description: Overview of the public self-hosting tutorial on /selvhosting/ in Myntos, covering Docker Compose, custom HTTPS domains with Caddy (direct or behind an existing proxy), bare-metal Ubuntu setup, what is included in the Elastic License 2.0 core vs. the private hosted KI add-on, connecting external AI agents via Remote MCP, optional integrations including EEA document email, /drift/ setup, and backups under bokføringsloven § 13. Use when someone asks how to self-host or install Myntos on their own server.
pages: /selvhosting/
---

# Self-host Myntos on your own server

The public guide «Selvhosting av Myntos» (`https://myntos.no/selvhosting/`)
walks through installing and running the entire Norwegian accounting core of
Myntos on your own machine or Linux server under the source-available
Elastic License 2.0 (free for your own or your company's books, not for
offering Myntos to others as a hosted service).

## They might ask

- «Hvordan selvhoster jeg Myntos på egen server?»
- «Kan jeg kjøre Myntos med Docker Compose?»
- «Følger KI-funksjonene med når jeg selvhoster Myntos?»
- «Hvordan setter jeg opp /drift/ eller sikkerhetskopi på en selvhostet Myntos?»
- "How do I self-host Myntos without the AI backend?"

## What is included vs. hosted only

- **Included in the public self-hosted core:** Full Norwegian double-entry
  bookkeeping (NS 4102), immutable voucher archive, period locks, accruals,
  fixed assets, year-end closing, sales invoices (§ 5-1, KID, EHF XML),
  supplier invoices, approval flows, commerce, POS & bank connectors (Shopify,
  WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, Folio API v2,
  signed webhooks), bank reconciliation (`camt.053`, `camt.054`, `pain.001`), payroll,
  A-melding, MVA-melding, AS and ENK tax returns, RF-1086, annual accounts
  (RR-0002), SAF-T Financial, the complete REST API (`/api/v1`), OAuth 2.1 +
  Remote MCP server (`/api/v1/mcp`), outbound webhooks, and the zero-PII
  `/drift/` operator dashboard.
- **Only on hosted `myntos.no`:** The private built-in KI add-on (built-in
  KI chat, automatic receipt OCR, «Analyse», «KI-revisor», and AI invoice
  drafting). When the core runs standalone, `GET /api/v1/health` returns
  `features: {}` and the web app automatically hides all built-in KI tabs,
  buttons, and chat inputs with zero errors.
- **External AI agents work out of the box:** Self-hosters who want AI can
  connect Claude, ChatGPT, Cursor, or a local MCP client straight to their
  own server at `/api/v1/mcp` using keys or OAuth 2.1 under
  «Utviklerinnstillinger» (`/utvikler/`), with human approvals on
  «Godkjenning» (`/godkjenning/`).

## What the guide covers

1. **Tab 1: «Docker Compose (anbefalt)»:** Clone
   `https://github.com/andreasviner/myntos.git`, run
   `./scripts/init-selfhost.sh` (generates `.env` with a random Postgres
   password and 6 dedicated Fernet encryption keys for 2FA, government tokens,
   payroll national IDs, encrypted bilag storage, database fields, and webhooks
   without overwriting an existing `.env`), run `docker compose up -d --build`
   (auto-runs `alembic upgrade head`), verify `http://localhost:8080/api/v1/health`,
   and create the first account. No mail server is required to get started.
2. **Tab 2: «Eget domene med HTTPS»:** Point DNS (`A`/`AAAA`) to a server in
   Norway or the EEA, then either run
   `./scripts/init-selfhost.sh https://regnskap.dittdomene.no` (sets
   `ENVIRONMENT=production`, exact `CORS_ORIGINS`, and enables
   `docker-compose.https.yml` via `COMPOSE_FILE` for automatic Let's Encrypt on
   ports 80/443 without modifying tracked `docker-compose.yml`), or pass
   `--behind-proxy` (`./scripts/init-selfhost.sh --behind-proxy https://regnskap.dittdomene.no`)
   to bind the bundled Caddy to `127.0.0.1:8080` behind an existing host Caddy,
   Nginx, or Traefik.
3. **Tab 3: «Uten Docker (Ubuntu + Caddy)»:** Run FastAPI with `uv` +
   PostgreSQL 16+, build the frontend into static files with
   `PUBLIC_API_BASE_URL=""` and your `PUBLIC_SITE_URL` (clearing unused portal
   URLs), and configure Caddy to proxy `/api/v1/*`, OAuth/MCP `/.well-known/*`,
   and `/authorize` to uvicorn while serving static files with `file_server`
   (keeping the static `/api/` docs page intact).
4. **Remote MCP and REST API:** Enabling agent access under
   «Innstillinger for selskapet → Tilgang», creating keys or OAuth 2.1 on
   «Utviklerinnstillinger», and connecting an MCP client to `/api/v1/mcp`.
5. **Optional `.env` integrations and `/drift/`:** Turning on `/drift/` with
   `docker compose exec backend python -m myntos.auth.operator`, setting
   `OPERATOR_KEY_SHA256`, and recreating the container with
   `docker compose up -d backend`, plus optional account SMTP, separate EEA
   document email (`EEA_DOC_MAIL_*`), S3/R2 object storage, Altinn /
   Skatteetaten credentials, Ademico Peppol EHF, ZTL Payment PSD2, inbound
   invoice email (`INBOUND_EMAIL_*`), standalone employee portals, and external
   OIDC sign-in.
6. **Backups, upgrades, and bokføringsloven § 13:** Reminds operators to back
   up PostgreSQL, `data/bilag`, and `.env` (containing the encryption keys for
   stored bilag files, 2FA, payroll national IDs, and sensitive DB columns)
   together, and to retain accounting records for at least 5 years (10 years
   for certain vouchers) inside Norway or the EEA.

## Related

- [Self-host an AI model for Myntos](https://myntos.no/llms/help/ai/self-host-an-ai-model.md)
  (for keeping books on `myntos.no` while hosting only the AI model yourself)
- [Connect OAuth and MCP clients](https://myntos.no/llms/help/ai/connect-oauth-and-mcp-clients.md)
- [Use the API and developer docs](https://myntos.no/llms/help/ai/use-the-api-and-developer-docs.md)
- [Create a Myntos account](https://myntos.no/llms/help/getting-started/create-an-account.md)
