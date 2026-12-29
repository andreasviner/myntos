# Sending and receiving EHF over Peppol (Ademico)

From 1 January 2027 a sale to another bokføringspliktig is documented by an
e-invoice, and an e-invoice is only delivered when it travels over Peppol
(receiving becomes mandatory from 1 January 2030). Myntos writes outgoing EHF
XML and freezes it at issue ([efaktura.md](efaktura.md)); this is how the
frozen file reaches the customer and how supplier EHF invoices arrive in Myntos.

Peppol is not something a program joins on its own: every sender and every
receiver goes through an access point certified by OpenPeppol. This deployment
uses **Ademico Software** (Belgium, EEA), through its Peppol REST API V2
(`https://peppol-api.ademico-software.com` with OAuth2 client credentials from
`https://peppol-oauth2.ademico-software.com/oauth2/token`, scope
`peppol/document`; legacy Basic Auth fallback uses
`https://peppol-api1.ademico-software.com/domibus`). Every V2 request carries
`ADEMICO_TOKEN` in the `X-ADEMICO-ENVIRONMENT-TOKEN` header rather than an
`accessToken` query parameter, which V2 rejects. Chosen on 2026-11-25 in place
of Recommand (which was built 2026-11-01 as send-only), migrated from V1 to V2
on 2026-11-29 (V1 retires 2027-05-29), and switched from Basic Auth to OAuth2
client credentials on 2026-12-01.

