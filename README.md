# Myntos

**Norwegian accounting with direct submission to Skatteetaten, developed in
the open.**

Myntos is a regnskapsprogram (accounting program) built to file the
skattemelding, næringsspesifikasjon, MVA-melding, Aksjonærregisteroppgaven
(RF-1086) and årsregnskap (RR-0002) directly through Altinn and Skatteetaten's
APIs, with the legally required SAF-T Financial export and a proper bilag
(voucher) archive. The full source is public: accounting software handles your
books and your identity, and you should be able to read exactly what it does.

> **⚠️ Use at your own risk (på eget ansvar).** Myntos comes with **no
> warranty and no liability whatsoever**. It is not accounting, tax or legal
> advice; you are solely responsible for everything you record and everything
> you submit to Skatteetaten or any other authority. Read
> [DISCLAIMER.md](DISCLAIMER.md) before using the software.

> **Status (`beta 1.4.3+`).** Accounts (including optional TOTP two-factor
> authentication), companies and per-company access (including read-only
> `revisor` role, multi-client `/klienter/` overview and Altinn client
> delegations), customers and suppliers (with free Brreg/MVA register warnings),
> the cash-flow register with its bilag archive, invoicing with EHF sending and
> opt-in receiving over Peppol (through Ademico Software's access point),
> products register (`/produkter/`), quotes and order confirmations (`/tilbud/`),
> time tracking, projects and 1-click re-invoicing (`/timer/`), recurring
> invoice templates, partial credit notes, line/document discounts, English
> PDFs, company logo, foreign-currency invoicing (Norges Bank midkurs, § 5-1-1
> nr. 6 NOK VAT restatement, Peppol dual TaxTotal, IBAN/BIC, agio/disagio),
> customer invoice payment tracking (in full, partial, 1-to-many bank matching,
> `2900` overpayments, credit-note refunds), statutory invoice reminders
> (`betalingspåminnelse`, `purring`, `inkassovarsel`, `forsinkelsesrente`) and
> bad-debt write-off (`tap på fordring`, konto 7830), supplier invoices on
> account 2400 (`leverandørreskontro`) with configurable approval flow and
> two-person double approval (`/attestering/`), the unified Mottatt inbox
> (Peppol EHF + per-company `@myntos.no` e-mail intake), travel claims,
> employee outlays and ENK kjørebok (`/reise/`), payment-service settlements
> (Vipps/Stripe/Klarna CSV) and daily cash Z-reports (`/oppgjor/`), fixed-salary
> payroll (`/lonn/`, 2026 forskuddstrekk reform, AGA zones, feriepenger, OTP,
> electronic Skattekort) and A-melding (`/amelding/`, A02/A03/A07 reconciliation
> and Sammenstillingsoppgave), loans and AS dividends (`/laan/`), monthly
> accruals (`periodisering`), monthly period locks (`periodelås`) and exportable
> chronological event log (`hendelseslogg`), statutory accounting reports,
> budgets (`/budsjett/`), multi-month cash flow forecast (`/likviditet/`),
> period/year-end reconciliation center with auditor ZIP and guided
> forskuddsskatt/skatteoppgjør booking (`/avstemming/`), interactive Kontohjelp
> and in-app contextual help drawer (`/kontohjelp/`), bank import (camt.053)
> with bank rules and composite splits, opening balance, fixed-asset register,
> year-end closing, statutory deadlines with Norwegian public holidays, live
> Skatteetaten Frister API dates and revocable `.ics` feeds (`/frister/`),
> Altinn Dialogporten messages and Skatteetaten Krav og betalinger
> (`/meldinger/`), outbound HMAC-signed webhooks (`/webhooks/`), Analyse
> (figures, charts, background KI categorisation, «Dyp KI-analyse», «KI-revisor»
> anomaly review, and KI chat with inline charts), deterministic pre-filing MVA
> reconciliation and the MVA-melding, SAF-T import and export (including full
> ZIP repatriation export and § 7-5 EEA storage notification letter),
> skattemelding with næringsspesifikasjon for AS and ENK (including ENK farm
> tax cards `jordbrukskonto`, `skogOgToemmerkonto` and `jordbruksfradrag`),
> aksjeeierbok with Aksjonærregisteroppgaven (RF-1086), and årsregnskap
> (RR-0002) to Regnskapsregisteret are all built. The AS skattemelding was
> filed through Altinn in Skatteetaten's test environment (2026-10-22) and is
> switched on in production; the MVA-melding was first filed from production on
> 2026-11-02; live Ademico Peppol EHF sending and webhook receiving was
> verified in production on 2026-11-28; ENK skattemelding, RF-1086, årsregnskap
> (RR-0002), and payroll/A-melding are built and validated against official
> schemas and awaiting live TT02/production smoke verification. Not built yet:
> direct live PSD2 bank feed (statements are uploaded as camt.053 files) and
> in-app bank bill payment initiation. See [docs/ROADMAP.md](docs/ROADMAP.md).

## Features

| Feature | Notes | Status |
| --- | --- | --- |
| Accounts and access | Email and password, or a federated provider: Google, Microsoft, and BankID through a broker (built, not yet switched on; an account that signs in with BankID signs in with nothing else, as BankID's terms require) ([docs/ARCHITECTURE.md § Federated providers](docs/ARCHITECTURE.md#federated-providers)); the address is confirmed by mail, a forgotten password is reset by mail, and `/konto/` lists where you are signed in and deletes the account while keeping the books ([docs/gdpr.md](docs/gdpr.md)). One account keeps books for as many companies as it likes, switched from any page, so a regnskapsfører holds one company per client. **Access is per company**: a colleague is invited to one set of books with a role, sees nothing of the account's other clients, and a subscription attaches to the books rather than to a person | Working |
| Cash-flow register | Money in and out with a category that decides account and VAT code, gross-to-net split, immediate posting, corrections by reversal | Working |
| Fakturering | Salgsdokument checked against bokføringsforskriften § 5-1 before it is issued, with each finding naming its paragraph; gapless machine numbering (a draft has no number, so discarding one leaves no hole); posted and archived on issue; customer payments registered against invoices (in full or in part, manually on `/faktura/` or from bank reconciliation via KID); corrected only by kreditnota | Working |
| E-faktura (EHF / Peppol BIS Billing 3.0) | Generated and frozen at issue, ahead of the 2027-01-01 requirement in lov 19. juni 2026 nr. 39, and sent over Peppol through Ademico Software's access point (Belgium, EEA) in the same press that issues it, once the company is registered for e-invoicing; a credit note follows its invoice. Opt-in receiving of supplier EHF invoices over Peppol into `/innkommende/` with direct booking and PDF bilag archiving. See [docs/integrations/efaktura.md](docs/integrations/efaktura.md) and [docs/integrations/peppol.md](docs/integrations/peppol.md) | Working |
| Mottatt (unified inbox) | Combines incoming Peppol EHF supplier invoices and per-company `@myntos.no` e-mail invoice intake on `/innkommende/`, with source toggle, SPF/DKIM/DMARC sender checks, optional strict allowlist mode, optional KI reading, and direct booking into the ledger and bilag archive. See [docs/integrations/mottak.md](docs/integrations/mottak.md) | Working |
| Double-entry ledger (hovedbok) | SAF-T-aligned data model from day one | Working |
| Bilagsføring with document archive | PDFs and photos (PNG, JPEG, WebP, GIF and HEIC) attached to a posted voucher; append-only, validated by magic number, digest stored, original kept byte for byte; a photo's thumbnail is made from a copy stripped of EXIF and GPS | Working |
| Faktura read into the entry form | Upload the bilag first, a PDF or a photo, or several files for one bilag: date, amount, VAT, invoice number and counterparty are read out of the text layer, and photos and screenshots are transcribed by Løynd; the category is chosen from a numbered menu by [Løynd](https://loynd.no)'s model, inside the EEA: its own model in Norway at the level «Gratis», a larger one at «Medium» or «Smart» for a company with a KI plan. Optional, and off without a key. Nothing posts until the user confirms (see [/ki/about/](https://myntos.no/ki/about/)) | Working |
| An invoice that fills itself in | The buyer comes from Enhetsregisteret on the organisasjonsnummer (name, address, and the number an EHF invoice is addressed by); the KID is assigned at issue as `YYYYMMDD` + fakturanummer + MOD10 kontrollsiffer, so incoming bank payments match the right kundereskontro; the lines can be copied from the last invoice to the same customer, or set up from a sentence describing the sale by the same Norwegian model. Every amount is still computed by the ledger, and § 5-1 is still checked at issue | Working |
| Customers and suppliers | SAF-T parties with balance accounts, optional on any payment | Working |
| Bank import | camt.053 statements at `/bank/`, checked against their own closing balance, archived and deduplicated; each movement matched to the voucher that books it, linked to an open invoice payment via KID, or posted as a new voucher through the register. See [docs/integrations/bank.md](docs/integrations/bank.md) | Working |
| Analyse | Income, costs and result before tax for any period against the same dates a year earlier on `/analyse/`, with interactive charts, table toggles, optional background KI categorisation at «Gratis» and «Dyp KI-analyse» deep reports. Works with KI off too. See [docs/analyse.md](docs/analyse.md) | Working |
| Opening balance, fixed assets and årsavslutning | `/inngaende-balanse/` brings books from another system in as one voucher (typed or a saldobalanse CSV, open items per party); `/tidligere-program/` imports full earlier years from SAF-T files; `/anlegg/` tracks fixed assets with tax depreciation (saldoavskrivning); `/arsavslutning/` closes a year for an AS or ENK, with tax and disposition, and reopens it only with a logged reason | Working |
| Kontoplan | `/kontoplan/`: add, rename, deactivate and regroup accounts per year, and the VAT registration with the date it took effect, read on each entry's own date | Working |
| Document storage | Local filesystem for development, Cloudflare R2 (`jurisdiction=eu`) for production | Working |
| MVA-håndtering | VAT calculation on the standard SAF-T mva codes, the MVA-melding per period at `/mva/`, uttak, tap på krav, justering and tilbakeføring at `/mva-justeringer/`, filing through Altinn on the person's ID-porten login, and the melding as XML for upload by hand. Skatteetaten's validation answered it in TT02 on 2026-10-10, and the first melding was filed from production on 2026-11-02. See [docs/integrations/mva.md](docs/integrations/mva.md) | Working |
| SAF-T Financial export | Required by law (bokføringsforskriften) for electronic bookkeeping. v1.30 and v1.40 at `/saft/`, behind a cross-reference check of our own. See [docs/integrations/saf-t.md](docs/integrations/saf-t.md) | Working |
| Skattemelding + næringsspesifikasjon | For both aksjeselskap (AS) and enkeltpersonforetak (ENK): built from a closed year at `/skattemelding/`, checked by Skatteetaten, filed through Altinn on the person's ID-porten login, and the answer kept with the year; a dissolved AS's last year as a forhåndsfastsetting. For ENK, computes beregnet personinntekt and skjermingsfradrag, preserves all personal posts untouched, and hands off to skatteetaten.no by default. AS filed end to end in TT02; ENK XSD-validated and awaiting live TT02 verification. See [docs/integrations/skatteetaten.md](docs/integrations/skatteetaten.md) | Working (AS + ENK) |
| Aksjeeierbok + RF-1086 | Shareholder register (aksjeloven § 4-5) and Aksjonærregisteroppgaven (RF-1086 / RF-1086-U) at `/aksjonaer/`: share classes, shareholders, events, ledger account 2000 cross-check, Skatteetaten prefill import, official XSD validation, and direct submission via Altinn 3 systembruker. See [docs/integrations/aksjonaer.md](docs/integrations/aksjonaer.md) | Working |
| Årsregnskap to Regnskapsregisteret | Annual accounts (RR-0002 / RR-0002-U) at `/aarsregnskap/`: resultatregnskap, disposition and balanse with prior-year comparatives, mandatory small-company notes (regnskapsloven § 7-35 ff.), board and general-meeting minutes PDFs, official XSD validation, and Altinn 3 filing (`brg/aarsregnskap-vanlig-202406`, systembruker preparation + ID-porten board signing). See [docs/integrations/aarsregnskap.md](docs/integrations/aarsregnskap.md) | Working |
| Maskinporten + ID-porten auth | The JWT grant, the ID-porten authorization-code flow, the Altinn token exchange, Altinn 3 systembruker onboarding (`/organisasjon/#altinn`), and the Altinn 3 instance lifecycle are implemented, tested against stubs, and verified live in TT02 (docs/ROADMAP.md, phase 0b). Maskinporten covers retrieval APIs and systembruker preparation/RF-1086; **submission of skattemelding, MVA and årsregnskap signing legally require an ID-porten login**, which is why those routes take a person's token as a required argument. Clients are registered with Digdir in test and in production (see [docs/integrations/maskinporten.md](docs/integrations/maskinporten.md)) | Working |

## Tech stack

- **Frontend:** [Astro](https://astro.build) 7 + TypeScript on Cloudflare Workers ([`frontend/`](frontend/))
- **Backend:** Python 3.12 + [FastAPI](https://fastapi.tiangolo.com) + SQLAlchemy, self-hosted in Norway (uvicorn under systemd, Caddy for TLS); the frontend alone is on Cloudflare Workers ([`backend/`](backend/))
- **Database:** PostgreSQL in an EEA region (migrations via Alembic); see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the legal storage rules
- **Package managers:** [uv](https://docs.astral.sh/uv/) (Python), [pnpm](https://pnpm.io) (Node)

## Repository layout

```
Myntos/
├── backend/                 # Python API (FastAPI, src layout)
│   ├── src/myntos/
│   │   ├── api/             # HTTP endpoints (versioned)
│   │   ├── auth/            # Myntos login (passwords, sessions, federated OIDC login) + Maskinporten/ID-porten
│   │   ├── core/            # Configuration, security, cross-cutting concerns
│   │   ├── db/              # SQLAlchemy base, sessions (+ migrations/)
│   │   ├── domain/          # Accounting core: ledger, bilag, faktura, bank, mva, arsoppgjor, analyse, identity
│   │   ├── integrations/    # Skatteetaten / Altinn / Brreg / Ademico / Løynd / Norges Bank API clients
│   │   ├── saft/            # SAF-T Financial export
│   │   └── storage/         # Document storage for bilag (local / R2)
│   ├── migrations/          # Alembic migrations
│   └── tests/
├── frontend/                # Astro app (pnpm); conventions in docs/frontend-conventions.md
├── docs/                    # Architecture, roadmap, integration guides
├── infra/                   # Cloudflare notes: the frontend Worker, R2, email sending
└── .github/                 # CI, dependabot, PR template, CODEOWNERS
```

## Getting started

Prerequisites: **Python ≥ 3.12**, **[uv](https://docs.astral.sh/uv/getting-started/installation/)**,
**Node ≥ 22**, **[pnpm](https://pnpm.io/installation)**. No Docker: the
database is a managed PostgreSQL in an EEA region, named by `DATABASE_URL`, and
the test suite runs against SQLite without any database at all.

```bash
# 1. Configuration: copy the example env file and adjust as needed
cp .env.example .env

# 2. Backend
cd backend
uv sync                                        # create venv + install deps
uv run uvicorn myntos.main:app --reload  # http://localhost:8000/docs

# 3. Frontend (separate terminal)
cd frontend
cp .env.example .env                           # points the site at the API
pnpm install
pnpm dev                                       # http://localhost:4321

# The backend needs a database to do anything. Point DATABASE_URL at one
# (managed, EEA region) and bring the schema up to date.
cd backend && uv run alembic upgrade head
```

Run the quality gates locally before pushing (CI runs the same):

```bash
cd backend
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests
uv run pytest

cd ../frontend
pnpm test                                      # Vitest over src/lib: the company wall
pnpm check && pnpm build
```

## Configuration

All configuration is environment-driven (12-factor). Copy
[.env.example](.env.example) to `.env` and fill in your values; the file
documents every variable. **Never commit `.env` or key material**; the
`.gitignore` and the gitleaks pre-commit hook guard against it, but the
responsibility is yours.

Maskinporten client registration (required for any real Skatteetaten API
calls) is done in Digdir's Samarbeidsportalen and is deliberately kept out of
this repo; see [docs/integrations/maskinporten.md](docs/integrations/maskinporten.md).

## Security

This program handles accounting data and government API credentials, so
security is a design constraint, not an afterthought:

- No secrets in the repo, enforced by `.gitignore` + gitleaks in pre-commit and CI.
- Maskinporten private keys live outside the repo (or in the gitignored `secrets/`).
- Dependencies are locked (`uv.lock`, `pnpm-lock.yaml`) and watched by Dependabot.
- Security headers and least-privilege API scopes by default.

Found a vulnerability? Please report it responsibly; see [SECURITY.md](SECURITY.md).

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

Bug reports and discussion are welcome. Code contributions need a signed CLA or
copyright assignment first, because the licensor must hold the rights to
everything it licenses, and code somebody else holds the copyright to could not
be licensed on the terms below. See
[CONTRIBUTING.md](CONTRIBUTING.md) for that, the development setup and the
conventions used in this codebase.

## License

**Source-available under the [Elastic License 2.0](LICENSE), not open
source.** Copyright © 2026 Andreas Lindeman. In short, and the license text
decides:

- You may read, run, modify and self-host Myntos, for your own books or your
  company's, free of charge and without any agreement with us.
- You may not offer Myntos to others as a hosted or managed service.
- You must keep the license and copyright notices, and mark copies you change.
- The license grants no rights to the name or the logo.

Decided 2026-10-22, replacing the proprietary license of 2026-10-10, so that
the self-hosting the website promises is actually granted. Myntos itself is
offered as a hosted service, free for good, «Gratis» KI included; the one
thing sold is an optional monthly KI plan for the larger KI models, billed
monthly by Norwegian invoice with cancel any time ([myntos.no/priser](https://myntos.no/priser/),
[docs/integrations/mollie.md](docs/integrations/mollie.md)); see
[docs/ROADMAP.md](docs/ROADMAP.md). The Elastic License is not OSI-approved,
so please don't describe Myntos as open source (it isn't).
