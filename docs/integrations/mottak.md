# Mottatt: unified inbox for EHF e-invoices and email invoices

Companies receive supplier invoices and receipts through two channels:

1. **Peppol EHF** (structured UBL 2.1 XML via Ademico; see [peppol.md](peppol.md)),
   which requires explicit opt-in in ELMA (`PUT …/peppol/mottak`) so Myntos
   never silently takes over an inbox hosted in another program. Activating
   EHF sending on `/faktura/` is **send-only** (`peppolRegistration: false`)
   and does not turn on receiving.
2. **Email bilagsmottak** (a dedicated `@myntos.no` address per company), so
   owners and suppliers can forward PDF invoices, receipt photos, and
   attachment-less HTML/plain-text payment receipt emails directly into Myntos
   before booking them.

Both channels land on one top-level tab, **«Innboks»** (`/innkommende/`),
with a clear segmented toggle (**Alle** / **Kun e-faktura (EHF)** / **E-post
og opplastet**), status filters (**Nye** / **Bokført** / **Avvist** / **Alle**
/ **Søppelpost**), and prominent sender verification and one-click sender
approval on every email item.

## Per-company email address allocation

When a company is created (and backfilled for existing companies), Myntos
allocates a unique local-part under `INBOUND_EMAIL_DOMAIN` (default
`myntos.no`), stored in `company_inbox_address`:

1. Normalise the company name to lowercase ASCII alphanumeric:
   `æ → ae`, `ø → o`, `å → a`, strip diacritics and non-alphanumeric
   characters.
2. Split trailing Norwegian legal form tokens (`AS`, `ASA`, `ENK`, `DA`,
   `ANS`, `NUF`, `BA`, `SA`, `KS`, `STI`, `FLI`, `KF`, `IKS`, `BL`, `BRL`).
3. Candidate sequence (first unused, non-reserved local-part wins):
   - Candidate 1: stem without legal form (`"Test AS"` → `test@myntos.no`)
   - Candidate 2: full name with legal form (`"Test AS"` → `testas@myntos.no`)
   - Candidate 3+: numeric suffix (`testas2@myntos.no`, `testas3@myntos.no`, …)
   - Fallback when the normalised stem is shorter than 2 characters:
     `org<orgnr>@myntos.no`.
4. **Reserved local-parts** (system, RFC 2142, and Myntos addresses such as
   `kontakt`, `post`, `support`, `conduct`, `noreply`, `no-reply`, `admin`,
   `personvern`, `sikkerhet`, `faktura`, `efaktura`, `bilag`, `api`, `auth`,
   `dmarc`, `postmaster`, `abuse`, etc.) are never assigned to any customer
   company; e.g. `"Kontakt AS"` skips `kontakt` and receives
   `kontaktas@myntos.no`.
5. **Lifecycle:** Deleting an empty company cascades its `company_inbox_address`
   and frees the alias immediately. Closing a company with retained books sets
   `enabled = false` while keeping the row reserved during the five-year
   retention period so a stranger cannot register the same alias and receive
   late supplier invoices meant for the closed company.

## Transport: Cloudflare Email Routing → Email Worker → HMAC webhook

`myntos.no` already uses Cloudflare Email Routing (`route1/2/3.mx.cloudflare.net`).

1. Specific Cloudflare Email Routing rules take priority over the catch-all
   rule and stay untouched. On production, **only four** addresses are routed
   to the owner's personal mail: `kontakt@myntos.no`, `conduct@myntos.no`,
   `no-reply@myntos.no`, and `andreas@myntos.no`. No other `@myntos.no` address
   (including reserved role names like `support@`, `post@`, `personvern@`, or
   `security@`) forwards to a human inbox, so never publish a new `@myntos.no`
   address without first adding an explicit Cloudflare Email Routing rule and
   verifying its local-part is in `RESERVED_LOCAL_PARTS`.
2. The catch-all rule routes all other `*@myntos.no` mail to a small
   Cloudflare Email Worker (`infra/cloudflare/email-worker/`).
