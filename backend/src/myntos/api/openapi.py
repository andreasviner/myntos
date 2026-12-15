"""OpenAPI 3.1 schema craftsmanship: operationIds, tags, security schemes, and errors.

``/api/v1/openapi.json`` is the contract developers, SDK generators, and AI agents
build against (docs/agents-and-api.md rule 11). FastAPI's defaults leave out
``securitySchemes``, top-level tag descriptions, standard error envelopes, and
``202 approval_pending`` responses, and generate 80-character ``operationId``
strings that turn generated clients into noise.

This module enriches the generated schema in one place without duplicating
annotations across 545 routes:

- :func:`generate_operation_id` assigns short, deterministic, collision-free
  ``<tag>_<function>`` ids (ASCII-normalised for code generators).
- :data:`OPENAPI_TAGS` and :data:`OPENAPI_TAG_GROUPS` give every tag a concise
  English description (naming the bokmål domain word) and group the 56 tags into
  seven intuitive areas for explorers and docs.
- :func:`install_custom_openapi` adds ``components.securitySchemes``
  (``AgentBearer``, ``IntegrationKey``, ``SessionCookie``, ``OperatorBearer``),
  ``ErrorResponse``, ``ApprovalPendingResponse``, shared response headers
  (``X-Request-Id``, ``X-RateLimit-*``, ``Idempotency-Replayed``), and accurate
  per-operation ``security`` and standard error/approval responses derived
  directly from each route's ``x-myntos-*`` metadata.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute

from myntos.api.deps import (
    INTEGRATION_EXTENSION,
    KEY_PREVIEW_EXTENSION,
    KEY_PSD2_EXTENSION,
    KEY_SCOPE_EXTENSION,
)

# Paths where caching an idempotent replay would risk storing one-time secrets
# or login tokens; kept in sync with ``myntos.auth.idempotency``.
_NO_IDEMPOTENCY_PREFIXES = (
    "/api/v1/auth/",
    "/api/v1/agent/token",
    "/api/v1/agent/revoke",
    "/api/v1/account/totp",
    "/api/v1/account/passkeys",
    "/api/v1/oauth/",
    "/api/v1/mcp",
    "/api/v1/drift/",
    "/api/v1/klientfeil",
    "/api/v1/webhooks/",
)

_HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete"})


def _ascii_slug(tag: str) -> str:
    return (
        tag.lower()
        .replace("ø", "o")
        .replace("æ", "ae")
        .replace("å", "a")
        .replace("-", "_")
        .replace(" ", "_")
    )


def generate_operation_id(route: APIRoute) -> str:
    """Short, deterministic, SDK-friendly operationId: ``<tag>_<handler>``.

    FastAPI's built-in generator appends the entire path template and HTTP method
    to every handler name, yielding 90-character method names in OpenAPI clients.
    Combining the primary tag slug and handler name stays readable and collision-free
    across the whole v1 surface (guarded by ``tests/test_api_dx.py``).
    """
    tag = _ascii_slug(str(route.tags[0])) if route.tags else "api"
    name = route.endpoint.__name__
    if name.startswith(f"{tag}_"):
        return name
    return f"{tag}_{name}"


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

_SECURITY_SCHEMES: dict[str, Any] = {
    "AgentBearer": {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "myntos_at_...",
        "description": (
            "Short-lived (15 min) access token for AI agents and developer programs. "
            "Exchange a one-time connection key (`myntos_ck_...`) or rotating refresh token "
            "(`myntos_rt_...`) at `POST /api/v1/agent/token`. Scoped to one company and "
            "governed by `x-myntos-key-scope` (`read`, `write`, `post`)."
        ),
    },
    "IntegrationKey": {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "myntos_ik_...",
        "description": (
            "Static, IP-bound server key created by a company owner under "
            "Organisasjon -> Integrasjoner. Calls operations carrying "
            "`x-myntos-integration: faktura` directly with no approval step."
        ),
    },
    "SessionCookie": {
        "type": "apiKey",
        "in": "cookie",
        "name": "myntos_session",
        "description": (
            "HttpOnly browser session cookie set by `POST /api/v1/auth/login` or OIDC callback. "
            "State-changing cookie requests require a trusted `Origin` header. Browser session "
            "tokens may also be sent as `Authorization: Bearer <session_token>`."
        ),
    },
    "OperatorBearer": {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "operator_key",
        "description": (
            "Deployment-level operator bearer secret (`OPERATOR_KEY_SHA256`) used exclusively "
            "for `/api/v1/drift/*` routes."
        ),
    },
}

_SHARED_SCHEMAS: dict[str, Any] = {
    "ErrorResponse": {
        "title": "ErrorResponse",
        "type": "object",
        "required": ["detail", "code"],
        "properties": {
            "detail": {
                "type": "string",
                "description": "Human-readable explanation in Norwegian bokmål.",
            },
            "code": {
                "type": "string",
                "description": (
                    "Stable machine-readable snake_case error code to branch on. "
                    "Full live catalog at `GET /api/v1/meta/errors`."
                ),
            },
            "request_id": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "Correlation ID mirroring `X-Request-Id` on unhandled 500 errors.",
            },
        },
        "example": {
            "detail": "finner ikke selskapet",
            "code": "company_not_found",
        },
    },
    "ApprovalPendingResponse": {
        "title": "ApprovalPendingResponse",
        "type": "object",
        "required": ["code", "detail", "approval_id", "status", "expires_at", "url"],
        "properties": {
            "code": {
                "type": "string",
                "enum": ["approval_pending"],
                "description": (
                    "Always `approval_pending` when a key request is held for human yes/no."
                ),
            },
            "detail": {"type": "string"},
            "approval_id": {
                "type": "integer",
                "description": (
                    "Poll `GET /api/v1/companies/{company_id}/godkjenninger/{approval_id}`."
                ),
            },
            "status": {"type": "string", "enum": ["pending"]},
            "expires_at": {"type": "string", "format": "date-time"},
            "url": {
                "type": "string",
                "format": "uri",
                "description": "Direct Myntos web URL where the key's person approves or declines.",
            },
        },
        "example": {
            "code": "approval_pending",
            "detail": (
                "Dette er ikke gjort ennå. Det venter på at personen godkjenner det under "
                "Godkjenning i Myntos. Ikke send det på nytt; spør etter status på adressen i "
                "Location."
            ),
            "approval_id": 42,
            "status": "pending",
            "expires_at": "2026-12-13T12:00:00+00:00",
            "url": "https://myntos.no/godkjenning/#godkjenning-42",
        },
    },
}

_SHARED_HEADERS: dict[str, Any] = {
    "X-Request-Id": {
        "description": (
            "Unique request correlation ID (echoes a valid client-supplied "
            "`X-Request-Id` or generates `req_<hex>`)."
        ),
        "schema": {"type": "string"},
    },
    "X-RateLimit-Limit": {
        "description": (
            "Maximum requests per rolling minute for the API or integration key (default 120)."
        ),
        "schema": {"type": "integer"},
    },
    "X-RateLimit-Remaining": {
        "description": "Remaining requests in the current 60-second window for this key.",
        "schema": {"type": "integer"},
    },
    "X-RateLimit-Reset": {
        "description": "Seconds until the oldest request in the rolling window expires.",
        "schema": {"type": "integer"},
    },
    "Idempotency-Replayed": {
        "description": (
            "Set to `true` when this response was safely replayed from a previous request "
            "with the same `Idempotency-Key`."
        ),
        "schema": {"type": "string", "enum": ["true"]},
    },
}

_SHARED_PARAMETERS: dict[str, Any] = {
    "IdempotencyKey": {
        "name": "Idempotency-Key",
        "in": "header",
        "required": False,
        "description": (
            "Optional client-generated unique key (1-128 printable ASCII chars, e.g. a UUIDv4) "
            "making `POST`/`PUT`/`PATCH` retries safe for 24 hours. Identical retries replay "
            "the original 2xx response with `Idempotency-Replayed: true`; reusing a key with "
            "a different request body answers 409 `idempotency_conflict`."
        ),
        "schema": {"type": "string", "minLength": 1, "maxLength": 128},
    },
    "MyntosNote": {
        "name": "Myntos-Note",
        "in": "header",
        "required": False,
        "description": (
            "Optional one-sentence human-readable explanation shown on `/godkjenning/` when "
            "an agent key's request waits for approval."
        ),
        "schema": {"type": "string", "maxLength": 400},
    },
}

_PUBLIC_AUTH_PATHS = frozenset(
    {
        "/api/v1/auth/login",
        "/api/v1/auth/login/totp",
        "/api/v1/auth/register",
        "/api/v1/auth/providers",
        "/api/v1/auth/password/forgot",
        "/api/v1/auth/password/reset",
        "/api/v1/auth/email/release",
        "/api/v1/auth/email/verify",
        "/api/v1/auth/invitations/lookup",
        "/api/v1/auth/invitations/accept",
        "/api/v1/auth/provider-signup",
        "/api/v1/auth/provider-signup/lookup",
        "/api/v1/auth/switch-to-email/confirm",
        "/api/v1/auth/{provider}/start",
        "/api/v1/auth/{provider}/callback",
        "/api/v1/auth/apple/callback",
        "/api/v1/auth/mobile/exchange",
        "/api/v1/auth/apple/native",
        "/api/v1/webhooks/inbound-email",
        "/api/v1/webhooks/mollie",
        "/api/v1/webhooks/ademico",
        "/api/v1/frister/kalender/{token}.ics",
        "/api/v1/vis-dokument/{token}",
        "/api/v1/vis-dokument/{token}/pdf",
        "/api/v1/vis-dokument/{token}/vedlegg/{attachment_id}",
        "/api/v1/vis-dokument/{token}/svar",
        "/api/v1/auth/passkeys/login/begin",
        "/api/v1/auth/passkeys/login/finish",
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/api/v1/mcp",
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-authorization-server/api/v1/mcp",
        "/authorize",
        "/api/v1/oauth/metadata",
        "/api/v1/oauth/register",
        "/api/v1/oauth/token",
        "/api/v1/klientfeil",
    }
)


def _error_response(
    description: str, *, extra_headers: dict[str, Any] | None = None
) -> dict[str, Any]:
    resp: dict[str, Any] = {
        "description": description,
        "content": {
            "application/json": {
                "schema": {"$ref": "#/components/schemas/ErrorResponse"},
            }
        },
    }
    if extra_headers:
        resp["headers"] = extra_headers
    return resp


def _operation_security(path: str, operation: dict[str, Any]) -> list[dict[str, list[str]]]:
    scope = operation.get(KEY_SCOPE_EXTENSION)
    if scope == "none" or path in _PUBLIC_AUTH_PATHS:
        return []
    if path.startswith("/api/v1/drift/"):
        return [{"OperatorBearer": []}]
    schemes: list[dict[str, list[str]]] = []
    if path != "/api/v1/agent/me":
        schemes.append({"SessionCookie": []})
    if scope in {"read", "write", "post"}:
        schemes.append({"AgentBearer": [str(scope)]})
    integration = operation.get(INTEGRATION_EXTENSION)
    if isinstance(integration, str):
        schemes.append({"IntegrationKey": [integration]})
    return schemes


def _supports_idempotency(method: str, path: str, operation: dict[str, Any]) -> bool:
    if method not in {"post", "put", "patch"}:
        return False
    if operation.get(KEY_SCOPE_EXTENSION) == "none":
        return False
    if path in _PUBLIC_AUTH_PATHS:
        return False
    if any(path.startswith(prefix) for prefix in _NO_IDEMPOTENCY_PREFIXES):
        return False
    # Never advertise idempotency on endpoints that mint one-time secrets.
    return not path.endswith(
        ("/agent-keys", "/integrasjonsnokler", "/webhooks", "/roter", "/kalender")
    )


def install_custom_openapi(app: FastAPI) -> None:
    """Attach the enriched OpenAPI 3.1 generator to ``app``."""

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema

        schema = get_openapi(
            title=app.title,
            version=app.version,
            openapi_version=app.openapi_version,
            description=app.description,
            routes=app.routes,
            tags=OPENAPI_TAGS,
            servers=app.servers,
        )

        from myntos import ext
        from myntos.core.config import get_settings

        brand = ext.brand()
        website = brand.website_url.rstrip("/")
        info = schema.setdefault("info", {})
        info.setdefault(
            "contact",
            {
                "name": brand.legal_entity,
                "url": f"{website}/api/",
                "email": brand.contact_email,
            },
        )
        info.setdefault(
            "license",
            {
                "name": "Elastic License 2.0",
                "url": "https://www.elastic.co/licensing/elastic-license",
            },
        )
        info["x-myntos-developer-portal"] = f"{website}/api/"
        info["x-myntos-llms-txt"] = f"{website}/llms.txt"

        schema["x-tagGroups"] = OPENAPI_TAG_GROUPS

        schemes = {
            k: (
                {**v, "name": get_settings().session_cookie_name}
                if k == "SessionCookie"
                else dict(v)
            )
            for k, v in _SECURITY_SCHEMES.items()
        }
        components = schema.setdefault("components", {})
        components.setdefault("securitySchemes", {}).update(schemes)
        components.setdefault("schemas", {}).update(_SHARED_SCHEMAS)
        components.setdefault("headers", {}).update(_SHARED_HEADERS)
        components.setdefault("parameters", {}).update(_SHARED_PARAMETERS)

        for path, item in schema.get("paths", {}).items():
            for method, operation in item.items():
                if method not in _HTTP_METHODS or not isinstance(operation, dict):
                    continue
                operation["security"] = _operation_security(path, operation)

                responses = operation.setdefault("responses", {})
                scope = operation.get(KEY_SCOPE_EXTENSION)
                is_public = scope == "none" or path in _PUBLIC_AUTH_PATHS
                is_preview = operation.get(KEY_PREVIEW_EXTENSION) is True
                is_psd2 = operation.get(KEY_PSD2_EXTENSION) is True

                if (
                    (scope in {"write", "post"} and not is_preview) or is_psd2
                ) and "202" not in responses:
                    responses["202"] = {
                        "description": (
                            "Held for human approval on `/godkjenning/` (`approval_pending`). "
                            "Returned when an agent key may only ask for this scope, on PSD2 "
                            "bank-data routes until direct PSD2 access is enabled on the key, "
                            "or always for `x-myntos-key-send` routes. Poll the URL in `Location`."
                        ),
                        "headers": {
                            "Location": {
                                "description": "API path to poll approval status.",
                                "schema": {"type": "string"},
                            }
                        },
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/ApprovalPendingResponse"},
                            }
                        },
                    }

                if not is_public:
                    responses.setdefault(
                        "401",
                        _error_response(
                            "Missing, expired, or invalid credentials (`invalid_agent_token`, "
                            "`not_an_access_token`, or unauthenticated)."
                        ),
                    )
                    responses.setdefault(
                        "403",
                        _error_response(
                            "Insufficient role permission, missing key scope (`missing_scope`), "
                            "or route closed to keys (`not_for_agent_keys`)."
                        ),
                    )
                if "{company_id}" in path:
                    responses.setdefault(
                        "404",
                        _error_response(
                            "Company or resource not found "
                            "(same 404 when belonging to another company)."
                        ),
                    )
                if scope in {"read", "write", "post"}:
                    responses.setdefault(
                        "429",
                        _error_response(
                            "Per-key rate limit exceeded (`agent_rate_limited`). "
                            "Wait `Retry-After` seconds.",
                            extra_headers={
                                "Retry-After": {
                                    "description": "Seconds to wait before retrying.",
                                    "schema": {"type": "integer"},
                                },
                                "X-RateLimit-Limit": {
                                    "$ref": "#/components/headers/X-RateLimit-Limit"
                                },
                                "X-RateLimit-Remaining": {
                                    "$ref": "#/components/headers/X-RateLimit-Remaining"
                                },
                                "X-RateLimit-Reset": {
                                    "$ref": "#/components/headers/X-RateLimit-Reset"
                                },
                            },
                        ),
                    )

                # Advertise optional Idempotency-Key & Myntos-Note headers where supported.
                supports_idemp = _supports_idempotency(method, path, operation)
                supports_note = (
                    (scope in {"write", "post"} and not is_preview) or is_psd2
                ) and not is_public
                if supports_idemp or supports_note:
                    params = operation.setdefault("parameters", [])
                    existing_names = {
                        p.get("name") for p in params if isinstance(p, dict) and "name" in p
                    }
                    if supports_idemp and "Idempotency-Key" not in existing_names:
                        params.append({"$ref": "#/components/parameters/IdempotencyKey"})
                    if supports_note and "Myntos-Note" not in existing_names:
                        params.append({"$ref": "#/components/parameters/MyntosNote"})

        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]
