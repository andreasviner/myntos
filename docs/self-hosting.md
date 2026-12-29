# Self-hosting Myntos

You can run the complete Norwegian accounting core of Myntos on your own Linux
server, NAS, or workstation under the [Elastic License 2.0](../LICENSE): free
of charge for your own books or your company's books (offering Myntos to others
as a hosted or managed service is not permitted by the license).

> **Norwegian tutorial on the web:** [myntos.no/selvhosting](https://myntos.no/selvhosting/)

---

## What is included (and what is not)

When you self-host the public repository without the private `myntos-ki` plugin:

- **Included in full:** double-entry bookkeeping, immutable bilag archive,
  invoicing and Peppol EHF XML generation, supplier invoices and approvals,
  commerce & POS connectors (Shopify, WooCommerce, Stripe, Vipps MobilePay,
  Klarna, Zettle, SumUp, signed webhooks), bank statement import (`camt.053` /
  `camt.054`) and `pain.001` batches, payroll and A-melding, MVA-melding, AS
  and ENK skattemelding, RF-1086, årsregnskap (RR-0002), SAF-T Financial
  export/import, budgets, liquidity forecasts, reconciliation, `/drift/` error
  & feedback console, and the full **REST API + Remote MCP server
  (`/api/v1/mcp`)**.
- **Not included:** the hosted service's private `myntos-ki` plugin (built-in
  KI chat, receipt/invoice OCR and classification, Analyse / KI-revisor, and
  KI billing plans). The web UI automatically detects `GET /api/v1/health`
  (`features.ki`) and hides built-in KI controls cleanly with zero 404s.
- **Want AI with your self-hosted Myntos?** Connect Claude, ChatGPT, or any
  local MCP-compatible agent straight to your instance using the built-in
  Remote MCP endpoint (`/api/v1/mcp`) and `/utvikler/` + `/godkjenning/`
  approvals. See [docs/agents-and-api.md](agents-and-api.md).

---

## Quick start with Docker Compose (3 minutes)

Prerequisites: **Docker** and **Docker Compose v2**, plus `openssl` or `python3`
to generate encryption keys.

```bash
# 1. Clone the repository
git clone https://github.com/andreasviner/myntos.git
cd myntos

# 2. Generate a minimal .env with a random DB password and 6 Fernet encryption keys
./scripts/init-selfhost.sh
# Or for a LAN address/port:
# ./scripts/init-selfhost.sh http://192.168.1.50:9090
# Or for direct HTTPS with automatic Let's Encrypt:
# ./scripts/init-selfhost.sh https://regnskap.example.no
# Or behind an existing host reverse proxy (Nginx / Traefik / Caddy):
# ./scripts/init-selfhost.sh --behind-proxy https://regnskap.example.no

# 3. Build and start PostgreSQL, FastAPI backend, and Caddy web frontend
docker compose up -d --build
```

The backend container validates settings and storage permissions and runs
`alembic upgrade head` automatically on startup. Once healthy, open
`http://localhost:8080` (or your domain) and create your first account.
Outgoing email is optional: you can sign up, create companies, and invite
colleagues via copyable links without an SMTP server.

> **Port 5432 already in use?** Set `POSTGRES_PORT=5433` in `.env` before
> starting (`docker-compose.yml` only binds PostgreSQL to `127.0.0.1`).

### How the single-origin proxy works

`docker-compose.yml` builds the static Astro frontend with
`PUBLIC_API_BASE_URL=""` and puts Caddy in front of both:

- `/api/v1/*`, OAuth 2.1 / Remote MCP discovery routes
  (`/.well-known/oauth-protected-resource*`,
  `/.well-known/oauth-authorization-server*`,
  `/.well-known/openid-configuration`, `/.well-known/openai-apps-challenge`),
  and `/authorize` → proxied to `backend:8000`
- Everything else (including the static `/api/` developer docs page) → served
  from `/srv` (`frontend/dist/client`)

Because the web app and API share one origin, session cookies (`HttpOnly`,
`SameSite=Lax`) work out of the box on `localhost:8080`, LAN IPs, or any HTTPS
domain without configuring `SESSION_COOKIE_DOMAIN`. When moving to a new domain,
rebuild the `web` image (`docker compose up -d --build web`) so build-time
canonical tags, `sitemap-index.xml`, and `/llms.txt` match the new `FRONTEND_BASE_URL`.

---

## Going live on your own domain with HTTPS

### Option A: Direct HTTPS with bundled Caddy (automatic Let's Encrypt)

1. Point an `A` / `AAAA` DNS record for your domain (for example
   `regnskap.example.no`) at your server (preferably in Norway or the EU/EEA
   per *bokføringsloven* § 13 / *bokføringsforskriften* § 7-5) and open ports
   `80` and `443`.