3. The Worker checks total raw message size (≤ 25 MB), reads `message.from`,
   `message.to` and the raw RFC 5322 MIME bytes, computes an HMAC-SHA256 over
   `"<timestamp>\n<envelope_to>\n<envelope_from>\n" + raw_body` (with
   canonicalised lowercase stripped envelope addresses) using
   `INBOUND_EMAIL_WEBHOOK_SECRET`, and POSTs to
   `POST /api/v1/webhooks/inbound-email` with headers:
   - `X-Myntos-Timestamp`: Unix seconds
   - `X-Myntos-Signature`: `sha256=<lowercase hex HMAC-SHA256>`
   - `X-Myntos-Envelope-From`: SMTP `MAIL FROM`
   - `X-Myntos-Envelope-To`: SMTP `RCPT TO`
   To avoid an SMTP bounce oracle that distinguishes unknown recipients from
   disabled or strict-policy inboxes, the Worker handles accepted, ignored,
   and policy-rejected webhook responses uniformly without bouncing.
4. The backend fails closed (503) if `INBOUND_EMAIL_WEBHOOK_SECRET` is unset,
   validates timestamp skew (≤ 5 min), signature format, and body size cap
   before reading the request stream, verifies the HMAC over timestamp,
   envelope headers, and body (`hmac.compare_digest`), resolves the recipient
   local-part against active `company_inbox_address` rows, parses the MIME
   safely with bounded part/size limits via Python stdlib `email`, evaluates
   sender trust, enforces trust-tier anti-spam limits (500/hour for non-spam
   mail unless temporary bulk-import mode is active, isolated completely from
   `Søppelpost`), runs deterministic duplicate detection, and stores each valid
   attachment or rendered body PDF.

### EEA / privacy note