Code:
- `backend/src/myntos/integrations/ademico/` (the Ademico REST client)
- `backend/src/myntos/integrations/peppol_smp.py` (direct public OpenPeppol BDXL SML DNS NAPTR + SMP XML lookup for pre-send recipient checks)
- `backend/src/myntos/integrations/peppol_sync.py` (Ademico's webhook and the sweep behind it, for all companies at once: every push read back from Ademico before it is believed; the pull queue drained and Ademico's own document list checked every 30 minutes on aligned UTC `:00`/`:30` ticks; and the `show`/`on`/`off` command that tells Ademico where to push)
- `backend/src/myntos/domain/peppol/` (`models.py`, `service.py`, `errors.py`, `ubl_reader.py`, `incoming_pdf.py`; makes no network calls)
- `backend/src/myntos/api/v1/peppol.py` (registration, receiving opt-in/out, recipient lookup, sending, delivery status, Ademico's webhook, sync, and incoming inbox routes)
- Migrations: `8d7b599c0754` (initial send tables) and `c7e3b91a4f20` (Ademico receiving fields + `peppol_incoming_document`)

Frontend:
- Default-on EHF sending + receiving setup (opt-out, with live public SMP/ELMA conflict pre-check and inline ID-porten confirmation) on `/nytt-selskap/`
- «Sett opp e-faktura (EHF) før første faktura» (default sending + receiving with opt-out), «Utsted og send som EHF», «Send som EHF» and delivery status on `/faktura/`
- «Slå på mottak av e-faktura (EHF)» actionable setup card + «Innkommende e-faktura» inbox and booking page on `/innkommende/`
- Dismissible 2027 EHF readiness banner for existing companies without receiving on `/` (overview)
- «E-faktura» card (sending registration + explicit «Mottak av e-faktura» opt-in/out) on `/organisasjon/`
- Shared labels, setup defaults, resume helpers and copy in `frontend/src/lib/peppol.ts` and `frontend/src/lib/ehf-setup.ts`

Tests: `backend/tests/test_peppol.py`, against an Ademico stand-in modeled directly from live Ademico TEST recordings (2026-11-09 / 2026-11-25).

## Core decisions

### Peppol only, never e-mail

Myntos never asks Ademico to send invoices by e-mail and sends no company
e-mail address or phone number when registering a legal entity. A customer who
cannot receive over Peppol is refused (`recipient_not_on_peppol`) with a
message telling the user to send the PDF themselves.

### The frozen XML, byte for byte

`POST /api/peppol/v2/invoices/ubl-submissions` sends the stored `ehf_xml`
unchanged as `multipart/form-data`. Ademico validates XSD/Schematron and queues
the AS4 delivery. Nothing is regenerated from JSON.

### Default-on sending + receiving in setup (opt-out); required before first business invoice

E-invoicing is the default in Myntos, and ahead of the 1 January 2027 mandatory
B2B e-invoicing law, Myntos guides both new and existing companies to activate
**sending and receiving** by default (with explicit opt-out and automatic live
ELMA/SMP conflict protection):

- **Pre-setup availability & ELMA lookup (`GET /api/v1/peppol/status?orgnr=…`)**:
  authenticated read-only endpoint used during new-company setup (`/nytt-selskap/`)
  before the company row exists. Checks whether Ademico is configured and
  whether `0192:<orgnr>` is already published in public Peppol SML/SMP (ELMA)
  to receive EHF in another accounting system (degrading gracefully to `null`
  on transient DNS/SMP failures).
- **New-company setup (`/nytt-selskap/`)**: Step 2 defaults both «Aktiver
  e-faktura (EHF) for selskapet» and «Ta også imot leverandørfakturaer som
  e-faktura (EHF) i Myntos» to **checked** whenever the orgnr is not already
  registered to receive elsewhere (and automatically unchecks receiving with a
  clear notice when ELMA shows another program holds the inbox, leaving sending
  checked). Companies picked via Altinn confirm ownership and activate EHF
  automatically on Step 3; manually entered companies get an inline «Bekreft
  med ID-porten og aktiver e-faktura» step that confirms ownership and activates
  EHF across the ID-porten redirect.
- **Invoicing gate (`/faktura/`)**: whenever `available: true`, a company must
  activate EHF before issuing its first business invoice (`buyer_is_business:
  true`). The «Sett opp e-faktura (EHF) før første faktura» card defaults to
  activating **sending and receiving** (with an opt-out checkbox and live ELMA
  conflict check + graceful send-only fallback so invoicing is never blocked by
  another program holding receiving). Private-consumer (B2C) invoicing stays
  reachable through «Skriv faktura uten e-faktura».
- **Mottatt inbox (`/innkommende/`) and overview (`/`)**: admins of existing
  non-sandbox companies with `can_receive: false` see an inline card/banner
  with live ELMA pre-check and one-click activation (including inline ID-porten
  confirmation when unconfirmed). The overview banner can be dismissed per
  company for 14 days.
- **In the API (`GET …/kontroll` and `POST …/faktura/{id}/utsted`)**: business
  drafts carry a blocking violation (`field: "peppol_registration"`) until
  `can_send` is true. Private-consumer drafts (`buyer_is_business: false`) are
  not blocked.

At the API level, the two registration endpoints remain distinct and explicit:
- `POST …/peppol` creates (or adopts) the legal entity at Ademico with
  `peppolRegistration: false` and `publishInPeppolDirectory: false` (**sending
  only**), leaving any existing ELMA inbox untouched.
- `PUT …/peppol/mottak` with `{"enabled": true}` creates/adopts the legal
  entity (enabling sending) **and** enables receiving in one request:
  1. Checks that no other active Myntos company already holds receiving for
     that `orgnr` (`uq_peppol_registration_receiving_orgnr`, 409
     `receiving_already_claimed`).
  2. Updates the Ademico registration to `peppolRegistration: true` and
     `publishInPeppolDirectory: true`, publishing `0192:<orgnr>` in SML/SMP
     (ELMA) for `PEPPOL_BIS_BILLING_UBL_INVOICE_V3` and
     `PEPPOL_BIS_BILLING_UBL_CREDIT_NOTE_V3`.
  3. If the orgnr is already registered to receive at another access point (e.g.
     Fiken or Tripletex), Ademico V2 returns `LEGAL_ENTITY_ERROR` with
     `"Legal entity [0192:…] is already registered in the Peppol network(SML)"`
     (or `PARTICIPANT_ERROR`), which Myntos translates into 409
     `receiving_conflict` telling the admin to switch off receiving in the
     previous program first (without logging a 502 error on `/drift/`). Other
     `LEGAL_ENTITY_ERROR` payload refusals still log at ERROR and answer 502.
  4. Turning receiving off (`{"enabled": false}`) sets `peppolRegistration: false`
     at Ademico, freeing the orgnr in SML/SMP while keeping sending active.

### Who may act as the company

Ademico accepts requests for any legal entity under the deployment's
credentials, so Myntos enforces ownership before Ademico is called:
1. **Altinn confirmation required** (`Company.verified_at`). Unconfirmed
   companies are refused with 409 `company_not_confirmed`.
2. **Admins and owners only** (`ORGANIZATION_MANAGE`) may register or toggle
   receiving, and **no agent key** may call either route (`_NOT_FOR_AGENTS`).
3. **One receiving inbox per orgnr** across all active companies in Myntos.
   Closing a company (`domain/identity/closure.py`) clears its
   `receiving_enabled` flag so locked books cannot steal incoming invoices.

### Direct public Peppol SML/SMP recipient lookup

Ademico's REST API has no participant-lookup endpoint. Instead,
`GET …/peppol/mottaker` queries OpenPeppol's public BDXL SML DNS `NAPTR` record
(`<base32(sha256("0192:<orgnr>"))>.iso6523-actorid-upis.participant.sml.prod.tech.peppol.org`)
and reads the participant's public SMP XML ServiceGroup (e.g.
`https://smp.elma-smp.no/iso6523-actorid-upis::0192%3A<orgnr>`) to verify
support for BIS Billing 3.0 Invoice or CreditNote. No credentials or accounting
data leave Myntos.

