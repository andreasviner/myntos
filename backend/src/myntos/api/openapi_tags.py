"""OpenAPI 3.1 tag descriptions and tag-group definitions for Myntos."""

from __future__ import annotations

from typing import Any

# Every router tag with a clear description for developers unfamiliar with
# Norwegian accounting terminology. Kept complete by tests/test_api_dx.py.
OPENAPI_TAGS: list[dict[str, str]] = [
    # Start & Auth
    {
        "name": "meta",
        "description": (
            "Service liveness (`GET /api/v1/health`) and machine-readable API error catalog "
            "(`GET /api/v1/meta/errors`). No credentials required."
        ),
    },
    {
        "name": "agent",
        "description": (
            "API keys for AI agents and developer programs: token exchange "
            "(`POST /api/v1/agent/token`), self-inspection (`GET /api/v1/agent/me`), "
            "revocation, and human key management."
        ),
    },
    {
        "name": "godkjenning",
        "description": (
            "Human-in-the-loop approval queue (`/godkjenning/`). Tracks requests held with "
            "`202 approval_pending`, attaching receipts to pending payments, and filing requests."
        ),
    },
    {
        "name": "integrasjoner",
        "description": (
            "IP-bound static server integration keys (`myntos_ik_…`) for automated invoicing "
            "without human approval. Owner-only browser management."
        ),
    },
    {
        "name": "webhooks",
        "description": (
            "Signed outbound HTTPS webhooks (`X-Myntos-Signature` HMAC-SHA256) for real-time "
            "accounting events, delivery logs, retries, and the public event catalog "
            "(`GET /api/v1/webhooks/events`)."
        ),
    },
    {
        "name": "auth",
        "description": (
            "Human sign-in, registration, password reset, e-mail verification, OIDC "
            "(Google/Microsoft/BankID), and invitations. Browser sessions only."
        ),
    },
    {
        "name": "account",
        "description": (
            "Personal account settings: active sessions, linked providers, TOTP 2FA, and "
            "GDPR erasure planning. Browser sessions only."
        ),
    },
    # Company & Setup
    {
        "name": "companies",
        "description": (
            "Company books (`selskap`): details, VAT status, bank accounts, financial years, "
            "company closure/reopening, and Brønnøysund register confirmation."
        ),
    },
    {
        "name": "organizations",
        "description": (
            "Parent user account container (`organisasjon`) that owns one or more companies. "
            "Browser sessions only."
        ),
    },
    {
        "name": "klienter",
        "description": (
            "Bookkeeper multi-client portfolio overview across companies a user has access to. "
            "Browser sessions only."
        ),
    },
    {
        "name": "members",
        "description": (
            "Per-company team memberships, roles (`owner`, `admin`, `member`, `viewer`, "
            "`revisor`), and invitations. Browser sessions only."
        ),
    },
    {
        "name": "enhetsregisteret",
        "description": (
            "Live lookup of Norwegian legal entities, addresses, MVA registration, and board "
            "roles in Brønnøysundregistrene."
        ),
    },
    {
        "name": "kontoplan",
        "description": (
            "Chart of accounts (NS 4102 `kontoplan`), SAF-T grouping codes, custom accounts, "
            "and account activation/deactivation."
        ),
    },
    {
        "name": "dimensjoner",
        "description": (
            "Accounting dimensions: departments (`avdeling`), projects (`prosjekt`), and farm "
            "lines (`driftsgren`), plus per-dimension profit & loss."
        ),
    },
    {
        "name": "parter",
        "description": (
            "Customers (`kunde`) and suppliers (`leverandor`) master data, plus live "
            "Brønnøysund and MVA register health checks."
        ),
    },
    {
        "name": "produkter",
        "description": (
            "Reusable products and services catalogue (`produktregister`) with net/cost prices, "
            "UN/ECE units, VAT codes, and custom sales accounts."
        ),
    },
    # Daily Bookkeeping
    {
        "name": "kontantstrøm",
        "description": (
            "Payments in and out (`inn- og utbetalinger`), split/composite entries, receipt AI "
            "extraction, bilag archive attachments, corrections, and reversals."
        ),
    },
    {
        "name": "bilag",
        "description": (
            "Complete posted voucher journal (`bilagsjournal`) across all journals (`KONTANT`, "
            "`SALG`, `MANUELT`, `LONN`, `MVA`, `IB`, `IMPORT`, `AVS`), plus single-voucher lookup."
        ),
    },
    {
        "name": "manuelt-bilag",
        "description": (
            "Arbitrary balanced double-entry manual journal entries (`manuelt bilag`) with "
            "preview/review, single posting, atomic batch posting (up to 50 vouchers), "
            "corrections, and reversals."
        ),
    },
    {
        "name": "oppgjør",
        "description": (
            "Payment-service settlement imports (Vipps, Stripe, Klarna CSV with VAT-free fee "
            "splitting) and daily cash register Z-reports (`dagsoppgjør`)."
        ),
    },
    {
        "name": "tilkoblinger",
        "description": (
            "Live third-party webshop, payment-provider, and POS connectors (`koblinger`: "
            "Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, and "
            "signed webhooks), canonical event review queue, and 1-click multi-VAT booking."
        ),
    },
    {
        "name": "bank",
        "description": (
            "Bank statement import (`camt.053`), 1:1 and 1-to-many reconciliation, composite "
            "bank splits, automated bank rules (`bankregler`), and invoice payment matching."
        ),
    },
    {
        "name": "mottak",
        "description": (
            "Unified incoming document inbox (`Mottatt`) for e-mailed PDF/image invoices "
            "(`@myntos.no`) and sender verification."
        ),
    },
    {
        "name": "leverandørfaktura",
        "description": (
            "Supplier invoices and accounts payable (`leverandørreskontro` on account 2400): "
            "registration, supplier prepayments, partial/full payments, and reversals."
        ),
    },
    {
        "name": "attestering",
        "description": (
            "Configurable single-step and two-person purchase/expense approval workflows "
            "(`attestering`) for supplier invoices and travel claims."
        ),
    },
    {
        "name": "reise",
        "description": (
            "Travel claims (`reiseregning`), employee expense outlays (`utlegg`), and ENK "
            "mileage logs (`kjørebok`) with statutory Norwegian rates."
        ),
    },
    # Invoicing & Projects
    {
        "name": "faktura",
        "description": (
            "Sales invoices and credit notes (`bokføringsforskriften § 5-1`): drafts, compliance "
            "checks, NOK & FX invoicing, PDF/EHF generation, payments, reminders (`purring`), "
            "recurring templates, and bad-debt write-offs."
        ),
    },
    {
        "name": "e-faktura",
        "description": (
            "Peppol BIS Billing 3.0 (EHF) sending, ELMA recipient lookup, delivery tracking, "
            "and incoming supplier e-invoices."
        ),
    },
    {
        "name": "tilbud",
        "description": (
            "Quotes and order confirmations (`tilbud` / `ordrebekreftelse`) with "
            "Norwegian/English PDFs and one-click conversion to draft invoices."
        ),
    },
    {
        "name": "timer",
        "description": (
            "Time tracking, billable projects, re-billable expenses, hour budgets, and turning "
            "unbilled time into draft sales invoices."
        ),
    },
    {
        "name": "periodisering",
        "description": (
            "Accrual schedules (`periodisering`) spreading prepaid costs and deferred revenue "
            "across monthly periods."
        ),
    },
    # Reports, Budgets & Analytics
    {
        "name": "regnskap",
        "description": (
            "Statutory Norwegian financial reports: income statement (`resultatregnskap`), "
            "balance sheet (`balanse`), trial balance (`saldobalanse`), general ledger "
            "(`hovedbok`), open customer/supplier items (`reskontro`), and VAT specification, "
            "in JSON, PDF, and Excel CSV."
        ),
    },
    {
        "name": "analyse",
        "description": (
            "Period-over-period financial analytics, reusable datasets, monthly breakdowns, "
            "and optional deep AI analysis / KI-revisor reports."
        ),
    },
    {
        "name": "budsjett",
        "description": (
            "Annual and monthly budgets (`budsjett`) by P&L account or NS 4102 group, "
            "prior-year seeding, variance tracking, and PDF/CSV export."
        ),
    },
    {
        "name": "likviditet",
        "description": (
            "Live multi-month cash flow forecast (`likviditetsprognose`) from bank balances, "
            "open receivables/payables, recurring invoices, MVA, and payroll obligations."
        ),
    },
    {
        "name": "avstemming",
        "description": (
            "Period and year-end account reconciliation center (`avstemming`), auditor "
            "documentation ZIP with SHA-256 manifest, and tax settlement booking."
        ),
    },
    {
        "name": "perioder",
        "description": (
            "Monthly period locks (`periodelås`) preventing backdated postings, plus the "
            "chronological audit event log (`hendelseslogg`)."
        ),
    },
    {
        "name": "saft",
        "description": (
            "SAF-T Financial XML export (v1.30/v1.40), complete ZIP data export, Excel export, "
            "§ 7-5 EEA notice, and SAF-T / Tripletex migration imports."
        ),
    },
    # Payroll & Tax Filings
    {
        "name": "lonn",
        "description": (
            "Fixed-salary Norwegian payroll (`lønn`): employees, employments, 2026 Skattekort, "
            "AGA zones, holiday pay (`feriepenger`), OTP, payslip PDFs, and immutable `LONN` "
            "vouchers."
        ),
    },
    {
        "name": "amelding",
        "description": (
            "Monthly A-melding (`A02`/`A03`/`A07`) preview, Altinn 3 submission, KID payment "
            "details, ledger reconciliation, and annual Sammenstillingsoppgave PDFs."
        ),
    },
    {
        "name": "mva",
        "description": (
            "Norwegian VAT returns (`MVA-melding`), period settings, Skatteetaten validation, "
            "Altinn 3 filing, VAT adjustments, and settlement booking."
        ),
    },
    {
        "name": "arsoppgjor",
        "description": (
            "Opening balances (`inngående balanse`), financial year-end closing "
            "(`årsavslutning`), reopening, and dissolved-company wind-up."
        ),
    },
    {
        "name": "anlegg",
        "description": (
            "Fixed asset register (`anleggsregister`), Norwegian declining-balance tax "
            "depreciation (`saldoavskrivning`), accounting depreciation, and temporary tax "
            "differences."
        ),
    },
    {
        "name": "laan",
        "description": (
            "Loan register with exact Decimal amortization schedules "
            "(`annuitet`/`serie`/`avdragsfritt`) and AS dividend resolutions & payouts (`utbytte`)."
        ),
    },
    {
        "name": "verdipapirer",
        "description": (
            "Owned securities (`verdipapirer`) under fritaksmetoden (skatteloven § 2-38) and "
            "annual tax-wealth (`formue`) valuations."
        ),
    },
    {
        "name": "aksjonaer",
        "description": (
            "AS shareholder register (`aksjeeierbok`) and Aksjonærregisteroppgaven (RF-1086) "
            "prefill, events, and Altinn 3 submission."
        ),
    },
    {
        "name": "aarsregnskap",
        "description": (
            "AS annual accounts (`årsregnskap`, RR-0002), comparative figures, mandatory "
            "small-company notes, board/AGM minutes PDFs, and Regnskapsregisteret filing."
        ),
    },
    {
        "name": "skattemelding",
        "description": (
            "Corporate (AS) and sole-proprietor (ENK) tax returns (`skattemelding` & "
            "`næringsspesifikasjon`), Skatteetaten validation, attachments, and Altinn filing."
        ),
    },
    {
        "name": "skatt",
        "description": (
            "ID-porten login status and Altinn authorized parties / bookkeeper client list. "
            "Browser sessions only."
        ),
    },
    {
        "name": "altinn",
        "description": (
            "Altinn 3 System User (`systembruker`) setup and approval status for automated "
            "machine-to-machine filings."
        ),
    },
    {
        "name": "frister",
        "description": (
            "Statutory Skatteetaten & Brønnøysund deadlines (`frister`), live Skatteetaten "
            "Frister API dates, and iCal subscription feeds."
        ),
    },
    {
        "name": "meldinger",
        "description": (
            "Altinn Dialogporten inbox messages/receipts and live open tax claims, payments, "
            "and refunds with Skatteetaten."
        ),
    },
    {
        "name": "landbruk",
        "description": (
            "Norwegian agriculture add-on (`landbruk`): farm VAT rates, NIBIO accounts, "
            "Tine/Nortura settlements, livestock/feed counts, and ENK farm tax cards."
        ),
    },
    # Built-in AI & Helpers
    {
        "name": "ki",
        "description": (
            "Myntos built-in AI (`KI`): quota & plan status, KI chat threads with streaming "
            "SSE, document OCR, and per-company custom OpenAI-compatible AI backend settings."
        ),
    },
    {
        "name": "kontohjelp",
        "description": (
            "Public and company-aware «Hvilken konto?» NS 4102 advisor and Norwegian "
            "accounting glossary (`Regnskapsordbok`)."
        ),
    },
    {
        "name": "tilbakemelding",
        "description": (
            "Anonymous public bug reports and feature requests, usable by both people and "
            "AI agents with no credentials."
        ),
    },
    {
        "name": "betalinger",
        "description": (
            "ISO 20022 `pain.001`/`pain.002` payment batches (`remittering`), Nets OCR Giro and "
            "`camt.054` incoming KID matching, bank-to-GL account reconciliation, many-to-one "
            "voucher splits, and Open Banking (PSD2) consent status."
        ),
    },
    {
        "name": "utsendelse",
        "description": (
            "Customer share links with read receipts, dedicated EEA outbound document email, "
            "`pakkseddel` PDFs, extra invoice attachments, customer groups for batch draft "
            "mass invoicing, scheduled auto-purring plans, and inkasso export bundles."
        ),
    },
    {
        "name": "vis_dokument",
        "description": (
            "Unauthenticated customer portal endpoints addressed by opaque 256-bit share link "
            "tokens for viewing invoices/quotes, downloading PDFs, and accepting quotes online."
        ),
    },
    {
        "name": "fravaer",
        "description": (
            "Vacation balances (`feriesaldo`), absence requests and approvals (`ferie`, "
            "`egenmelding`, `sykemelding`, `permisjon`), statutory sick-leave follow-ups "
            "(day 16, week 4/7/26/52), 1-click NAV refund drafts, and NAV Inntektsmelding XML/PDF."
        ),
    },
    {
        "name": "hr",
        "description": (
            "HR and personnel (`personalmappe`): post-July-2024 aml. § 14-6 employment contract "
            "PDFs, onboarding/offboarding checklists, certificate expiry tracking, and equipment."
        ),
    },
    {
        "name": "ansattportal",
        "description": (
            "Employee self-service (`Min lønn`): strictly scoped to the signed-in user's own "
            "linked employee profile, masked skattekort status, payslip PDFs, and annual summary."
        ),
    },
    {
        "name": "ansatt-ki",
        "description": (
            "Isolated employee AI assistant (`ansatt.myntos.no` / `timelister.myntos.no`): "
            "private chat threads scoped strictly to the signed-in user's own hours, shifts, "
            "vacation, and payslips, with zero books or colleague visibility."
        ),
    },
    {
        "name": "timelister-meg",
        "description": (
            "Employee & contractor self-service time tracking (`timelister.myntos.no`): "
            "live clock-in/out with pause, weekly hours, timesheet submission, and CSV export."
        ),
    },
    {
        "name": "firmakort",
        "description": (
            "Corporate credit cards (`firmakort`): Eurocard/DNB/Nordea/Pleo/Mynt CSV import, "
            "receipt matching, booking on 2490/1920, and monthly card settlement."
        ),
    },
    {
        "name": "autopost",
        "description": (
            "Opt-in automatic invoice posting (`autopost`) and supplier EHF line-coding rules "
            "with confidence/amount thresholds and full audit logs."
        ),
    },
    {
        "name": "byraa",
        "description": (
            "Accounting bureau workspace (`byrå`): AML/KYC checks (`hvitvaskingskontroll`), "
            "GRFS engagement letter PDFs (`oppdragsavtale`), client checklists, voucher comments, "
            "and company 2FA policy."
        ),
    },
    {
        "name": "oauth-mcp",
        "description": (
            "OAuth 2.1 + PKCE client authorization, Streamable HTTP Remote MCP endpoint "
            "(`/api/v1/mcp`), and developer sandbox companies with seeded demo data."
        ),
    },
    {
        "name": "utvidet",
        "description": (
            "Extended Norwegian tax and migration workflows: customs declarations (codes 81-85), "
            "proportional VAT, MVA-kompensasjon, OSS/VOEC, per-næring/kommune fixed assets, "
            "AS liquidation wizard, standalone SAF-T year-end, fishing 11.11% settlements, "
            "line quantities, and bulk CSV/ZIP migration."
        ),
    },
    {
        "name": "lager",
        "description": (
            "Inventory and purchasing (`lager og innkjøp`): warehouses, FIFO/weighted-average "
            "stock movements, stocktake (`varetelling`), picking lists, and purchase orders (`PO`)."
        ),
    },
    {
        "name": "crm",
        "description": (
            "CRM and sales pipeline (`salgspipeline`): contact persons, deal stages, weighted "
            "value forecasts, and follow-up activities linked to customers and quotes."
        ),
    },
    {
        "name": "vaktplan",
        "description": (
            "Shift scheduling and capacity (`vaktplan og kapasitet`): weekly rosters, shift "
            "publishing, swap requests, and employee project resource allocations."
        ),
    },
    {
        "name": "konsern",
        "description": (
            "Group consolidation (`konsern`), intercompany eliminations, interim balance sheets "
            "(`mellombalanse`), RF-1321 foreign-company NOK/XML schedules, and advanced AS/DA-ANS "
            "tax schedules (konsernbidrag, skattemessig innbetalt kapital, deltakeroppgave)."
        ),
    },
    {
        "name": "forening",
        "description": (
            "Norwegian associations and foundations (`forening og stiftelse`): member register, "
            "batch membership fee invoicing, skatteloven § 6-50 gift reporting CSV/XML, and "
            "Lotteri- og stiftelsestilsynet MVA-kompensasjon."
        ),
    },
    {
        "name": "avtaler",
        "description": (
            "Contracts, leases, and control checklists (`avtaler og HMS`): contract expiry "
            "alerts, commercial/property leases with KPI adjustment & batch invoicing, and "
            "signed HMS/audit checklists."
        ),
    },
    {
        "name": "dokumentarkiv",
        "description": (
            "Company document archive (`dokumentarkiv`): loan agreements, signed contracts, "
            "leases, and other reference papers kept beside the books and optionally filed "
            "under a customer or supplier, a loan, or a contract."
        ),
    },
    {
        "name": "klima",
        "description": (
            "Climate accounting (`klimaregnskap` / ESG): spend-based Scope 1/2/3 CO2e emissions "
            "from NS 4102 accounts, activity overrides, and PDF/CSV reports."
        ),
    },
    {
        "name": "notifications",
        "description": (
            "Push notification preferences, per-company mutes, iOS/Android device token "
            "registration, and test push delivery. Signed-in user session only."
        ),
    },
    {
        "name": "drift",
        "description": (
            "Deployment operator console (`/drift/`): anonymized error aggregates and "
            "feedback triage. Operator key only."
        ),
    },
]