As documented in [ARCHITECTURE.md](../ARCHITECTURE.md#what-the-mail-provider-sees),
standard internet SMTP and Cloudflare Email Routing do not guarantee EEA-only
transit before mail reaches Myntos. Once ingested by the backend, attachments
and metadata are stored exclusively in Postgres and EU-jurisdiction R2
(`jurisdiction=eu`). When the company has `ki_enabled` turned on and a user
clicks «Les vedlegg med KI», digital PDFs extract locally via `pypdf`, while
EXIF-stripped images, scanned PDFs, and text suggestions follow the chosen KI
level (Løynd in Norway / OVHcloud in France for «Lite», «Medium» and «Smart»;
Google Cloud Vertex AI in the EU for optional «Ultra» on KI Pro/Ekspert; or an
opt-in custom backend explicitly enabled under `/utvikler/`).
Suppliers who can send Peppol EHF should use EHF as the primary EEA-end-to-end
channel.

## Email security model

Unlike Peppol EHF (which authenticates senders through certified AS4 access
points), email can be sent by anyone on the internet. Myntos therefore adds
explicit sender visibility and policy controls on mail invoices:

1. **Sender identity and authentication on every mail item:**
   - Displays `From:` name and address (messages with multiple `From` headers
     or multiple `From` addresses are rejected), SMTP `envelope_from`
     (highlighted if different from `From:`), `Reply-To:` (highlighted if
     different from `From:`, a classic BEC invoice-fraud indicator), and
     `SPF`/`DKIM`/`DMARC` results parsed strictly from the single outermost
     `Authentication-Results` header.
   - Classifies every mail item into a live trust level (fail-closed: missing,
     `none`, or `neutral` authentication never receives a green badge):
     - **`egen_bruker` («Egen bruker»):** sender matches a verified email of an
       active member of this company AND passed positive authentication
       (`dmarc=pass`, or domain-aligned `spf=pass`/`dkim=pass`).
     - **`godkjent` («Godkjent avsender»):** sender matches an address
       (`faktura@leverandor.no`) or domain (`@leverandor.no`) on the company's
       allowlist AND passed positive authentication.
     - **`egen_opplasting` («Egen opplasting»):** uploaded directly by a company
       member via `POST …/mottak/last-opp` (`source_kind="opplasting"`); zero
       e-mail spoofing or SPF/DKIM warnings apply.
     - **`ukjent` («Ukjent avsender»):** external sender not on the allowlist.
     - **`advarsel` («Sikkerhetsvarsel»):** SPF, DKIM or DMARC failed, a
       member/allowlisted sender lacks positive SPF/DMARC verification, or
       `From:` / `envelope_from` / `Reply-To:` disagree.
2. **Per-company sender policy (`sender_policy`, admin-only) and approved senders:**
   - `alle_med_varsel` (default): accepts PDF/image attachments from anyone,
     tags trusted vs. unknown senders clearly, shows warnings on unverified or
     mismatched mail, and presents a prominent one-click **Bekreft avsender for
     fremtiden** callout for admins on any unknown sender.
   - `kun_godkjente`: strict allowlist mode for binary attachments: rejects
     PDF/image attachments from anyone other than verified company members and
     the explicit allowlist that pass positive domain-aligned authentication.
     Attachment-less HTML/plain-text emails from unconfirmed/unknown senders
     are still converted to PDF and quarantined in **Søppelpost** (`status=spam`)
     for 30 days so legitimate receipts are never silently lost and admins can
     confirm the sender for the future.
   - **Approval-gated agent endpoint (`POST /api/v1/companies/{company_id}/mottak/godkjente-avsendere`):**
     Admins in the web UI (or an AI agent with `write` scope) can add a single
     sender address or `@domain` to `allowed_senders` and automatically rescue
     matching quarantined `spam` items into `ny`. The route is declared with
     `key_write(..., always_approve=True)` (`x-myntos-always-approve: true`),
     so every AI-agent call is held as `202 approval_pending` on `/godkjenning/`
     for human confirmation even when the key has direct `write` scope. It only
     approves an inbound Mottatt email sender and never grants login access or
     company membership.
3. **Attachment & HTML/plain-text email-to-PDF safety (`domain/mottak/email_pdf.py`,
   migration `v2f3a4b5c642`):**
   - Only binary attachments whose **magic bytes** pass
     `myntos.domain.bilag.service.validate_document` (PDF, PNG, JPEG, WebP,
     GIF, HEIC; max 25 MB per file, max 10 attachments per email) are stored.
     HTML files, executables, archives, scripts and macros are ignored.
   - **Attachment-less receipt emails (HTML / plain text → PDF + raw `.eml`,
     migration `y5c6d7e8f945`):** When an inbound email has no PDF/image
     attachments (skipping tiny inline `Content-ID` signature/brand logos `< 50
     KiB` on rich HTML receipts, and ignoring automated delivery bounces /
     `Auto-Submitted: auto-replied` out-of-office loops), Myntos sanitizes the
     HTML/plain-text body in pure Python (stripping `<script>`, `<style>`,
     `<svg>`, hidden preheaders, and making **zero** remote network fetches),
     preserves structured multi-column HTML tables (VAT breakdowns, order
     summaries, itemised lines), normalises safe inline `cid:` and
     `data:image/` QR codes/graphics in an isolated child process (SEC-28),
     and renders an A4 PDF stamped with `Fra`, `Til`, original `Sendt` (`Date:`
     header), `Mottatt`, `Emne`, `SPF/DKIM/DMARC`, technical sender/Reply-To
     mismatches, and the **full untruncated 64-character SHA-256 digest** of
     the archived raw `.eml` (`rendered_from_body=True`). The raw RFC 5322
     `.eml` is archived alongside the PDF (`raw_eml_storage_key`, downloadable
     via `GET …/mottak/epost/{mail_id}/eml`, cleaned up on spam purge/FIFO
     eviction and company retention expiry) so auditors and Skatteetaten can
     cryptographically verify the hash:
     - **Confirmed senders (`egen_bruker` or `godkjent` with positive auth):**
       land directly in **Mottatt (`status=ny`)**.
     - **Unconfirmed/unknown senders (or missing/failed auth):** quarantined in
       **Søppelpost (`status=spam`, `spam_expires_at = now + 30 days`)** under
       both `alle_med_varsel` and `kun_godkjente`.
   - **30-day Spam auto-purge, FIFO ring buffer & trust-tier anti-spam
     (`domain/mottak/spam.py`, `domain/mottak/ingest.py`, migration
     `w3a4b5c6d743`):**
     - Confirmed and non-spam mail has a separate **500/hour** cap
       (`INBOUND_EMAIL_MAX_PER_HOUR`, default `500`), completely isolated from
       `Søppelpost` and direct uploads; exceeding it returns retryable HTTP
       `429` (triggers Cloudflare SMTP retry, never drops). Admins (or AI
       agents via `POST …/mottak/masseimport`, `always_approve=True`) can lift
       this cap temporarily for 1–72 hours (`company_inbox_address.bulk_import_until`).
     - Quarantined `spam` documents cannot be booked or dismissed directly
       (`409 mail_document_in_spam`), are excluded from the unread header
       count, SAF-T/dump exports, and `has_books`, are capped at **300 active
       items per company** (FIFO eviction of oldest unrescued spam rows + blobs),
       collapse identical repeats before PDF rendering (`reason="duplicate_spam"`),
       and are permanently deleted by `_purge_daily` after
       `INBOUND_EMAIL_SPAM_RETENTION_DAYS` (default 30 days) unless rescued via
       `POST …/gjenapne` or `POST …/mottak/godkjente-avsendere`.
     - Hard-failed spoofing (`spf=fail` or `dmarc=fail` from unknown senders)
       is capped at **10/hour** per sender (`200 rejected / spoof_rate_limited`,
       no SMTP retry), and unknown binary attachments under `alle_med_varsel`
       are capped at **100 MB/hour** unless `bulk_import_until` is active.
     - When an unknown sender accumulates `>= 3` items in `Søppelpost`,
       `InboundEmailSettingsResponse.spam_sender_clusters` surfaces a
       proactive one-click approval banner on `/innkommende/`.
   - **Duplicate detection (`domain/mottak/duplicates.py`):**
     - Same `(company_id, message_id, attachment_index)` webhook retries remain
       idempotent.
     - New `Message-ID` forwards to Mottatt (and direct uploads via
       `POST …/mottak/last-opp`) are **never dropped**: they are stored and
       flagged with `possible_duplicate_reason` (`same_file`,
       `same_email_body`, `same_invoice_number`, `same_amount_and_date`),
       `possible_duplicate_of_mail_id`, and/or
       `possible_duplicate_of_voucher_id` (reusing
       `bilag_service.find_duplicate_attachments` for live booked vouchers).
4. **Append-only bookkeeping retention (bokføringsloven § 13):**
   - Received mail documents in Mottatt (`ny`, `bokfort`, `avvist`) are never
     deleted while the company's books exist (only marked `bokfort` or `avvist`,
     and `avvist` can be reopened). Quarantined `spam` items are NOT part of
     the books and auto-expire after 30 days unless moved to Mottatt.
   - Booking (`POST …/mottak/epost/{mail_id}/bokfor`, or atomically from a bank
     line via `POST …/bank/linjer/{line_id}/mottak/{mail_id}`) locks the row
     `FOR UPDATE`, posts an immutable voucher via
     `ledger_service.record_cash_flow`, and files the original (or rendered)
     PDF/image into the append-only `bilag_attachment` archive.