2. Run:
   ```bash
   ./scripts/init-selfhost.sh https://regnskap.example.no
   docker compose up -d --build
   ```
   The script automatically sets `ENVIRONMENT=production`, `FRONTEND_BASE_URL`,
   `CORS_ORIGINS`, `MYNTOS_SITE_ADDRESS=regnskap.example.no`, `MYNTOS_HTTP_PORT=80`,
   and `COMPOSE_FILE=docker-compose.yml:docker-compose.https.yml` (so tracked
   `docker-compose.yml` stays unmodified and future `git pull` upgrades never conflict).

### Option B: Behind an existing host reverse proxy (Nginx, Traefik, or Caddy)

1. Run:
   ```bash
   ./scripts/init-selfhost.sh --behind-proxy https://regnskap.example.no
   docker compose up -d --build
   ```
   This keeps `ENVIRONMENT=production`, binds the bundled Caddy to
   `127.0.0.1:8080` (`MYNTOS_SITE_ADDRESS=:80`, `MYNTOS_BIND_IP=127.0.0.1`,
   `MYNTOS_HTTP_PORT=8080`), and trusts private-range proxy headers so real
   client IPs and `X-Forwarded-Proto: https` are preserved end-to-end.
2. Proxy `https://regnskap.example.no` from your host proxy to
   `http://127.0.0.1:8080`, forwarding `Host`, `X-Forwarded-For`, and
   `X-Forwarded-Proto: https` (Caddy does this automatically with
   `reverse_proxy 127.0.0.1:8080`).

> **Important:** In `ENVIRONMENT=production`, session cookies are automatically
> marked `Secure` (HTTPS only), and startup refuses wildcard CORS (`*`) or the
> default development database password.
>
> **Reloading `.env` changes:** `docker compose restart backend` does **not**
> re-read `env_file: .env`. After editing `.env`, always recreate the service
> with `docker compose up -d backend`.

---

## Connecting your own AI via MCP or REST API

Self-hosted Myntos ships the full public REST API and Streamable HTTP Remote
MCP server:

1. Enable API/agent access for a company under **Innstillinger for selskapet → Tilgang**.
2. Issue an agent connection key (`myntos_ck_…`) or configure an OAuth 2.1 +
   PKCE client under `/utvikler/`.
3. Point your MCP client at `https://<your-domain>/api/v1/mcp` (the ready-to-copy
   JSON snippet is shown live on `/utvikler/`).
4. Review and approve write/post proposals on `/godkjenning/`.

---

## Optional integrations

Everything below is optional and disabled cleanly until configured in `.env`
(see [`.env.example`](../.env.example) for the complete list). After editing
`.env`, apply changes with `docker compose up -d backend`.

| Integration | What it unlocks | Env vars / Guide |
| --- | --- | --- |
| **Operator console (`/drift/`)** | Zero-PII server/browser error triage, anonymous feedback, deployment stats | Run `docker compose exec backend python -m myntos.auth.operator`, paste `OPERATOR_KEY_SHA256` into `.env`, run `docker compose up -d backend` (`docs/operator.md`) |
| **Account email (SMTP / Cloudflare)** | Email address verification, login codes, password resets, emailed invitations | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_TLS_MODE`, `MAIL_FROM` (or `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_EMAIL_TOKEN`, `MAIL_FROM`) |
| **EEA document email** | Emailing invoices, quotes, reminders, payslips, and deadline reminders (strictly separate from account SMTP) | `EEA_DOC_MAIL_SMTP_HOST`, `EEA_DOC_MAIL_SMTP_PORT`, `EEA_DOC_MAIL_SMTP_USERNAME`, `EEA_DOC_MAIL_SMTP_PASSWORD`, `EEA_DOC_MAIL_SMTP_FROM` (or `EEA_DOC_MAIL_HTTP_*`) |
| **Object storage (S3 / R2)** | Off-host bilag archive instead of `./data/bilag` | `STORAGE_BACKEND=r2`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`, `R2_WORKING_BUCKET`, plus `R2_ENDPOINT_URL` (MinIO/S3) or `R2_ACCOUNT_ID` + `R2_JURISDICTION=eu` (Cloudflare R2) |
| **Maskinporten & ID-porten** | Direct MVA-melding, skattemelding, A-melding, RF-1086, RR-0002 filing via Altinn | Register your own client in Digdir Samarbeidsportalen; place keys in `./secrets/` (`docs/integrations/maskinporten.md`) |
| **Ademico Peppol EHF** | Automated EHF sending/receiving over Peppol (EHF XML download always works without it) | `ADEMICO_CLIENT_ID`, `ADEMICO_CLIENT_SECRET`, `ADEMICO_TOKEN`, `ADEMICO_WEBHOOK_SECRET` (`docs/integrations/peppol.md`) |
| **Open Banking / PSD2 (ZTL)** | Live Norwegian bank sync, balances, and BankID payments (manual `camt.053` / OCR / `pain.001` always work without it) | `ZTL_ENVIRONMENT`, `ZTL_PARTNER_ID`, `ZTL_CLIENT_ID`, `ZTL_CLIENT_SECRET`, `ZTL_SECRET_KEY_ID` (`docs/integrations/ztl.md`) |
| **Inbound invoice email (Mottatt)** | Dedicated `<slug>@<domain>` inbox per company (direct file upload into Mottatt works without it) | `INBOUND_EMAIL_DOMAIN`, `INBOUND_EMAIL_WEBHOOK_SECRET` + `infra/cloudflare/email-worker/` (`docs/integrations/mottak.md`) |
| **Federated sign-in** | Google, Microsoft, Apple, or Idura BankID login | See `.env.example` § Federated sign-in |
| **Employee portals (`timelister/`, `ansatt/`)** | Standalone timesheet and employee self-service portals | Keep `portal-shared/` beside `timelister/` and `ansatt/`, build each with `PUBLIC_API_BASE_URL`, `PUBLIC_MYNTOS_BASE_URL`, `PUBLIC_SITE_URL`, and sibling portal URL, then set `SESSION_COOKIE_DOMAIN`, `TIMELISTER_BASE_URL`, `ANSATT_BASE_URL`, `PUBLIC_TIMELISTER_BASE_URL`, and `PUBLIC_ANSATT_BASE_URL` |

