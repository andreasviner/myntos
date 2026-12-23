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
  bank statement import (`camt.053` / `camt.054`) and `pain.001` batches,
  payroll and A-melding, MVA-melding, AS and ENK skattemelding, RF-1086,
  årsregnskap (RR-0002), SAF-T Financial export/import, budgets, liquidity
  forecasts, reconciliation, `/drift/` error & feedback console, and the full
  **REST API + Remote MCP server (`/api/v1/mcp`)**.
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

# 2. Generate a minimal .env with random database password and Fernet encryption keys
./scripts/init-selfhost.sh
# Or pass your production HTTPS domain right away:
# ./scripts/init-selfhost.sh https://regnskap.example.no

# 3. Build and start PostgreSQL, FastAPI backend, and Caddy web frontend
docker compose up -d --build
```

The backend container runs `alembic upgrade head` automatically on startup.
Once healthy, open `http://localhost:8080` (or your domain) and create your
first account. Outgoing email is optional: you can sign up, create companies,
and invite colleagues via copyable links without an SMTP server.

### How the single-origin proxy works

`docker-compose.yml` builds the static Astro frontend with
`PUBLIC_API_BASE_URL=""` and puts Caddy in front of both:

- `/api/v1/*` → proxied to `backend:8000`
- Everything else (including the static `/api/` developer docs page) → served
  from `/srv` (`frontend/dist/client`)

Because the web app and API share one origin, session cookies (`HttpOnly`,
`SameSite=Lax`) work out of the box on `localhost:8080` or any HTTPS domain
without configuring `SESSION_COOKIE_DOMAIN` or rebuilding the frontend when
changing domains.

---

## Going live on your own domain with HTTPS

1. Point an `A` / `AAAA` DNS record for your domain (for example
   `regnskap.example.no`) at your server (preferably in Norway or the EU/EEA
   per *bokføringsloven* § 13 / *bokføringsforskriften* § 7-5).
2. Run `./scripts/init-selfhost.sh https://regnskap.example.no` (or update
   `ENVIRONMENT=production`, `FRONTEND_BASE_URL`, `CORS_ORIGINS`,
   `MYNTOS_SITE_ADDRESS=regnskap.example.no`, and `MYNTOS_HTTP_PORT=80` in
   `.env`).
3. Uncomment `- "443:443"` in [`docker-compose.yml`](../docker-compose.yml) so
   Caddy can provision and renew Let's Encrypt TLS certificates automatically.
4. Start or reload: `docker compose up -d --build`.

If you already run Nginx, Traefik, or another Caddy reverse proxy on the host,
leave `MYNTOS_SITE_ADDRESS=:80` and `MYNTOS_HTTP_PORT=8080`, set
`ENVIRONMENT=production`, `FRONTEND_BASE_URL=https://regnskap.example.no`, and
`CORS_ORIGINS=["https://regnskap.example.no"]`, and proxy `https://regnskap.example.no`
to `127.0.0.1:8080`.

> **Important:** In `ENVIRONMENT=production`, session cookies are automatically
> marked `Secure` (HTTPS only), and startup refuses wildcard CORS (`*`) or the
> default development database password.

---

## Connecting your own AI via MCP or REST API

Self-hosted Myntos ships the full public REST API and Streamable HTTP Remote
MCP server:

1. Enable API/agent access for a company under **Innstillinger for selskapet → Tilgang**.
2. Issue an agent connection key (`myntos_ck_…`) or configure an OAuth 2.1 +
   PKCE client under `/utvikler/`.
3. Point your MCP client at `https://<your-domain>/api/v1/mcp` (the ready-to-copy
   JSON snippet is shown on `/utvikler/`).
4. Review and approve write/post proposals on `/godkjenning/`.

---

## Optional integrations

Everything below is optional and disabled cleanly until configured in `.env`
(see [`.env.example`](../.env.example) for the complete list):