5. **Direct receipt upload & deterministic local hints (`domain/mottak/hints.py`,
   migration `m3c4d5e6f733`, since 2026-12-14):**
   - `POST …/mottak/last-opp` (`key_write`) lets members and agents upload 1-10
     validated PDF/image receipts straight into `Mottatt` (`source_kind="opplasting"`,
     `sender_trust="egen_opplasting"`) without sending an e-mail or booking
     immediately.
   - Both inbound e-mail ingest and direct upload extract local deterministic
     matching hints (`hint_gross_amount`, `hint_date`, `hint_vendor`,
     `hint_invoice_number`, `hint_kid`, `hint_is_credit_note`) in-process using
     `bilag_text.extract_text_isolated` + regexes (and `ext.interpret_mail_pdf`
     when present) with zero AI calls and zero network calls, so `/bank/` can
     score and match receipts against bank lines immediately.
6. **AI access model (zero-approval counts vs. approval-gated external reads,
   migration `x4b5c6d7e844`, since 2026-12-16):**
   - **Zero-approval counts for all readers (including external agent keys):**
     `GET …/mottak/antall` (`KEY_READ`) returns `total`, `ehf`, `epost`, `spam`
     (Søppelpost), `epost_totalt`, `epost_bokfort`, `epost_avvist`, and
     `epost_mulige_duplikater`. `GET …/mottak/epost-innstillinger` (`KEY_READ`)
     returns inbox settings, limits, `spam_count`, and `spam_cluster_count`,
     while redacting `spam_sender_clusters` to `[]` for external agent keys
     until `mottak_mail_read_allowed` is enabled.
   - **Approval-gated external agent reads (`x-myntos-key-mottak-mail`):**
     `GET …/mottak/epost`, `GET …/mottak/epost/{mail_id}`,
     `GET …/mottak/epost/{mail_id}/fil`, and `GET …/mottak/epost/{mail_id}/eml`
     use `key_mottak_mail_read(...)`. An external agent key receives `202
     approval_pending` (`is_mottak_mail=true`) until its owner approves once or
     clicks «Godkjenn og tillat fremover» (`allow_mottak_mail_future=true` →
     `AgentKey.mottak_mail_read_allowed=True`, exposed on `GET /api/v1/agent/me`
     and revocable anytime via `PUT …/agent-keys/{key_id}/mottak-epost` under
     `/organisasjon/#tilgang`).
   - **Direct zero-approval reading for built-in website KI:** Signed-in user
     sessions (`context.agent_key is None`) and built-in site KI read Mottatt
     and Søppelpost directly via the `mottak` skill, `vedlegg` skill, and
     `api_les` with zero approval, while unapproved external agent keys calling
     `/ki/*` routes are guarded via `can_see_mottak_mail(request, context)`.