---

## Backups & Norwegian legal retention

Under Norwegian *bokføringsloven* § 13, primary accounting documentation (bilag)
and ledger records must be retained safely for **5 years** (10 years for certain
records) and kept inside Norway or the EEA (with written notice to Skatteetaten
under *bokføringsforskriften* § 7-5 if stored outside Norway).

Always back up **all three** together on an automated schedule:

1. **PostgreSQL database** (reads `POSTGRES_USER` and `POSTGRES_DB` inside the container, with `pipefail` so a failed dump never silently writes an empty archive):
   ```bash
   set -o pipefail
   docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' \
     | gzip > "myntos-db-$(date +%F).sql.gz"
   ```
2. **Bilag archive:** `./data/bilag` (every uploaded PDF and receipt photo).
3. **Encryption keys:** your `.env` (containing `TOTP_ENCRYPTION_KEY`,
   `GOVERNMENT_TOKEN_KEY`, `PAYROLL_PII_ENCRYPTION_KEY`,
   `STORAGE_ENCRYPTION_KEY`, `DATA_ENCRYPTION_KEY`, and
   `WEBHOOK_ENCRYPTION_KEY`) and `./secrets/`: losing these keys makes
   encrypted bilag files, TOTP seeds, payroll national IDs, and sensitive
   database fields permanently unreadable.

   ```bash
   (umask 077 && tar -czf "myntos-files-$(date +%F).tar.gz" data/bilag .env $([ -d secrets ] && echo secrets))
   ```

---

## Upgrading

```bash
git pull
docker compose up -d --build
```

Back up PostgreSQL before upgrading. The backend entrypoint runs
`alembic upgrade head` automatically on startup.

---

## Running without Docker (systemd + Caddy)

If you prefer running directly on Ubuntu/Debian without Docker:

1. Install Python 3.12+, `uv`, Node 22.23.5+ (or let `pnpm` manage it), `pnpm`,
   PostgreSQL 16+, and Caddy.
2. Run `./scripts/init-selfhost.sh https://regnskap.example.no` (or copy
   `.env.example` to `.env` and fill in `DATABASE_URL`, `FRONTEND_BASE_URL`,
   `CORS_ORIGINS`, and all 6 Fernet keys).
   - If you host the API on a separate subdomain (`https://api.example.no`),
     also set `PUBLIC_API_BASE_URL=https://api.example.no` and
     `SESSION_COOKIE_DOMAIN=.example.no`.
3. Backend (relative `LOCAL_STORAGE_PATH=./data/bilag` always anchors at the
   repo root, even when launched from `backend/`):
   ```bash
   cd backend
   uv sync --no-dev
   uv run alembic upgrade head
   uv run uvicorn myntos.main:app --host 127.0.0.1 --port 8000 --proxy-headers
   ```
4. Frontend (pass empty portal vars unless you also host `timelister/` and `ansatt/`):
   ```bash
   cd frontend
   pnpm install --frozen-lockfile
   PUBLIC_API_BASE_URL="" \
     PUBLIC_SITE_URL="https://regnskap.example.no" \
     PUBLIC_TIMELISTER_BASE_URL="" \
     PUBLIC_ANSATT_BASE_URL="" \
     PUBLIC_TRUSTPILOT_URL="" \
     pnpm build
   ```
5. Point Caddy at `frontend/dist/client` and reverse-proxy `/api/v1/*`,
   `/.well-known/oauth-*`, `/.well-known/openid-configuration`,
   `/.well-known/openai-apps-challenge`, and `/authorize` to `127.0.0.1:8000`
   (see [`infra/docker/Caddyfile`](../infra/docker/Caddyfile) for the complete
   production template including security headers and `404.html` handling; do
   **not** add `try_files {path} {path}/ =404`, which breaks `GET /` on Caddy
   2.11.9+).
