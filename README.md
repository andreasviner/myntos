# Myntos

**Norwegian accounting with direct submission to Skatteetaten, developed in
the open.**

Myntos is a regnskapsprogram (accounting program) built to file the
skattemelding, næringsspesifikasjon, MVA-melding, A-melding,
Aksjonærregisteroppgaven (RF-1086) and årsregnskap (RR-0002) directly through
Altinn and Skatteetaten's APIs, with the legally required SAF-T Financial
export and an append-only bilag (voucher) archive. The accounting engine,
government integrations and web apps are developed in the open: accounting
software handles your books and your identity, and you should be able to read
and audit exactly what it does. Optional deployment-specific capabilities (such
as the hosted service's built-in KI features) attach through Python entry points
in [`myntos.ext`](backend/src/myntos/ext.py).

> **⚠️ Use at your own risk (på eget ansvar).** Myntos comes with **no
> warranty and no liability whatsoever**. It is not accounting, tax or legal
> advice; you are solely responsible for everything you record and everything
> you submit to Skatteetaten or any other authority. Read
> [DISCLAIMER.md](DISCLAIMER.md) before using the software.

> **Production status.** Myntos is live at [myntos.no](https://myntos.no) and
> covers daily bookkeeping, invoicing and Peppol EHF, payroll and A-melding,
> MVA-melding, AS and ENK skattemelding, RF-1086, årsregnskap (RR-0002),
> SAF-T Financial, third-party commerce connectors, and the public REST API /
> MCP server.
>
> **Bank connectivity:** `camt.053` / OCR `camt.054` statement imports and ISO
> 20022 `pain.001` payment batches work on every plan; direct PSD2 Open Banking
> bank feeds and payment initiation (via ZTL Payment V2, 90 Norwegian banks) are
> built and optional when `ZTL_*` credentials are configured. See
> [docs/ROADMAP.md](docs/ROADMAP.md).
>
> **CI-verified LLM documentation & MCP:** Every page and API endpoint ships
> with machine-readable documentation at [myntos.no/llms/](https://myntos.no/llms/)
> ([`llms.txt`](https://myntos.no/llms.txt), [`llms-full.txt`](https://myntos.no/llms-full.txt),
> 370+ task help articles with exact Norwegian UI labels, 69 Agent Skills,
> OpenAPI 3.1, and Streamable HTTP Remote MCP at `/api/v1/mcp`), enforced on
> every commit by [`test_agent_surface.py`](backend/tests/test_agent_surface.py)
> so ChatGPT, Claude, Gemini, Perplexity, and local models never work from stale
> docs.
>
> **Spot a bug, something strange, or a security issue?** Email
> [kontakt@myntos.no](mailto:kontakt@myntos.no) (for non-security bugs you can
> also open a GitHub issue; for security issues please report privately via
> email or [SECURITY.md](SECURITY.md)).

## Features

| Area | Capabilities |
| --- | --- |
| Accounts, access & portals | Email and password with optional TOTP two-factor authentication and recovery codes, WebAuthn passkeys, mandatory per-company 2FA policies, and federated OIDC sign-in (**Google**, **Microsoft**, **Apple**, and **BankID** through an OIDC broker, with exclusive sign-in per BankID's terms; see [docs/ARCHITECTURE.md § Federated providers](docs/ARCHITECTURE.md#federated-providers)). Session management and GDPR account erasure at `/konto/` ([docs/gdpr.md](docs/gdpr.md)). Norwegian Bokmål default with full English opt-in across UI and API (`Accept-Language: en`). One account holds as many companies as needed, with **per-company access** (`owner`, `admin`, `regnskapsforer`, `member`, `viewer`, read-only `revisor`, sales-only `faktura` and `tilbud`, and zero-books `ansatt`), multi-client `/klienter/` overview with Altinn client delegations, accounting bureau workspace (`/byraa/`: AML/KYC/PEP, GRFS `oppdragsavtale` PDFs, checklists, voucher comments), and standalone employee portals ([`timelister/`](timelister/) and [`ansatt/`](ansatt/)) |
| Double-entry ledger & bilag archive | SAF-T-aligned hovedbok (`Decimal` end to end), cash-flow register (`/kontantstrom/`) with gross-to-net splitting and composite multi-line entries, manual vouchers (`/manuelt-bilag/`), analytical dimensions (`/avdelinger/`), monthly accruals (`/periodisering/`), monthly period locks and exportable chronological event log (`/perioder/`). Posted vouchers are immutable and corrected only by reversal. Append-only bilag archive (PDF, PNG, JPEG, WebP, GIF, HEIC) with magic-number checks, SHA-256 digests and EXIF/GPS-stripped thumbnails; local filesystem for development, Cloudflare R2 (`jurisdiction=eu`) for production |
| Sales invoicing & EHF (Peppol) | Sales documents checked against bokføringsforskriften § 5-1 before issue (each finding naming its paragraph), gapless machine numbering, Enhetsregisteret lookup and KID generation; products register (`/produkter/`), quotes and order confirmations (`/tilbud/`), recurring templates with opt-in scheduled automation (`auto_utkast` / `auto_send`) and customizable email/PDF styles, line and document discounts, full and partial credit notes (`delkreditnota`), credit-note refunds, overpayments (`2900`), foreign-currency invoicing (Norges Bank midkurs, § 5-1-1 nr. 6 NOK VAT restatement, IBAN/BIC, agio/disagio), English PDFs, company logo, extra EHF/PDF attachments, delivery notes (`pakkseddel`), customer groups, batch mass invoicing, shareable customer invoice/quote links (`fakturalenke`, `/vis-dokument/`), EEA outbound document mail (`/massefakturering/`), statutory reminders (`betalingspåminnelse`, `purring`, `inkassovarsel`, `forsinkelsesrente`), scheduled auto-purring, inkasso export, and bad-debt write-off (`7830`). EHF / Peppol BIS Billing 3.0 is frozen at issue (ahead of the 2027-01-01 requirement in lov 19. juni 2026 nr. 39) and sent/received over Peppol via Ademico Software (Belgium, EEA); see [docs/integrations/efaktura.md](docs/integrations/efaktura.md) and [docs/integrations/peppol.md](docs/integrations/peppol.md) |
| Supplier invoices, approvals & Mottatt | Accounts payable on account `2400` (`leverandørreskontro`, `/leverandorfaktura/`) in NOK and foreign currencies with year-end FX revaluation and supplier prepayments; configurable single-step and two-person approval flows (`attestering`, `/attestering/`); unified **Mottatt** inbox (`/innkommende/`) combining incoming Peppol EHF invoices, direct bulk uploads (`last-opp`), and per-company `@myntos.no` email intake with SPF/DKIM/DMARC verification, pure-Python HTML/text receipt-to-PDF rendering, 30-day `Søppelpost` quarantine, duplicate flagging, and temporary bulk-import override ([docs/integrations/mottak.md](docs/integrations/mottak.md)); opt-in automatic posting rules (`/autopost/`); and free Brreg/MVA counterparty register warnings (`/parter/`) |
| Bank, payments & settlements | `camt.053` bank statement import (NOK and foreign currencies) mapped per bank account (`1920`, `1921`, `1960` broker accounts, `2390` driftskreditt) with closing-balance verification, deduplication, bank rules, 1-to-many invoice matching, many-to-one voucher splits and composite splits (`/bank/`, [docs/integrations/bank.md](docs/integrations/bank.md)); ISO 20022 `pain.001` payment batches with four-eyes approval, `pain.002` status feedback, Nets OCR / `camt.054` incoming KID matching, and PSD2 Open Banking integration via ZTL Payment V2 (`/betalinger/`); corporate credit cards (`/firmakort/`); live third-party commerce & POS connectors (Stripe, Shopify, WooCommerce, Vipps MobilePay, Klarna, Zettle, SumUp, and custom HMAC webhooks) plus CSV settlements and daily cash Z-reports (`/oppgjor/`) |
| Payroll, A-melding, time, travel & HR | Norwegian payroll (`/lonn/`) implementing the 2026 forskuddstrekk reform (direct payment to Skatteetaten without `1950`), official 2025–2027 Skatteetaten trekktabeller, AGA zones, feriepenger, OTP, variable lines, benefits in kind (`naturalytelser`), garnishments (`utleggstrekk`), custom `lønnsarter`, `styrehonorar`/`frilanser`/`kår`, electronic Skattekort, payslip PDFs and NAV refunds; A-melding (`A02` XML validated against `a-meldingen_v2_3.xsd`, `A03`/`A07` reconciliation and annual Sammenstillingsoppgave, `/amelding/`); time tracking, project accounting (`prosjektregnskap`, fixed-price/a-konto/WIP), weekly timesheets and live `stempling` (`/timer/`, `/timelister/`, [`timelister/`](timelister/)); travel claims, outlays and ENK kjørebok (`/reise/`, 2026 rates, foreign per diem, AutoPASS CSV); vacation/sick leave and NAV Inntektsmelding XML/PDF (`/fravaer/`); HR personnel files and aml. § 14-6 employment contract PDFs (`/hr/`); shift scheduling (`/vaktplan/`); and employee self-service (`/min-lonn/`, [`ansatt/`](ansatt/)) |
| Reports, budgets, forecast & reconciliation | Statutory reports (`resultatregnskap`, `balanse`, `saldobalanse`, `hovedbok`, aged `kunde-`/`leverandørreskontro`, `MVA-spesifikasjon`) in JSON, PDF and Excel CSV (`/regnskap/`); P&L, balance, liquidity and dimension budgets with scenarios (`/budsjett/`); live 30/60/90/180-day cash flow forecast (`/likviditet/`); loans and AS dividends (`/laan/`); 6-area reconciliation center with auditor documentation ZIP and guided `forskuddsskatt`/`skatteoppgjør` booking (`/avstemming/`); interactive Kontohjelp and contextual help drawer (`/kontohjelp/`); and per-year chart of accounts management (`/kontoplan/`) |
| MVA (VAT) & customs | Date-effective SAF-T VAT codes, MVA-melding per period built from the ledger, validated by Skatteetaten and filed through Altinn on ID-porten (or downloaded as XML, `/mva/`, [docs/integrations/mva.md](docs/integrations/mva.md)); `omvendtAvgiftsplikt` for non-registered companies, dual returns (`alminnelig` + `primærnæring`), Maskinporten register/submission lookups, adjustments (`uttak`, `tap på krav`, `justering`, `tilbakeføring`), `terminflytting` and pre-registration code 6 reclassification (`/mva-justeringer/`); plus customs declarations (`81`–`85`), proportional input VAT, `momskompensasjon` and OSS/VOEC (`/toll-og-mva/`) |
| Opening balance, migration & year-end | Opening balance import (`/inngaende-balanse/`), multi-format migration from Fiken, Tripletex, SIE4, GBAT10, SAF-T, CSV/Excel and portable `regnskapsdump` ZIPs (`/tidligere-program/`), fixed-asset register with tax `saldoavskrivning` and accounting depreciation (`/anlegg/`, [docs/anlegg.md](docs/anlegg.md)), owned securities and tax `formue` valuations (`/verdipapirer/`), year-end closing with deferred tax (`utsatt skatt`) and logged reopening (`/arsavslutning/`), and guided AS liquidation (`/avvikling/`) |
| Skattemelding, RF-1086 & Årsregnskap | AS and ENK skattemelding with næringsspesifikasjon (`/skattemelding/`, including `forhåndsfastsetting` for dissolved AS in both current-year and prior-year formats, ENK `beregnet personinntekt`/`skjermingsfradrag` and hand-off to `skatteetaten.no`, PDF attachments, and async >10 MB validation; [docs/integrations/skatteetaten.md](docs/integrations/skatteetaten.md)); shareholder register (`aksjeeierbok`) and Aksjonærregisteroppgaven (RF-1086 / RF-1086-U) via Altinn 3 systembruker (`/aksjonaer/`, [docs/integrations/aksjonaer.md](docs/integrations/aksjonaer.md)); and annual accounts (RR-0002 / RR-0002-U) with prior-year comparatives, mandatory small-company notes, board/GM minutes PDFs and Altinn 3 filing (`brg/aarsregnskap-vanlig-202406`, `/aarsregnskap/`, [docs/integrations/aarsregnskap.md](docs/integrations/aarsregnskap.md)) |
| SAF-T Financial & data portability | Versioned SAF-T Financial export (v1.30 and v1.40) behind cross-reference and XSD checks, portable `regnskapsdump` ZIP (with PDFs, images and JSON), complete repatriation ZIP with SHA-256 manifest, and bokføringsforskriften § 7-5 EEA storage notification letter (`/saft/`, [docs/integrations/saf-t.md](docs/integrations/saf-t.md)) |
| Government auth, deadlines & messages | Maskinporten JWT grant, ID-porten authorization-code flow (`acr=idporten-loa-high`), Altinn 3 token exchange, systembruker onboarding (`/organisasjon/#altinn`), and Altinn 3 instance lifecycle ([docs/integrations/maskinporten.md](docs/integrations/maskinporten.md)); statutory deadlines with Norwegian public holidays, live Skatteetaten Frister API dates and revocable `.ics` feeds (`/frister/`); and Altinn Dialogporten messages plus Skatteetaten Krav og betalinger (`/meldinger/`) |
| Vertical & extended modules | Farming add-on (`landbruk`, NIBIO accounts, `/buskap/`, `/private-uttak/`, ENK `jordbrukskonto`/`skogOgToemmerkonto`/`jordbruksfradrag`, [docs/landbruk.md](docs/landbruk.md)), fishing 11.11% settlements, multi-company group consolidation and RF-1321 (`/konsern/`), inventory and purchase orders (`/lager/`), CRM pipeline (`/crm/`), associations and nonprofits (`/forening/`), contracts/property leases/HMS checklists (`/avtaler/`), and Scope 1–3 climate accounting (`/klimaregnskap/`) |
| Public API, AI agents, MCP & webhooks | Full public REST API under `/api/v1` with OpenAPI 3.1, interactive developer portal (`/api/`), `Idempotency-Key` retries, per-company agent keys (`myntos_ck_`) with human `/godkjenning/` approvals, IP-bound invoicing integration keys (`myntos_ik_`), OAuth 2.1 + PKCE (`/oauth-godkjenn/`) and Streamable HTTP Remote MCP (`/api/v1/mcp`), developer sandbox companies (`/utvikler/`), outbound HMAC-SHA256 webhooks (`/webhooks/`), and agent skills + help articles ([docs/agents/llms.txt](docs/agents/llms.txt), [docs/agents-and-api.md](docs/agents-and-api.md)) |
| Optional in-process plugins | Myntos runs, migrates and passes its full test suite standalone with no plugin installed. Optional deployment-specific capabilities (such as the hosted service's built-in KI assistant, receipt/invoice reading, and Analyse/KI-revisor) plug into the same FastAPI process via `importlib.metadata` entry points under `myntos.plugins` ([`backend/src/myntos/ext.py`](backend/src/myntos/ext.py)) |

## Tech stack

- **Frontends:** [Astro](https://astro.build) 7 + TypeScript on Cloudflare Workers: main accounting app ([`frontend/`](frontend/)), employee timesheet portal ([`timelister/`](timelister/)), and employee self-service portal ([`ansatt/`](ansatt/))
- **Backend:** Python 3.12 + [FastAPI](https://fastapi.tiangolo.com) + SQLAlchemy (async), hosted in Norway (Gigahost AS, Sandefjord; uvicorn under systemd, Caddy for TLS) ([`backend/`](backend/))
- **Edge & storage:** Cloudflare R2 (`jurisdiction=eu`) for bilag storage and Cloudflare Email Worker for per-company `@myntos.no` invoice intake ([`infra/cloudflare/email-worker/`](infra/cloudflare/email-worker/))
- **Database:** PostgreSQL (Neon in Frankfurt, EEA, with continuous point-in-time recovery in production; migrations via Alembic); see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the legal storage rules
- **Package managers:** [uv](https://docs.astral.sh/uv/) (Python), [pnpm](https://pnpm.io) (Node)

## Repository layout

```
myntos/
├── backend/                 # Python API (FastAPI, src layout)
│   ├── src/myntos/
│   │   ├── api/             # Versioned HTTP endpoints (/api/v1) & OpenAPI customization
│   │   ├── auth/            # Sessions, TOTP, passkeys, OIDC (Google/Microsoft/Apple/BankID),
│   │   │                    # agent/integration keys, OAuth 2.1/MCP, Maskinporten & ID-porten
│   │   ├── core/            # Configuration, i18n, holidays, mail, security middleware
│   │   ├── db/              # SQLAlchemy async base & sessions
│   │   ├── domain/          # Accounting domains (ledger, bilag, faktura, leverandor, bank,
│   │   │                    # mva, lonn, timer, fravaer, hr, arsoppgjor, avstemming, peppol,
│   │   │                    # mottak, byraa, identity, etc.)
│   │   ├── integrations/    # Skatteetaten, Altinn, Brreg, Ademico (Peppol), Norges Bank, Open Banking
│   │   ├── saft/            # SAF-T Financial export/import, regnskapsdump & repatriation ZIP
│   │   ├── skattemelding/   # AS & ENK skattemelding + næringsspesifikasjon XML
│   │   ├── aksjonaer/       # Aksjonærregisteroppgaven (RF-1086) XML
│   │   ├── aarsregnskap/    # Årsregnskap (RR-0002) XML & PDF
│   │   ├── amelding/        # A-melding (A02/A03/A07) XML & reconciliation
│   │   ├── storage/         # Document & working-file storage (local / Cloudflare R2 EU)
│   │   └── ext.py           # Optional in-process plugin extension points (myntos.plugins)
│   ├── migrations/          # Alembic migrations
│   └── tests/
├── frontend/                # Main Astro app (myntos.no); conventions in docs/frontend-conventions.md
├── timelister/              # Employee timesheet portal (timelister.myntos.no)
├── ansatt/                  # Employee self-service portal (ansatt.myntos.no)
├── portal-shared/           # Shared layouts, components, styles, i18n & scripts for timelister/ and ansatt/
├── docs/                    # Architecture, roadmap, integration guides, agent skills & help articles
├── infra/                   # Cloudflare Workers notes, R2, email sending & inbound email worker
├── Makefile                 # Convenience targets for local dev, tests and lint
└── .github/                 # CI, PR & issue templates, CODEOWNERS
```

## Getting started

Prerequisites: **Python ≥ 3.12**, **[uv](https://docs.astral.sh/uv/getting-started/installation/)**,
**Node ≥ 22.23.5** (managed automatically by pnpm), **[pnpm](https://pnpm.io/installation)**. The backend connects to
any PostgreSQL instance named by `DATABASE_URL` (managed in an EEA region in
production), and the test suite runs against in-memory SQLite without an
external database.

```bash
# 1. Configuration: copy the example env file and adjust as needed
cp .env.example .env

# 2. Backend
cd backend
uv sync                                  # create venv + install deps
uv run alembic upgrade head              # bring PostgreSQL schema up to date
uv run uvicorn myntos.main:app --reload  # http://localhost:8000/docs

# 3. Main frontend (separate terminal)
cd frontend
cp .env.example .env                     # points the site at the API
pnpm install
pnpm dev                                 # http://localhost:4321

# 4. Optional standalone employee portals (separate terminals)
cd timelister && cp .env.example .env && pnpm install && pnpm dev  # http://localhost:4322
cd ansatt     && cp .env.example .env && pnpm install && pnpm dev  # http://localhost:4323
```

Shortcut targets are also available in [`Makefile`](Makefile) (`make backend`,
`make frontend`, `make timelister`, `make ansatt`, `make test`, `make lint`).

## Self-hosting

You can self-host the complete Norwegian accounting engine, REST API, Remote
MCP server, and `/drift/` console with Docker Compose (no private plugins or
cloud accounts required):

```bash
./scripts/init-selfhost.sh          # creates a minimal .env with generated keys (HTTP :8080)
# Or direct HTTPS with automatic Let's Encrypt (no manual YAML edits):
# ./scripts/init-selfhost.sh https://regnskap.example.no
# Or behind an existing host reverse proxy (Nginx / Traefik / Caddy):
# ./scripts/init-selfhost.sh --behind-proxy https://regnskap.example.no
docker compose up -d --build        # PostgreSQL + FastAPI backend + Caddy web UI
```

The frontend automatically detects that the optional private KI plugin is not
installed (`GET /api/v1/health`) and hides built-in KI controls cleanly; if you
want AI on a self-hosted instance, connect Claude, ChatGPT, or a local agent
through the built-in Remote MCP endpoint (`/api/v1/mcp`). See
[docs/self-hosting.md](docs/self-hosting.md) and the Norwegian walkthrough at
[myntos.no/selvhosting](https://myntos.no/selvhosting/).

Run the quality gates locally before pushing (CI runs the same):

```bash
cd backend
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests
uv run pytest

cd ../frontend
pnpm test && pnpm test:workers           # Vitest over src/lib (incl. company isolation) + Workers
pnpm check && pnpm check:workers && pnpm build && pnpm check:seo && pnpm check:i18n --strict

cd ../timelister
pnpm test && pnpm check:shared && pnpm check && pnpm build && pnpm check:i18n

cd ../ansatt
pnpm test && pnpm check:shared && pnpm check && pnpm build && pnpm check:i18n
```

## Configuration

All configuration is environment-driven (12-factor). Copy
[.env.example](.env.example) to `.env` and fill in your values; the file
documents every variable. **Never commit `.env` or key material**; the
`.gitignore` and the gitleaks pre-commit hook guard against it, but the
responsibility is yours.

Maskinporten and ID-porten client registration (required for real Skatteetaten
and Altinn API calls) is done in Digdir's Samarbeidsportalen and is deliberately
kept out of this repo; see [docs/integrations/maskinporten.md](docs/integrations/maskinporten.md).

## Security

This program handles accounting data and government API credentials, so
security is a design constraint, not an afterthought:

- No secrets in the repo, enforced by `.gitignore` + gitleaks in pre-commit and CI.
- Maskinporten and ID-porten private keys live outside the repo (or in the gitignored `secrets/`).
- Dependencies are locked (`uv.lock`, `pnpm-lock.yaml`), audited in CI (`pip-audit`, `pnpm audit --prod`), and monitored by GitHub Dependabot security alerts.
- Security headers, origin-checked cookie writes, and least-privilege API scopes by default.

Found a vulnerability or something that looks wrong? Please report it privately
by emailing [kontakt@myntos.no](mailto:kontakt@myntos.no) or using GitHub's
private vulnerability reporting; see [SECURITY.md](SECURITY.md).

## Legal context

Two Norwegian legal requirements shape the architecture:

1. **SAF-T Financial:** entities with bookkeeping obligations that keep
   electronic records must be able to export their accounts in the SAF-T
   format on demand from Skatteetaten. The database schema is therefore
   SAF-T-aligned from the start (standard kontoplan mapping, standard VAT
   codes, immutable journal).
2. **Oppbevaringsplikt:** vouchers and records must stay retrievable for the
   full retention period, which drives the append-only bilag archive and the
   choice of storage location. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Contributing

Bug reports, questions and discussion are welcome: open a GitHub issue or email
[kontakt@myntos.no](mailto:kontakt@myntos.no). Code contributions need a signed CLA or
copyright assignment first, because the licensor must hold the rights to
everything it licenses, and code somebody else holds the copyright to could not
be licensed on the terms below. See
[CONTRIBUTING.md](CONTRIBUTING.md) for that, the development setup and the
conventions used in this codebase.

## License

**Source-available under the [Elastic License 2.0](LICENSE), not open
source.** Copyright © 2026 Lindeman Technologies AS (Org. no. 938 193 045).
In short, and the license text decides:

- You may read, run, modify and self-host Myntos, for your own books or your
  company's, free of charge and without any agreement with us.
- You may not offer Myntos to others as a hosted or managed service.
- You must keep the license and copyright notices, and mark copies you change.
- The license grants no rights to the name or the logo.

Myntos itself is offered as a hosted service at [myntos.no](https://myntos.no),
free for good (including «Lite» KI and free Peppol EHF sending and receiving
with no EHF limit); optional monthly KI plans offer larger KI models and direct
PSD2 bank integration, billed monthly by Norwegian invoice with cancel any time
([myntos.no/priser](https://myntos.no/priser/)); see
[docs/ROADMAP.md](docs/ROADMAP.md). The Elastic License is not OSI-approved, so
please don't describe Myntos as open source (it isn't).