# Logical groupings rendered by ReDoc, Scalar, and the Myntos /api/ explorer.
OPENAPI_TAG_GROUPS: list[dict[str, Any]] = [
    {
        "name": "Start, Auth & Webhooks",
        "tags": [
            "meta",
            "agent",
            "oauth-mcp",
            "godkjenning",
            "integrasjoner",
            "webhooks",
            "auth",
            "account",
            "notifications",
        ],
    },
    {
        "name": "Company & Master Data",
        "tags": [
            "companies",
            "organizations",
            "klienter",
            "byraa",
            "members",
            "enhetsregisteret",
            "kontoplan",
            "dimensjoner",
            "parter",
            "produkter",
            "avtaler",
            "dokumentarkiv",
        ],
    },
    {
        "name": "Daily Bookkeeping",
        "tags": [
            "kontantstrøm",
            "bilag",
            "manuelt-bilag",
            "oppgjør",
            "tilkoblinger",
            "bank",
            "betalinger",
            "firmakort",
            "mottak",
            "autopost",
            "leverandørfaktura",
            "attestering",
            "reise",
        ],
    },
    {
        "name": "Invoicing & Projects",
        "tags": [
            "faktura",
            "e-faktura",
            "utsendelse",
            "vis_dokument",
            "tilbud",
            "timer",
            "lager",
            "crm",
            "periodisering",
        ],
    },
    {
        "name": "Reports, Budgets & Export",
        "tags": [
            "regnskap",
            "analyse",
            "budsjett",
            "likviditet",
            "avstemming",
            "perioder",
            "konsern",
            "forening",
            "klima",
            "saft",
        ],
    },
    {
        "name": "Payroll, Tax & Filings",
        "tags": [
            "lonn",
            "ansattportal",
            "ansatt-ki",
            "timelister-meg",
            "fravaer",
            "hr",
            "vaktplan",
            "amelding",
            "mva",
            "arsoppgjor",
            "anlegg",
            "laan",
            "verdipapirer",
            "aksjonaer",
            "aarsregnskap",
            "skattemelding",
            "utvidet",
            "skatt",
            "altinn",
            "frister",
            "meldinger",
            "landbruk",
        ],
    },
    {
        "name": "Built-in AI & Helpers",
        "tags": ["ki", "kontohjelp", "tilbakemelding", "drift"],
    },
]