### A webhook, with a sweep behind it

Ademico reports events for **every** legal entity under this deployment's
credentials: deliveries (`INVOICE_SENDING`: `DOCUMENT_SENT`,
`DOCUMENT_SEND_FAILED`), a buyer's answer (`INVOICE_RESPONSE_RECEIVING`:
`INVOICE_RESPONSE_RECEIVED`; `MLR_RECEIVING`: `MLR_RECEIVED`) and received
documents (`INVOICE_RECEIVING`: `DOCUMENT_RECEIVED`). Until 2026-11-25 Myntos
asked for them every minute (`GET …/notifications`). Now Ademico pushes each
event to `POST /api/v1/webhooks/ademico` as it happens (`peppol_sync.handle_push`),
and a slow sweep catches whatever no push brought.

**What Ademico is told.** `PUT /api/peppol/v2/settings/webhooks` with
`active: true`, `payloadVersion: "V2"`, the URL in `ADEMICO_WEBHOOK_URL`,
Basic Auth with user `ademico` and password `ADEMICO_WEBHOOK_SECRET`, and
`bulk: false`: one event per request (a bare notification JSON object;
`bulk: true` would wrap it in `{"pagination": …, "notifications": […]}`), so a
503 asks Ademico to retry only the event that could not be confirmed, and each
request stays well inside Ademico's timeout (a received invoice costs Myntos
two calls back to Ademico). `PUT` rather than `PATCH`, so nothing set by hand
in Ademico's portal survives beside it. When `active: true` and
`payloadVersion: "V2"`, Ademico sends a synchronous `WEBHOOK_VERIFICATION`
probe (carrying no `eventType` or `notificationId`) to the webhook URL before
saving, unless `skipVerification=true` is passed. From `backend/`:
`uv run python -m myntos.integrations.peppol_sync show|on|off` (with optional
`--payload-version V1` to roll back during the V1 support window). It never
prints the secret.

**A push is a hint, never a fact.** Ademico cannot sign a webhook body; Basic
Auth is all it can send. So a push only says *which document to look at*.
Before anything is stored, that document is read back from Ademico with the
deployment's own credentials (`GET /api/peppol/v2/documents?transmissionId=…&direction=…`),
and only Ademico's answer counts:
- Its `receiver` decides whose inbox. Routing by the push's own `receiver`
  would let one forged field put one company's supplier invoice in another
  company's inbox.
- Its `documentStatus` decides delivery. A push claiming a failure loses to a
  record that says delivered. The push's `details` are only used as the
  reason the seller reads for a failure Ademico itself reports.
- A delivery event for a send Myntos never made is not looked up at all.
- V2's `notificationType` discriminator distinguishes invoices from non-invoice
  types (such as `ORDER_RECEIVING`, which shares `eventType: DOCUMENT_RECEIVED`);
  V1 webhook payloads (no `notificationType`, `sbdhTransmissionId`, offset-less
  `receivedDate`) remain accepted so in-flight V1 deliveries keep working while
  `payloadVersion: "V2"` propagates (Ademico notes cached settings may apply
  for up to an hour).

Mollie's webhook in the optional `myntos-ki` plugin takes the same stance.

