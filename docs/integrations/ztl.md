# Open Banking / PSD2: ZTL Payment V2

Myntos integrates with **ZTL Payment API V2** for Norwegian and Nordic PSD2
Account Information Services (AIS) and Payment Initiation Services (PIS):
company KYC/AML onboarding, BankID consents (90/180 days), real-time balances,
scheduled and on-demand booked transaction sync into `BankStatement` /
`BankStatementLine`, 1-click bank account registration, extended transaction
details, domestic single and basket payments, Norwegian payroll (with automatic
international split), cross-border FX (SPOT and FWD) with progress PDFs and
`/dokumentarkiv/` archiving, embedded direct payments from workflow pages,
`EndToEndId` reconciliation & 1-click booking, signed inbound webhooks,
outbound `bank.*` webhooks, and zero-PII `/drift/` operational metrics.

Code:
- `backend/src/myntos/integrations/ztl/`: async HTTP client, OAuth2 client
  credentials token cache with 401 retry, truthful PSU headers, HMAC-SHA256
  webhook verification, webhook subscription management API, supported banks,
  supported company types, cross-border requirements, entry details, progress
  PDFs, subscription deactivation, and layered error translation.
- `backend/src/myntos/integrations/ztl_service/`: company onboarding, consent
  and per-consent `auto_sync_enabled` control, AIS balance & transaction sync
  (single & all linked accounts), 1-click registration of discovered accounts
  into `CompanyBankAccount`, payment/payroll/FX/workflow initiation
  (supplier invoices, payroll runs, MVA filings, Skatteetaten claims),
  `EndToEndId` matching & 1-click ledger booking (including realized FX
  agio/disagio `8060`/`8160`), progress PDF archiving to `/dokumentarkiv/`,
  company-closure subscription cancellation, and idempotent inbound webhook
  processing.
- `backend/src/myntos/integrations/ztl_sync.py` & `ztl_sync_cli.py`: hourly
  background sweep loop (polling non-final onboardings/payments, consent expiry
  states with outbound `bank.samtykke_utloper` notifications, and unattended
  AIS syncs scheduled at `00:15` and `12:15` Oslo time by default, staying
  safely within PSD2 RTS Art. 36(5) max 4/day and deduplicating superseded
  active consents per physical bank account) plus operator CLI
  (`python -m myntos.integrations.ztl_sync check|on|off|status|test|deliveries|retry|rotate-secret|sweep`).
- `backend/src/myntos/api/v1/open_banking_ztl/` & `bank_payments.py`: REST
  endpoints and `POST /api/v1/webhooks/ztl`.
- `backend/src/myntos/domain/bank/payment_models.py` & migrations
  `20261211_s7a8b9c0d107_open_banking_ztl_v2.py`,
  `20261212_e9a0b1c2d319_psd2_autosync_and_payment_links.py`,
  `20261213_e5a6b7c8d925_psd2_payment_fee_billing.py`,
  `20261213_f6b7c8d9e026_psd2_onboarding_ais_only.py`, and
  `20261213_h8d9e0f1a228_psd2_payment_fee_confirm_pref.py`: `BankOnboarding`,
  `BankConsent`, `BankConnectedAccount`, `BankPaymentInstruction`,
  `BankWebhookEvent`, `BankPaymentFeeAgreement`, `BankPaymentFeeEntry`, and
  `User.hide_psd2_payment_fee_confirm`.
- `backend/src/myntos/domain/identity/closure.py`: best-effort ZTL subscription
  cancellation when a company is closed/deleted so recurring aggregator charges
  stop automatically.
- `backend/src/myntos/domain/webhooks/service.py`: outbound `bank.*` company
  webhook events (`bank.transaksjoner_synkronisert`, `bank.betaling_oppdatert`,
  `bank.samtykke_utloper`).
- `backend/src/myntos/domain/operator/stats.py` & `frontend/src/pages/drift.astro`:
  zero-PII aggregate PSD2 operational metrics (environment, credentials/webhook
  readiness, active/expiring/expired consents, connected accounts, 24h/7d/30d
  payment counts, and inbound webhook health).
