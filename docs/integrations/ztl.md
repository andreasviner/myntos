# Open Banking / PSD2: ZTL Payment V2

Myntos integrates with **ZTL Payment API V2** for Norwegian and Nordic PSD2
Account Information Services (AIS) and Payment Initiation Services (PIS):
company KYC/AML onboarding, BankID consents (90/180 days), real-time balances,
booked transaction sync into `BankStatement` / `BankStatementLine`, domestic
single and basket payments, Norwegian payroll (with automatic international
split), cross-border FX (SPOT and FWD), and signed inbound webhooks.

Code:
- `backend/src/myntos/integrations/ztl.py`: async HTTP client, OAuth2 client
  credentials token cache with 401 retry, truthful PSU headers, HMAC-SHA256
  webhook verification, layered error translation.
- `backend/src/myntos/integrations/ztl_service.py`: company onboarding, consent,
  AIS balance & transaction sync, payment/payroll/FX orchestration, and
  idempotent webhook processor.
- `backend/src/myntos/api/v1/open_banking_ztl.py` & `bank_payments.py`: REST
  endpoints and `POST /api/v1/webhooks/ztl`.
- `backend/src/myntos/domain/bank/payment_models.py` & migration
  `20261211_s7a8b9c0d107_open_banking_ztl_v2.py`: `BankOnboarding`,
  `BankConsent`, `BankConnectedAccount`, `BankPaymentInstruction`,
  `BankWebhookEvent`.
- Frontend: `/betalinger/#bankkobling` (`betalinger.astro`) and quick AIS sync
  on `/bank/` (`bank.astro`).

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
| Env vars | `ZTL_TEST_PARTNER_ID`, `ZTL_TEST_CLIENT_ID`, `ZTL_TEST_SECRET`, `ZTL_TEST_SECRET_KEY_ID` | `ZTL_PARTNER_ID`, `ZTL_CLIENT_ID`, `ZTL_SECRET`, `ZTL_SECRET_KEY_ID` |

Webhooks are configured separately with `ZTL_WEBHOOK_SIGNING_SECRET` (required
to enable `POST /api/v1/webhooks/ztl`) and optional `ZTL_WEBHOOK_BEARER_TOKEN`.

---

## Paid-tier gating in production

Because ZTL bills per onboarded company in production, `ext.open_banking_plan_policy`
allows deployment plugins to gate live PSD2 access by subscription tier:

- `ZTL_REQUIRE_PAID_PLAN` defaults to **`true` in `production`** and **`false`
  in `sandbox`** when unset, so sandbox testing works on every account while
  production protects paid-tier onboarding.
- Standalone / self-hosted Myntos defaults `open_banking_plan_policy()` to
  `allowed=True`.
- When blocked, ZTL write/sync/payment endpoints return `403
  open_banking_plan_required` while manual `camt.053`, OCR/`camt.054`, and
  `pain.001` remain available to all plans.

---

## Security & privacy invariants

1. **Human-only money movement (CLAUDE.md rule 5):** company onboarding,
   international FX enablement, consent revocation, and initiating, approving,
   refreshing FX quotes on, or cancelling live PSD2 payments/payroll are closed
   to API keys (`403 not_for_agent_keys`). Only read endpoints, consent
   initiation (gated behind `key_send` human approval), and booked AIS sync
   (`key_post`) are exposed to agent keys.
2. **Truthful PSU headers:** `X-PSU-IP-Address` and `X-PSU-User-Agent` are
   forwarded from the live human request (respecting trusted proxy headers) and
   omitted for background/automated calls, never spoofed with a hardcoded IP.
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

---

## Domain rules covered (ZTL V2 Acceptance Test Scripts #1–35)

- **Onboarding (#1–3):** start via `POST /onboarding` (`409 COMPANY_ALREADY_EXISTS`
  reconciles cleanly to `Accepted`), resume always requests a fresh
  browser-bound URL, cancel resets to `Rejected` for restart, and international
  FX enablement requests cross-border activation separately.
- **Consent & AIS (#4–8):** supports bank branches (e.g. Danske Bank `EBANKING`
  / `DISTRICT`), bank user IDs, `BUSINESS`/`PRIVATE` usage, QR or redirect SCA,
  and auto-discovers bank-assigned `external_account_id`s (never derived from
  BBAN/IBAN). Booked transactions sync into `BankStatementFile`,
  `BankStatement`, and `BankStatementLine` through `camt.dedup_keys` (so PSD2
  and manual `camt.053` imports never duplicate each other) with Norges Bank FX
  conversion for non-NOK accounts.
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
  domestic payroll), and available-balance warning.
- **International / FX (#29–35):** weekend market closure guard (Friday 23:00
  to Monday 08:00 Oslo time), Friday 16:00–23:00 next-banking-day notice,
  binding FX terms confirmation before approval, live `quote_expires_at`
  countdown and `oppdater-kurs` refresh, mixed SPOT + FWD + domestic baskets,
  and explicit cancellation-fee confirmation before cancelling a `FWD` contract.

---

## Sandbox test data & gitignore hygiene

ZTL sandbox test data, acceptance scripts, and run reports must stay strictly
outside version control. `myntos/.gitignore` ignores `/ztl_test_data/`,
`*ztl*acceptance*`, `*ZTL*Acceptance*`, `*ztl*credentials*`, and
`*ztl*secret*`. Reserved Norwegian sandbox organization numbers (`111111111`
Accepted, `222222222` ManualHandling, `333333333` Rejected) and mock banks
(`DNBANOKK`, `NDEANOKK`, `ZTLXDKXX`) are only used in sandbox mode.