7. **Automatic background KI analysis on Mottatt items (`domain/mottak/auto_ki.py`,
   migration `y5c6d7e8f945`):**
   - When `company.ki_enabled` is true and `company_inbox_address.auto_analyze_enabled`
     is true (default `True`, default `auto_analyze_level = "free"` = Løynd Lite),
     newly received, uploaded, or rescued Mottatt items (`status == "ny"`) are
     analysed automatically in the background through the optional KI plugin hook
     (`ext.analyze_mottak_document`). **Quarantined Søppelpost (`status == "spam"`)
     is strictly excluded** from automatic analysis.
   - The cached proposal (`ai_suggestion_json`, `ai_analyzed_at`, `ai_analyzed_level`)
     is returned on `IncomingMailDetailResponse.ai_suggestion` so `/innkommende/`
     pre-fills category, date, amount, VAT code, and description immediately on
     open, while also backfilling missing `hint_*` fields for `/bank/` matching.
   - Admins can toggle automatic analysis on/off or change the KI level (`free`,
     `medium`, `thinking`, `ultra`) under inbox settings (`PUT …/mottak/epost-innstillinger`);
     if a configured paid tier lacks quota during background analysis, it falls
     back cleanly to Løynd Lite (`free`). Signed-in users can re-run analysis
     on demand at any level via `POST …/mottak/epost/{mail_id}/analyser`.
   - Overlapping background auto-analyses triggered by rapid sequential
     `POST …/mottak/last-opp` uploads or inbound email bursts are serialized
     per company and bounded globally (`_AUTO_ANALYSIS_CONCURRENCY = 2`,
     acquired before opening DB sessions) and run with the background KI read
     timeout (`ki_analysis_read_timeout`, 120 s) so intake bursts never
     saturate local GPU inference or trip the 20 s interactive form ceiling.
     If the model is unreachable or times out mid-run, `ai_analyzed_at` stays
     unset instead of caching a degraded parser-only suggestion.