**What the webhook answers.**
- 503 when no secret or no access point is configured.
- 401 without the exact credentials, logged at WARNING (anyone can knock; a
  wrong secret at Ademico shows up as the sweep's ERROR instead).
- 200 immediately for Ademico V2's `WEBHOOK_VERIFICATION` connectivity probe,
  without creating records or logging an error.
- 503 when Ademico cannot confirm an event yet, so Ademico pushes it again: a
  received document its list does not show yet, a `DOCUMENT_SENT` or
  `DOCUMENT_SEND_FAILED` whose record still reads as pending, or Ademico not
  answering.
- 200 otherwise, including for an event Myntos does not act on and for a body
  it cannot read. That last one is logged at ERROR with the body's type and
  key names only, never its values. Returning 2xx acknowledges the pushed
  notification at Ademico automatically (Ademico V2 explicitly instructs
  receivers not to call `DELETE …/notifications/{id}` for pushed events).

**The sweep is not optional.** Ademico V2 retries a non-2xx webhook delivery
every 30 minutes for up to 6 hours and retains unacknowledged notifications in
the pull queue for 60 days, and every `./update.sh` is a window in which a push
meets a closed port. So every `PEPPOL_SWEEP_INTERVAL_SECONDS` (1800, wall-clock
aligned on UTC `:00`/`:30` ticks), and on
`POST …/peppol/synkroniser` (API fallback),
`peppol_sync.sync_once`:
1. drains `GET /api/peppol/v2/notifications` as the old poller did, catching
   any notification whose webhook delivery failed or exhausted retries;
2. lists the invoices and credit notes Ademico received in the last 7 days
   (`GET /api/peppol/v2/documents?direction=RECEIVING&startDateTime=…Z`) and
   stores any Myntos has not;
3. asks Ademico about every send still `pending` that is between 2 minutes and
   30 days old, at most 100 a sweep.

Once a webhook secret is set, a background sweep that finds anything at all
logs it at ERROR («Peppol sweep found N received documents and M delivery
updates that no webhook brought»), which reaches `/drift/`
([operator.md](../operator.md)): the webhook is off at Ademico, its secret
differs from `.env`, or the backend was down when a push came and retries have
not delivered it yet. Without a secret the sweep is the only channel, and says
what it found at INFO.

Idempotent `GET` calls to Ademico retry once after a short pause on transient
connect/protocol errors, HTTP 502/503/504, and HTTP 404 on fixed collection or
settings routes (`/notifications`, `/documents`, `/legal-entities`,
`/settings/webhooks`), which return `200` when empty and only answer `404`
during a Domibus reload (seen in production 2026-11-29) or misconfiguration. A
persistent 404 on those routes is logged once as `AdemicoUnavailableError`
rather than `AdemicoNotFoundError`; a `404` on `DELETE …/notifications/{id}`
during queue draining is treated as already consumed (e.g. concurrently
acknowledged by a webhook push). `POST`/`PUT`/`DELETE` requests are never
retried automatically.

**Storing a received document** is the same whichever channel names it. The
single active Myntos company receiving for that `0192:<orgnr>` is found, the
raw UBL XML is downloaded via `GET /api/peppol/v2/invoices/{transmissionId}/ubl`,
parsed with an Expat DTD-refusing parser (`ubl_reader.py`), and stored as the
frozen XML with its SHA-256 digest, parsed lines and VAT breakdown. The
`transmissionId` is checked across all companies before anything is downloaded,
every commit completes **before** `DELETE /api/peppol/v2/notifications/{id}`
(on the pull queue) or returning HTTP 200 (on a webhook), and
`uq_peppol_incoming_company_transmission` keeps one copy when a push and the
sweep store the same document at the same moment. So the push, the queue and
the sweep may all see one document, and it is stored once.

### Pricing and anti-abuse safeguard

Sending and receiving EHF over Peppol is **100% free (0 kr)** in Myntos, with no
paid EHF tiers or EHF volume limits. To prevent automated abuse of the shared
access point, unverified/new free deployments apply an internal default
anti-abuse threshold (100 sent + received EHFs per calendar month) via
`ext.ehf_plan_policy`: incoming supplier invoices are never rejected, and any
company that hits the anti-abuse safeguard simply emails `kontakt@myntos.no` to
have it removed free of charge. Never market this anti-abuse safeguard as a
"100 EHF/month limit" or advertise paid KI plans as higher EHF tiers on public
pages or in `docs/agents/`.

### Booking received EHFs

Received supplier invoices and credit notes appear under `/innkommende/` with
status `ny`, `bokfort` or `avvist`. Nothing is ever deleted (bokføringsloven
§ 13):
- `POST …/peppol/innkommende/{incoming_id}/bokfor` posts an immutable voucher
  through `ledger_service.record_cash_flow`, automatically matches or creates
  the supplier party by `seller_orgnr` (when `create_supplier=true`), archives
  a readable PDF in the append-only bilag store (the supplier's embedded PDF
  when present, otherwise a rendered A4 summary from `incoming_pdf.py`), and
  locks the row `FOR UPDATE` so an incoming invoice can never be booked twice.
- Foreign-currency EHFs require the user to supply the paid NOK amount.
- Dismissing (`…/avvis`) moves an unbooked invoice out of `ny` without deleting
  it; `…/gjenapne` returns it to `ny`.

## Configuration

Preferred (OAuth2 client credentials: caches the 1-hour Bearer JWT in memory,
refreshes 60 s before expiry and once automatically on HTTP 401):

```
ADEMICO_CLIENT_ID=…
ADEMICO_CLIENT_SECRET=…
ADEMICO_TOKEN=…
ADEMICO_WEBHOOK_SECRET=…     # openssl rand -hex 32
# ADEMICO_API_BASE_URL=https://peppol-api.ademico-software.com
# ADEMICO_OAUTH2_TOKEN_URL=https://peppol-oauth2.ademico-software.com/oauth2/token
# ADEMICO_OAUTH2_SCOPE=peppol/document
# ADEMICO_WEBHOOK_URL=https://api.myntos.no/api/v1/webhooks/ademico
# PEPPOL_SML_ZONE=participant.sml.prod.tech.peppol.org
# PEPPOL_SWEEP_INTERVAL_SECONDS=1800
```

Legacy Basic Auth fallback (used only when `ADEMICO_CLIENT_ID` and
`ADEMICO_CLIENT_SECRET` are both unset; defaults `ADEMICO_API_BASE_URL` to
`https://peppol-api1.ademico-software.com/domibus`):

```
ADEMICO_USER=lindeman_technologies
ADEMICO_PASSWORD=…
ADEMICO_TOKEN=…
```

All credentials or nothing: a blank client secret, password or environment token
counts as unconfigured (`available: false`), and half-configured OAuth2 fails
closed rather than falling back to Basic Auth. As with every setting, editing
`.env` takes effect only after restarting `myntos-backend`.

Without `ADEMICO_WEBHOOK_SECRET` the webhook answers 503 and the sweep is the
only channel, so invoices arrive within the sweep interval rather than at once.
Switching the webhook on goes in this order, because Ademico V2 sends a
synchronous `WEBHOOK_VERIFICATION` probe before saving and starts pushing
immediately once saved:
1. Back up `.env`, add `ADEMICO_WEBHOOK_SECRET`, restart (`./update.sh`).
2. `uv run python -m myntos.integrations.peppol_sync on` from `backend/`, which
   sets `payloadVersion: "V2"` and prints what Ademico now has.

Switching it off is the reverse: `peppol_sync off`, then remove the secret.
Changing the secret is a restart and `on` again, with the pushes in between
refused and left to the sweep.

## Before the first external customer

1. **Test run end to end against Ademico TEST** (`secrets/ademico-test.env`,
   OAuth2 `https://test-peppol-api.ademico-software.com` /
   `https://test-peppol-oauth2.ademico-software.com/oauth2/token`) from TT02 or
   a scratch run: register a company, send an invoice and credit note, receive
   it through the webhook and through the sweep, and book it. The webhook needs
   a public URL in front of a backend configured for TEST: pointed at
   production's, every TEST push is read back from PROD, not found, and
   answered 503.
2. **One real invoice in PROD** between two companies the owner controls:
   verify sending, delivery status update, receiving into `/innkommende/`, and
   booking with archived PDF.
3. **Signed DPA (*databehandleravtale*) with Ademico Software:** **done (2026-11-25)**.
   Peppol Service Agreement including Annex 2 Data Processing Agreement (GDPR
   art. 28, EU hosting and backups in AWS Ireland, 48-hour breach notice,
   1-year default operational copy retention) countersigned 2026-11-25; Ademico
   Software is listed as a subprocessor in `underdatabehandlere.ts`
   (`/personvern/` and `/databehandleravtale/`). Note Article 4.5 requires
   retaining dated end-user verification history (covered by `Company.verified_at`
   via Altinn/ID-porten + Enhetsregisteret) and periodic annual checks.
4. **PROD + TEST OAuth2 credentials:** **done (2026-12-01)**. Client
   credentials wired into `integrations/ademico/`, PROD configured in `.env`, TEST in
   `secrets/ademico-test.env`.

## Known gaps

- **The sweep looks back 7 days for received documents.** One that no push,
  no queue entry and no sweep brought within a week (a backend down that
  long) is the operator's to find in Ademico's portal.
- **Timeout during send:** a send cut off by `_SEND_TIMEOUT` (90 s) returns
  502 `send_uncertain` without storing a row so the user asks the customer
  before retrying.
- **Norwegian buyers/receivers only (`0192:<orgnr>`).** Foreign Peppol schemes
  are not yet supported on outgoing sends or incoming routing.
- **Single-line booking:** booking an incoming EHF posts a single cash-flow
  entry (like `/kontantstrom/`); mixed-VAT supplier bills can be split via
  composite entries or manual vouchers if needed.
