---
title: Configure outbound webhooks
description: How an owner or administrator sets up signed HTTPS outbound webhooks on the Utgående webhooks page in Myntos, copies the one-time signing secret, sends a test event, rotates the secret, and inspects delivery logs. Use when someone asks how to receive webhook notifications from Myntos when invoices are issued, paid, or vouchers are posted.
pages: /webhooks/
---

# Configure outbound webhooks

«Utgående webhooks» lets a company receive signed HTTPS notifications in real
time in its own systems when key accounting events happen:
- `faktura.utstedt`: sales invoice issued
- `faktura.betalt`: customer payment registered on an invoice
- `faktura.kreditert`: credit note (kreditnota) issued against an invoice
- `faktura.sendt`: invoice or credit note sent as EHF over Peppol
- `bilag.bokfort`: payment or manual voucher (including batch manual vouchers) posted to the ledger
- `leverandorfaktura.bokfort`: supplier invoice posted to account 2400
- `leverandorfaktura.betalt`: payment registered on a supplier invoice
- `innkommende.mottatt`: incoming EHF invoice or e-mailed PDF/image landed in Innboks
- `periodelas.endret`: monthly period lock locked or unlocked
- `bank.transaksjoner_synkronisert`: new booked transactions synced from a connected PSD2 bank account
- `bank.betaling_oppdatert`: PSD2 bank payment or payroll instruction changed status
- `bank.samtykke_utloper`: PSD2 bank consent is expiring soon or has expired

The complete machine-readable event catalogue is also available without a key
at `GET /api/v1/webhooks/events` and displayed on
[API og utviklere](https://myntos.no/api/#webhooks).

For security, webhook management is **human-only** (closed to all AI agent keys
and integration keys): no API key can register an external URL or exfiltrate
events. Payloads carry strictly non-PII event metadata (`event_id`,
`event_type`, `company_id`, `occurred_at`, `resource_type`, `resource_id`),
never customer names, voucher descriptions or attachments.

## They might ask

- «Hvordan setter jeg opp webhooks i Myntos?»
- «Kan Myntos sende varsel til systemet mitt når en faktura blir betalt?»
- «Hvordan verifiserer jeg signaturen på en webhook fra Myntos?»
- "How do I configure outbound webhooks and rotate the signing secret in Myntos?"

## Before they start

- They must have the role «Administrator» or «Eier» in the company
  ([Roles and what each may do](https://myntos.no/llms/help/company-and-access/roles-and-permissions.md)).
  Members and viewers see «Krever administrator- eller eierrolle».
- They need a **public HTTPS endpoint** (`https://...`) ready to receive HTTP
  `POST` requests with `Content-Type: application/json`. Private, local and
  link-local addresses (such as `localhost`, `127.0.0.1`, `10.x.x.x`,
  `192.168.x.x`) are rejected automatically.

## Steps: create a webhook endpoint

1. Open the company menu at the top right and select «Utgående webhooks»
   (`https://myntos.no/webhooks/`).
2. In the «Nytt webhook-endepunkt» form:
   - Fill in «Navn» (for example «Økonomi-integrasjon»).
   - Fill in «Mottaker-URL (HTTPS)» with the public `https://` receiver URL.
   - Under «Hendelser», tick the events the receiver should subscribe to.
3. Press «Lagre endepunkt».
4. The signing secret (`whsec_...`) appears once in the «Signeringshemmelighet»
   box at the top. Press «Kopier hemmelighet» and store it securely in the
   receiving system, then press «Skjul hemmelighet».

## Steps: test, inspect deliveries or rotate the secret

1. Under «Registrerte endepunkter», press «Send test-hendelse» on an endpoint
   to send a signed `webhook.test` ping and immediately see the HTTP result.
2. Press «Leveringslogg» to open the delivery history table («Tidspunkt»,
   «Hendelse», «Status», «Resultat», «Forsøk», and «Vis JSON» for the sent
   payload). On any failed or pending delivery, press «Send på nytt» to retry
   sending that exact signed payload immediately.
3. Press «Roter hemmelighet» and confirm to generate a new `whsec_...` signing
   secret. The old secret stops working immediately; copy the new one from the
   box at the top.
4. Use «Rediger», «Paus» / «Aktiver» or «Slett» to update, pause or remove an
   endpoint.

## Verifying the signature in the receiver

Every webhook HTTP `POST` carries four headers:

- `X-Myntos-Event`: the event type (for example `faktura.utstedt` or
  `webhook.test`).
- `X-Myntos-Delivery`: the unique UUID for this delivery (`event_id`).
- `X-Myntos-Timestamp`: Unix epoch seconds when Myntos signed the request.
- `X-Myntos-Signature`: `sha256=<hex>`, computed as HMAC-SHA256 using the
  `whsec_...` secret over the exact UTF-8 string
  `"<X-Myntos-Timestamp>.<raw JSON body>"`.

Compare the computed hex digest with constant-time comparison and reject old
timestamps to defend against replay attacks.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Krever administrator- eller eierrolle» | Their role is not «Administrator» or «Eier» (for example «Medlem», «Regnskapsfører», «Leser» or «Revisor») | Ask an «Administrator» or «Eier» to configure webhooks |
| «Webhook-adressen må bruke https://» or «Bruk et offentlig domenenavn» | The URL uses HTTP, credentials, `localhost`, or a private IP | Use a public HTTPS hostname reachable over the internet |
| «Blokkert av sikkerhetssjekk (privat/lokal adresse)» in «Leveringslogg» | DNS resolved the receiver hostname to a private or loopback IP at delivery time | Point the domain to a public IP address |
| «Videresending avvist» | The receiver answered with a 3xx redirect | Use the final HTTPS URL directly; Myntos does not follow webhook redirects |

## Good to know

- **EEA and privacy:** Myntos itself runs in Norway and the EEA and sends only
  minimal IDs in webhook payloads, never book prose or personal data. Because
  the company chooses its own receiver URL, that receiver may sit outside the
  EEA; the company is responsible for the receiver it configures.
- **No API key access:** Neither AI agent keys (`myntos_ck_`) nor server
  integration keys (`myntos_ik_`) can read, create, edit or rotate webhooks.
- Closing a company disables all its active webhooks automatically.

## Related

- [Make an integration key for a server](https://myntos.no/llms/help/ai/make-an-integration-key.md)
- [What an AI's key can never do](https://myntos.no/llms/help/ai/what-a-key-can-never-do.md)
- [Where the books go when an AI reads them](https://myntos.no/llms/help/ai/where-the-data-goes.md)