## Legal documentation requirements for received bilag (`bokføringsloven`)

Converting an attachment-less HTML/plain-text e-mail into an A4 PDF alongside
the archived raw `.eml` and full 64-character SHA-256 satisfies Norwegian
electronic format and 5-year retention rules (`bokføringsforskriften § 7-2`,
`bokføringsloven § 13`), **provided the underlying document contains the
mandatory purchase-documentation details** (`bokføringsloven § 10`,
`bokføringsforskriften § 5-5-1` → `§ 5-1-1`):

- **Seller (`avsender` / `selger`, `§ 5-1-1 nr. 2`, `§ 5-1-2`):** Legal company
  name and 9-digit Norwegian `organisasjonsnummer`, followed by **`MVA`** when
  VAT-registered in Norway (foreign suppliers: legal entity name and address,
  not merely a contact person or marketplace disclaimer).
- **Buyer (`mottaker` / `kjøper`, `§ 5-1-1 nr. 2`, `§ 5-3-2a`):** Company legal
  name and address, or organisation number. Cash/card receipts up to
  **1 000 kr inkl. mva** may omit buyer details unless purchased for resale or
  direct business inputs; over **1 000 kr** (or on credit invoices) the company
  should be named as buyer.
- **Date and document number (`§ 5-1-1 nr. 1`):** Issue date (`fakturadato` /
  `dokumentasjonsdato`) and invoice/receipt number (`dokumentnummer`).
- **What was bought (`ytelsens art og omfang`, `§ 5-1-1 nr. 3`):** Clear
  description of the goods or services, quantity, and unit price/scope, plus
  delivery date/period and place (`§ 5-1-1 nr. 4`).
- **Total sum and payment terms (`§ 5-1-1 nr. 5`):** Total amount payable
  (`sum` / `vederlag`), currency, and due date (`forfallsdato`) for credit
  invoices.
- **VAT specification (`§ 5-1-1 nr. 6`, `§ 5-1-5`, `merverdiavgiftsloven § 15-10`):**
  Required to deduct Norwegian input VAT; VAT rates and amounts specified per
  rate (and in NOK if invoiced in foreign currency) plus seller's
  `org.nr. + MVA`.
- **Cross-border & import exceptions:**
  - **Foreign digital services (SaaS/software):** Valid as cost documentation
    when seller, date, description, and sum + currency are shown; VAT-registered
    buyers compute reverse-charge VAT (`mva-kode 86`).
  - **VOEC 25 % «Sales tax» on foreign marketplaces:** Consumer (B2C) VAT is
    not deductible (`mval. § 15-10`); book gross with `mva-kode 0`.
  - **Non-VOEC physical imports (`§ 5-5-2`):** The supplier invoice/e-mail alone
    is insufficient for import VAT (`mva-kode 81`); attach the Tolletaten
    `tolldeklarasjon` (Altinn) or courier customs specification as well.

See also [what-a-legal-receipt-must-show.md](../agents/help/payments/what-a-legal-receipt-must-show.md).

## Configuration

Backend `.env`:
```
INBOUND_EMAIL_DOMAIN=myntos.no
INBOUND_EMAIL_WEBHOOK_SECRET=<random 32+ byte hex secret>
# INBOUND_EMAIL_MAX_PER_HOUR=500
# INBOUND_EMAIL_SPAM_RETENTION_DAYS=30
```

Cloudflare Email Worker (`infra/cloudflare/email-worker/`):
1. Deploy the worker: `cd infra/cloudflare/email-worker && wrangler deploy`
2. Set the matching secret on the worker:
   `wrangler secret put INBOUND_EMAIL_WEBHOOK_SECRET`
3. In Cloudflare Dashboard → `myntos.no` → Email → Email Routing → Routing
   rules → Catch-all address: set action to **Send to a Worker** →
   `myntos-inbound-email` and enable it. (Keep existing specific routes like
   `kontakt@myntos.no` above it.)