| Integration | What it unlocks | Env vars / Guide |
| --- | --- | --- |
| **Operator console (`/drift/`)** | Zero-PII server/browser error triage, anonymous feedback, deployment stats | Run `docker compose exec backend python -m myntos.auth.operator`, paste `OPERATOR_KEY_SHA256` into `.env`, restart (`docs/operator.md`) |
| **Outgoing email (SMTP)** | Email address verification, password reset links, emailed colleague invitations | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `MAIL_FROM` |
| **Object storage (S3 / R2)** | Off-host bilag archive instead of `./data/bilag` | `STORAGE_BACKEND=r2`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`, `R2_WORKING_BUCKET`, `R2_ENDPOINT_URL` (or `R2_ACCOUNT_ID` + `R2_JURISDICTION=eu`) |
| **Maskinporten & ID-porten** | Direct MVA-melding, skattemelding, A-melding, RF-1086, RR-0002 filing via Altinn | Register your own client in Digdir Samarbeidsportalen; place keys in `./secrets/` (`docs/integrations/maskinporten.md`) |
| **Ademico Peppol EHF** | Automated EHF sending/receiving over Peppol (XML download works without it) | `ADEMICO_CLIENT_ID`, `ADEMICO_CLIENT_SECRET`, `ADEMICO_TOKEN` (`docs/integrations/peppol.md`) |
| **Federated sign-in** | Google, Microsoft, Apple, or Idura BankID login | See `.env.example` § Federated sign-in |
| **Employee portals** | Standalone `timelister/` and `ansatt/` frontends | Build and serve `timelister/dist/client` and `ansatt/dist/client` on separate subdomains with `SESSION_COOKIE_DOMAIN`, `TIMELISTER_BASE_URL`, `ANSATT_BASE_URL` |

---

## Backups & Norwegian legal retention

Under Norwegian *bokføringsloven* § 13, primary accounting documentation (bilag)
and ledger records must be retained safely for **5 years** (10 years for certain
records) and kept inside Norway or the EEA (with written notice to Skatteetaten
under *bokføringsforskriften* § 7-5 if stored outside Norway).

Always back up **all three** together on an automated schedule:

1. **PostgreSQL database:**
   ```bash
   docker compose exec -T db pg_dump -U "${POSTGRES_USER:-myntos}" "${POSTGRES_DB:-myntos}" \
     | gzip > "myntos-db-$(date +%F).sql.gz"
   ```
2. **Bilag archive:** `./data/bilag` (every uploaded PDF and receipt photo).
3. **Encryption keys:** your `.env` (especially `TOTP_ENCRYPTION_KEY`,
   `GOVERNMENT_TOKEN_KEY`, `PAYROLL_PII_ENCRYPTION_KEY`,
   `STORAGE_ENCRYPTION_KEY`, and `DATA_ENCRYPTION_KEY`) and `./secrets/`:
   losing these keys makes encrypted bilag files, TOTP seeds, and sensitive
   database fields unreadable.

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

1. Install Python 3.12+, `uv`, Node 22.23.4+, `pnpm`, PostgreSQL 16+, and Caddy.
2. Copy `.env.example` to `.env`, set `DATABASE_URL` and Fernet keys
   (`TOTP_ENCRYPTION_KEY`, `GOVERNMENT_TOKEN_KEY`, `PAYROLL_PII_ENCRYPTION_KEY`,
   `STORAGE_ENCRYPTION_KEY`, `DATA_ENCRYPTION_KEY`).
3. Backend:
   ```bash
   cd backend
   uv sync --no-dev
   uv run alembic upgrade head
   uv run uvicorn myntos.main:app --host 127.0.0.1 --port 8000 --proxy-headers
   ```
4. Frontend:
   ```bash
   cd frontend
   PUBLIC_API_BASE_URL="" pnpm install --frozen-lockfile && PUBLIC_API_BASE_URL="" pnpm build
   ```
5. Point Caddy at `frontend/dist/client` and reverse-proxy `/api/v1/*` to
   `127.0.0.1:8000` (see [`infra/docker/Caddyfile`](../infra/docker/Caddyfile)).