- Frontend:
  - `/organisasjon/#bankintegrasjon` (`organisasjon.astro` → `Tilkoblinger` tab
    directly below `Altinn-tilkobling`, via `OrgBankIntegration.astro` +
    `frontend/src/lib/org_bank_integration.ts`): calm two-step onboarding flow  - 
    Step 1 is a single **«Koble til bank»** button (`ais_only: true`, silent API
    registration via `POST /onboarding/registration` + BankID consent at the
    user's bank, grayed out on free tiers), and Step 2 is a quiet upgrade strip
    (**«Vil du også betale fra Myntos?»** → `ais_only: false`, one-time KYC and
    BankID signing at ZTL) once read-only is active. If a company already has a
    started or cancelled full ZTL onboarding for its org.nr., the UI switches
    directly to **«Start oppsett hos ZTL ↗»** (or **«Åpne signering hos ZTL ↗»**)
    so users never hit a dead AIS-only button. A collapsed-by-default «Avansert»
    panel holds consents & «Automatisk synk», 1-click «Registrer i selskapet»,
    «Synkroniser alle kontoer», fee agreement, domestic/FX/payroll/batch
    payments, «Bokfør betaling», progress PDF download & `/dokumentarkiv/`
    archiving, and «Avslutt bankintegrasjon». Legacy `/betalinger/#bankkobling`
    bookmarks and in-flight callbacks redirect cleanly to
    `/organisasjon/#bankintegrasjon`.
  - `/bank/` (`bank.astro`): «Hent direkte fra bank (PSD2)» card with automatic
    stale-aware statement fetching on page open (`only_if_stale_minutes: 15`,
    guarded by a 15-minute per-company `sessionStorage` cooldown),
    «Synkroniser alle kontoer», extended «Bankdetaljer» modal, and 1-click
    «Bokfør PSD2-betaling» matched by `EndToEndId`.
  - `/faktura/` (`faktura.astro`): «Synkroniser bank» button on the
    «Fakturaer» tab (shown when the company has an active linked PSD2 account
    and `ledger:write`) that syncs all linked accounts and refreshes invoice
    statuses immediately.
  - Embedded workflow payment dialog (`frontend/src/lib/psd2_pay_flow.ts`):
    direct BankID payments from `/innkommende/` («Godkjenn og betal nå» on
    incoming EHF and email invoices booked to account `2400`, plus «Betal i
    banken (PSD2)» on booked bills), `/leverandorfaktura/` (single &
    multi-select), `/lonn/` (posted payroll net pay + forskuddstrekk), `/mva/`
    (filed MVA), and `/meldinger/` (open Skatteetaten claims). Only enabled when
    PSD2 PIS is active (`payments_enabled === true` on an eligible plan with at
    least one active connected bank account, never on AIS-only connections).
    Before opening the payment/BankID dialog (and before booking on
    «Godkjenn og betal nå»), a shared native `<dialog>` entry gate enforces two
    checks:
    1. If `fee_agreement_required` and not yet accepted, explains that paying
       through Myntos incurs the `.env`-configured transaction fees and links
       directly to `/organisasjon/#bankgebyr` (which opens the `Tilkoblinger`
       tab, expands `Avansert`, opens only `#bank-fee-panel` while keeping the
       other four accordion sections collapsed, and scrolls straight to it).
    2. Once the fee agreement is accepted (or not required in sandbox), asks for
       explicit confirmation showing `{amount} + {env_fee}` with «Ja»,
       «Avbryt», and an «Ikke vis denne igjen» checkbox persisted on both
       `localStorage` (`myntos_hide_psd2_fee_confirm:<user_id>`) and
       `app_user.hide_psd2_payment_fee_confirm` via
       `PATCH /api/v1/account/preferences` (never bypassing the mandatory
       company fee agreement or BankID SCA).
    Redirect-based BankID approvals initiated from a workflow page set
    `callback_url` back to that exact workflow page (`buildPsd2WorkflowCallbackUrl`,
    preserving query parameters such as `?ehf=2` and restoring same-page hash
    fragments via company-scoped `sessionStorage`) with `bank_flow=approve` and
    `bank_ids=…`. On return, `handlePsd2PaymentReturn()` strips the transient
    callback params, polls ZTL for live status, and opens a confirmation modal
    directly over the workflow page (with live status badge, 1-click «Bokfør
    betaling» when `Completed`, «Prøv BankID på nytt» if `Unsigned`, remaining
    sibling SCA prompt for split payroll/forskuddstrekk, and «Oppdater status»).
  - Live cash & status visibility: `/` dashboard («Bank i sanntid» card),
    `/likviditet/` («Start fra saldoen i banken» starting balance option),
    `/avstemming/` (bank reconciliation status & live-balance delta),
    `/klienter/` (client portfolio PSD2 health badges), and `/organisasjon/`
    (live balances and consent badge per registered company bank account).

---

## Environments & credentials

`ZTL_ENVIRONMENT` selects `sandbox` (default) or `production`. URLs and OAuth2
scopes are pinned per environment and never mixed:

| Setting | Sandbox (`ZTL_ENVIRONMENT=sandbox`) | Production (`ZTL_ENVIRONMENT=production`) |
| --- | --- | --- |
| API base | `https://api.sandbox.ztlpay-test.io` | `https://api.ztlpay.io` |
| Onboarding base | `https://welcome.sandbox.ztlpay-test.io` | `https://welcome.ztlpay.io` |
| OIDC token URL | `https://oidc.sandbox.ztlpay-test.io/v2/connect/token` | `https://oidc.ztlpay.io/v2/connect/token` |
| OAuth2 scope | `api://ac0d1aea-5e3a-463f-9dd1-194898ee5820/.default` | `api://1f115cad-5576-4db9-a7f9-8921c47a86e4/.default` |
| Env vars | `ZTL_TEST_PARTNER_ID`, `ZTL_TEST_CLIENT_ID`, `ZTL_TEST_SECRET`, `ZTL_TEST_SECRET_KEY_ID` | `ZTL_PARTNER_ID`, `ZTL_CLIENT_ID`, `ZTL_CLIENT_SECRET` (legacy alias `ZTL_SECRET`), `ZTL_SECRET_KEY_ID` |

Webhooks are configured separately with `ZTL_WEBHOOK_SIGNING_SECRET` (required
to enable `POST /api/v1/webhooks/ztl`), `ZTL_WEBHOOK_URL`, and optional
`ZTL_WEBHOOK_BEARER_TOKEN`.

---

## Operator CLI & background sweep (`ztl_sync.py`)

`python -m myntos.integrations.ztl_sync` manages ZTL connectivity, webhook
subscriptions, and manual sweeps without ever printing secrets from `.env`:

| Command | Purpose |
| --- | --- |
| `check` | Read-only OAuth2 token probe, supported bank counts (`NO`, `SE`, `DK`), supported Norwegian company types, and active webhook subscriptions |
| `status` | List webhook subscriptions and recent delivery status summaries |
| `on [--url ...] [--bearer-env ...] [--secret-out ...]` | Create or update the ZTL webhook subscription (optionally saving the one-time signing secret to a mode-`0600` file) |
| `off [--id ...] [--url ...]` | Delete a ZTL webhook subscription |
| `test [--id ...] [--url ...]` | Trigger a live `webhook.test` delivery from ZTL |
| `deliveries [--status ...] [--limit ...]` | Inspect recent ZTL webhook delivery attempts and HTTP response codes |
| `retry <delivery_id>` | Queue a manual retry for a failed webhook delivery |
| `rotate-secret [--secret-out ...]` | Rotate the ZTL HMAC signing secret |
| `sweep [--no-ais]` | Run one background sweep pass immediately (onboardings, payments, consents, and optional unattended AIS sync) |

Background sweeps run automatically inside the FastAPI lifespan loop every
`ZTL_SWEEP_INTERVAL_SECONDS` (default `3600`, `0` disables):

- Polls non-final onboardings and non-final payments created within the last
  45 days (backstopping inbound webhooks).
- Refreshes active consents, marks expiring-soon (`utlop_snart`) / expired
  (`utlopt`) states, and dispatches outbound `bank.samtykke_utloper` webhooks
  for previously granted consents (never for uncompleted `venter` BankID
  attempts that time out to `EXPIRED`).
- Runs unattended AIS transaction syncs (`psu=None`) only for consents where
  `auto_sync_enabled=True`, capped at `ZTL_AUTO_SYNC_MAX_PER_DAY` (default `2`
  per Oslo calendar day per connected account; keeping `entries` + `balances`
  safely inside PSD2 RTS Art. 36(5)'s 4/24h limit) and anchored on Oslo
  wall-clock slots (`ZTL_AUTO_SYNC_TIMES_OSLO`, default `00:15,12:15` so
  midnight `00:00` payments settle before the overnight sync runs, never firing
  in `00:00`–`00:14`), with rolling anti-burst pacing via `last_auto_sync_at`
  and redundant-slot skipping when a manual sync already ran in the same slot.
  Bank-reported daily access limit refusals (`429 open_banking_rate_limited`)
  log at `WARNING` and back off for the next pacing window rather than retrying
  hourly.

---

## Paid-tier gating & pay-per-payment fee billing in production

Because ZTL bills per onboarded company and per executed payment in production,
`ext.open_banking_plan_policy` gates live PSD2 access strictly to active paid
subscriptions (highest-priority loaded plugin wins, matching `ext.brand()`):

- `ZTL_REQUIRE_PAID_PLAN` defaults to **`true` in `production`** and **`false`
  in `sandbox`** when unset, so sandbox testing works on every account while
  production requires an active paid plan (excluding free tiers and free trials
  `TRIALING` / `TRIAL_CANCELING`).
- Standalone / self-hosted Myntos defaults `open_banking_plan_policy()` to
  `allowed=True` so operators using their own ZTL credentials can connect
  freely.
- When blocked, live ZTL endpoints return `403 open_banking_plan_required` while
  revoking consents, deactivating ZTL subscriptions, downloading payment proofs,
  reading status/fee schedules, and using manual `camt.053`, Nets OCR/`camt.054`,
  and `pain.001`/`pain.002` remain accessible (`0 kr` forever on all plans).
- **Per-transaction fees (`Decimal`, NOK excl. VAT, +25% Norwegian MVA on the
  monthly section 5-1 invoice, configured explicitly in `.env` and never
  hardcoded in the payment UI or error responses):**
  - Domestic / normal payment (`domestic`): `ZTL_DOMESTIC_PAYMENT_FEE_NOK`
    (set to `2.50` in `.env`, default `2.50`)
  - Domestic salary transaction (`payroll`, counted per `Completed` employee
    transaction inside a payroll): `ZTL_PAYROLL_PAYMENT_FEE_NOK` (set to `5.00`
    in `.env`, default `5.00`)
  - International payment (`cross_border`): `ZTL_INTERNATIONAL_PAYMENT_FEE_NOK`
    (set to `0.00` in `.env`, default `0.00`)
  - Monthly invoicing threshold: `ZTL_FEE_BILLING_THRESHOLD_NOK` (set to
    `100.00` in `.env`, default `100.00` NOK excl. VAT). Unbilled closed-month
    entries roll over month to month until reaching the threshold, then are
    invoiced monthly via the billing engine (local `KI_BILLING_COMPANY_ID` or
    remote `KI_BILLING_REMOTE_*`).
  - Frontend payment dialogs and `/organisasjon/#bankintegrasjon` read live fee
    rates from `GET .../betalinger/bankkobling/gebyr` rather than hardcoding
    numbers in UI strings.
  - **Explicit billing consent:** `ZTL_REQUIRE_FEE_AGREEMENT` defaults to
    `ZTL_REQUIRE_PAID_PLAN` (`true` in production, `false` in sandbox). Before
    initiating or approving outgoing payments or refreshing FX quotes, an owner
    with `billing:manage` must accept `POST .../betalinger/bankkobling/gebyravtale`
    (strictly human-only, recording timestamp, user ID, terms version
    `psd2-fees-2026-12`, and price/threshold snapshots). Unaccepted companies
    receive `403 open_banking_fee_agreement_required`.
  - **Idempotent fee recording:** `record_completed_payment_fees()` runs on both
    inbound ZTL webhooks and status polling, keyed uniquely by
    `(company_id, transaction_ref)`. Cancelled, rejected, failed, unsigned, or
    in-progress payments never incur fees.

---

## Security & privacy invariants

1. **Human-only money movement (CLAUDE.md rule 5):** company onboarding,
   international FX enablement, accepting or revoking the PSD2 payment fee
   billing agreement (`POST .../betalinger/bankkobling/gebyravtale`), ZTL
   subscription deactivation, consent revocation, 1-click bank account
   registration, and initiating, approving, refreshing FX quotes on, or
   cancelling live PSD2 payments/payroll/workflow payments are closed to API
   keys (`403 not_for_agent_keys`). Only read endpoints, consent initiation
   (gated behind `key_send` human approval), booked AIS sync (`key_post`), and
   booking a completed payment (`key_post`) are exposed to agent keys.
2. **Truthful PSU headers:** `X-PSU-IP-Address` and `X-PSU-User-Agent` are
   forwarded from the live human request (respecting trusted proxy headers) and
   omitted (`psu=None`) for background/automated calls, never spoofed with a
   hardcoded IP.
3. **No PII in logs or stored signer lists:** onboarding signers keep only
   `name`, `role`, `status`, and `signed_at`; national identity numbers
   (`personalNumber`) are never persisted or returned. Secrets, OAuth tokens,
   and bank account numbers are never logged.
4. **Webhook HMAC verification:** `POST /api/v1/webhooks/ztl` computes
   `HMAC-SHA256(signing_secret.encode("utf-8"), f"{timestamp}.{raw_body}")`
   (raw UTF-8 secret bytes, never Base64-decoded), verifies
   `X-ZTL-Webhook-Signature: v1={hex}` in constant time, rejects stale
   timestamps (> 5 minutes), checks optional `Authorization: Bearer ...`,
   deduplicates by `event_id` in `bank_webhook_event`, and ignores out-of-order
   events whose `occurredAt` precedes `last_event_at`.
5. **Company closure hygiene:** closing/deleting a company triggers best-effort
   ZTL subscription deactivation (`deactivate_company_subscription`) and revokes
   local consents so closed companies do not incur recurring aggregator fees.

---

## Domain rules covered (ZTL V2 Acceptance Test Scripts #1–35 + workflows)

- **Onboarding (#1–3):** start via `POST /onboarding` (`409 COMPANY_ALREADY_EXISTS`
  reconciles cleanly to `Accepted`), resume always requests a fresh
  browser-bound URL, cancel resets to `Rejected` for restart, international
  FX enablement requests cross-border activation separately, and
  `GET .../selskapsformer` checks company-type eligibility against ZTL's live
  supported list.
- **Consent & AIS (#4–8):** supports bank branches (e.g. Danske Bank `EBANKING`
  / `DISTRICT`), bank user IDs, `BUSINESS`/`PRIVATE` usage, QR or redirect SCA,
  per-consent `auto_sync_enabled`, auto-discovery of bank-assigned
  `external_account_id`s (never derived from BBAN/IBAN), 1-click registration
  into `CompanyBankAccount`, and automatic initial AIS sync immediately when a
  consent becomes `VALID` (or when a discovered account is registered in the
  company). Consent expiry health (`open_banking.evaluate_company_consents`)
  excludes never-granted `AWAITING_AUTHORIZATION` → `EXPIRED` timeouts from
  renewal warnings and suppresses stale reminders on expired or expiring-soon
  consents once a newer active consent covers the same bank/branch/usage scope
  and all previously discovered accounts (while still warning if a different
  bank or uncovered account lost consent). Booked transactions sync into
  `BankStatementFile`, `BankStatement`, and `BankStatementLine` through
  `camt.dedup_keys` and `domain/bank/service/dedup.plan_bank_lines` (preventing
  duplicates across PSD2/`camt.053`/CSV in any order, rotating/changing bank
  `transactionId` / `enc!!` tokens, `None` → ID transitions, `fp:` metadata
  enrichment or `/entries/extended` → `/entries` fallbacks, ±2-day strong
  KID/`EndToEndId` settlement shifts, and intra-response duplicate
  `EndToEndId` rows, while automatically self-healing pre-existing excess
  unmatched duplicate lines on re-sync without ever altering reconciled lines
  or archived files) with Norges Bank FX conversion for non-NOK accounts, plus
  on-demand extended entry details («Bankdetaljer»). Both
  `sync_all_company_accounts` and unattended `_sweep_ais_accounts` select only
  the newest/strongest active connected account per physical
  `CompanyBankAccount` when overlapping consents exist, avoiding double PSD2
  quota usage and consent-scoped ID churn.
  `BankStatementLine.bank_reference` is stored as `TEXT` (migration
  `o5e6f7a8b935`) because SpareBank 1 / ZTL encrypted `enc!!` transaction IDs
  exceed 128 characters and fail live `/entries/{transactionId}/details` calls
  with HTTP 400 if truncated; `dedup_key` keeps its 160-character slice for
  backward-compatible idempotency, while legacy 128-character truncated rows
  self-heal both on re-sync and on demand from their archived `ztl-v2` JSON
  snapshot.
  During AIS sync, `bank_service.auto_settle_exact_kid_matches()` automatically
  settles unambiguous NOK bank lines matching a single open NOK customer invoice
  (`1500`) or supplier invoice (`2400`) on both KID (structured `kid`, or exact
  >=5-digit standalone KID in remittance when the bank omitted structured `kid`)
  and exact remaining Decimal amount, provided there is no competing unmatched
  bank voucher, no prior reversed settlement on that invoice, and the period/year
  is open (`auto_settled_invoices_count`,
  `auto_settled_supplier_invoices_count`).
- **Domestic payments & baskets (#9–23):** individual `POST /api/v2/payments`
  plus combined `POST /api/v2/payments/approve` (replacing deprecated `/bulk`
  endpoints), honoring `maxBasketSize`, isolating partial basket failures,
  supporting retry after BankID abort, 4-eyes `PartlySigned` second approval,
  ERP cancellation (including `AUTHORIZATION_REQUIRED` SCA), and polling
  nettbank cancellations.
- **Payroll (#24–28):** Oslo-time (`Europe/Oslo`) same-day 11:00 cutoff (~15:30
  execution same day, 09:30–10:00 next business day), automatic split of
  non-NO / non-NOK recipients into separate `cross_border` instructions
  (`requires_separate_sca=True`, cannot be combined in one BankID SCA with
  domestic payroll), optional separate forskuddstrekk transfer to Skatteetaten
  (`7694.05.24802`), and available-balance warning.
- **International / FX (#29–35):** weekend market closure guard (Friday 23:00
  to Monday 08:00 Oslo time), Friday 16:00–23:00 next-banking-day notice,
  binding FX terms confirmation before approval, live `quote_expires_at`
  countdown and `oppdater-kurs` refresh, mixed SPOT + FWD + domestic baskets,
  explicit cancellation-fee confirmation before cancelling a `FWD` contract,
  and downloadable/archivable payment progress PDFs (archived directly into
  `/dokumentarkiv/`).
- **Workflow payments, reconciliation & 1-click booking:** embedded payment
  initiation from `/leverandorfaktura/` (single & multi-select), `/lonn/`,
  `/mva/`, and `/meldinger/` stores typed links (`supplier_invoice_id`,
  `payroll_run_id`, `mva_filing_id`) plus `EndToEndId` on
  `BankPaymentInstruction`. When a domestic supplier-invoice payment is rejected
  by ZTL specifically because the recipient account lacks a Nets OCR agreement
  (`INVALID_OCR` with `"No valid OCR agreement was found"`, or
  `OCR_NOT_SUPPORTED`), Myntos retries creation automatically with the invoice
  number as a plain payment message (`type: "message"`) and surfaces an amber
  warning before BankID signing (never applied to MVA filings, tax claims, or
  generic wrong-KID rejections). Generic KID/OCR rejections return HTTP 422
  `open_banking_ocr_not_supported` and open an inline message-override recovery
  step in `psd2_pay_flow.ts`; callers can also pass `messages` or
  `use_message_instead_of_kid` on
  `POST .../betalinger/bankkobling/leverandorfakturaer` (and `use_message` /
  `remittance_info` on `pain.001` batches). When AIS sync imports the settled
  movement, Myntos matches it by `EndToEndId` and offers 1-click booking
  («Bokfør betaling» / «Bokfør PSD2-betaling»), automatically computing
  realized FX agio/disagio (`8060`/`8160`) from ZTL's settled NOK
  `cost_amount`.

---

## Known ZTL API boundaries (honest notes)

- **Agent key PSD2 approval gate (`x-myntos-key-psd2`):** External AI agent
  keys cannot read or sync company PSD2 bank details directly by default
  (`AgentKey.psd2_read_allowed = False`). All company-specific PSD2 routes under
  `/betalinger/bankkobling/...`, bank-statement listings containing `ztl-v2`
  synced statements, and liquidity calls with `bruk_banksaldo=true` hold on
  `/godkjenning/` (`202 approval_pending`, `is_psd2=True`), while indirect
  reports (`kontoavstemming`, `likviditet`, `avstemming`) strip PSD2 fields
  until approved. Approving on `/godkjenning/` always displays the external-AI
  data-training warning (unlinked from the Invite AI "don't show again"
  preference), with an optional two-step «Godkjenn og tillat fremover» opt-in
  that can be revoked anytime via `PUT .../agent-keys/{key_id}/psd2`
  («Slå av banktilgang»).
- **Verification of Payee (VoP):** ZTL's Verification of Payee endpoint is
  listed as "coming soon" in ZTL Payment V2 and is therefore not yet active in
  Myntos. Norwegian domestic account numbers continue to be validated with
  mod-11 checksums and KID references with MOD10/MOD11 before initiation.
- **AIS-only onboarding (`POST /onboarding/registration`, migration `f6b7c8d9e026`):**
  Always used as Step 1 on `/organisasjon/#bankintegrasjon` via **«Koble til
  bank»** (`ais_only: true`). Registers the company via
  `POST /onboarding/registration` for real-time balances and AIS statement sync
  without sending the user to ZTL's external KYC portal, persists
  `BankOnboarding.ais_only = True`, and blocks outgoing PIS payments/payroll and
  international-payment enablement with `409 open_banking_onboarding_required`
  until the optional Step 2 upgrade (`ais_only: false`) reaches `Accepted`.
  Verified in ZTL Sandbox: going `AIS-only` → `Full` works cleanly, preserves
  `active_subscription=True` and existing bank consents/accounts even if the
  upgrade is cancelled midway, and allows retrying `POST /onboarding` later. By
  contrast, **once `POST /onboarding` has been initiated first for an
  organisation number, ZTL retains that company record in `welcome.ztlpay.io`
  even after `POST /onboarding/{id}/cancel` (`Rejected`)** and permanently
  responds to `POST /onboarding/registration` with HTTP 400 `{"message":
  "Company already exists"}` (while `api.ztlpay.io` still reports `Company not
  found`). Making AIS-only Step 1 prevents new customers from ever hitting that
  one-way lock; for any org.nr. that already started/cancelled full ZTL
  onboarding (locally or externally via a `409 open_banking_conflict`), Myntos
  automatically falls back to **«Start oppsett hos ZTL ↗»**, and never cancels
  an active full onboarding silently.

---

## Sandbox test data & gitignore hygiene

ZTL sandbox test data, acceptance scripts, and run reports must stay strictly
outside version control. `myntos/.gitignore` ignores `/ztl_test_data/`,
`*ztl*acceptance*`, `*ZTL*Acceptance*`, `*ztl*credentials*`, and
`*ztl*secret*`. Reserved Norwegian sandbox organization numbers (`111111111`
Accepted, `222222222` ManualHandling, `333333333` Rejected) and mock banks
(`DNBANOKK`, `NDEANOKK`, `ZTLXDKXX`) are only used in sandbox mode.
