---
title: Share an invoice or quote through the customer portal, download a pakkseddel, or send by EEA email
description: How to create a shareable customer link (/vis-dokument/) with read receipts and online quote acceptance, download a pakkseddel (packing slip) PDF, check EEA document email status and logs, and how customers view and answer a shared quote. Use when someone asks how to send a link to an invoice or quote, see whether the customer opened it, accept a quote online, print a pakkseddel, or email a document from Myntos.
pages: /vis-dokument/ /massefakturering/
skill: myntos-utsendelse
---

# Share an invoice or quote through the customer portal, download a pakkseddel, or send by EEA email

From **«Utsendelse, kundegrupper og purreplan»** (`/massefakturering/`), you can create a
private customer link to **`/vis-dokument/`** for any issued invoice or quote, download an A4
**pakkseddel / følgeseddel** (with or without prices), and, when the deployment has a
dedicated EEA mail provider configured, send invoices, quotes, and reminders directly by
email with PDF attachments and a logged audit trail.

When a customer opens a link on `/vis-dokument/`, they do not need to log in: they see the
document, current payment status, bank account and KID, can download the PDF and any extra
invoice attachments, and can accept or decline an open quote directly in the browser.

## They might ask

- «Hvordan lager jeg en kundelenke til en faktura eller et tilbud?»
- «Kan jeg se om kunden har åpnet fakturaen eller tilbudet?»
- «Hvordan aksepterer eller avslår kunden et tilbud på nett?»
- «Hvordan laster jeg ned en pakkseddel eller følgeseddel uten priser?»
- «Kan Myntos sende faktura eller tilbud på e-post, og hvordan setter jeg opp EØS-e-post?»
- "How do I share an invoice link or print a packing slip in Myntos?"

## Before they start

- An issued invoice ([Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md))
  or a quote ([Create and send a quote](https://myntos.no/llms/help/invoices/create-and-send-a-quote.md)).
  Draft invoices cannot be shared until issued.
- For quotes: «Tilbud og ordre», «Salg og faktura», «Medlem», «Regnskapsfører»,
  «Administrator» or «Eier» to create or revoke quote links and email quotes.
  For invoices and reminders: «Salg og faktura», «Medlem», «Regnskapsfører»,
  «Administrator» or «Eier». A «Leser» or «Revisor» can inspect existing links,
  read receipts, logs, and download pakkseddel PDFs.
- For direct email delivery: document email must be enabled in this Myntos
  deployment. Myntos never falls back to Cloudflare account mail for
  accounting documents.

## Steps: create a share link, download pakkseddel, or email a document

1. Open **«Utsendelse, kundegrupper og purreplan»** (`/massefakturering/`) and click the tab
   **«Kundelenker, pakkseddel og e-post»**.
2. Check **«Status for EØS-dokument-e-post»** at the top if you plan to email directly from
   Myntos.
3. In the card **«Kundelenke, pakkseddel og e-postutsendelse»**:
   - Choose **«Dokumenttype»** (`Faktura (utstedt)` or `Tilbud / ordrebekreftelse`).
   - Pick the invoice or quote under **«Velg dokument»**.
   - Optionally adjust **«Gyldig i (dager)»** (default 30 days, up to 365).
4. Choose what you need:
   - **Customer link**: press **«Lag kundelenke»**. The link is shown once (only a SHA-256
     checksum is stored in the database). Press **«Kopier lenke»** to send it to the
     customer, or **«Åpne»** to preview it.
   - **Packing slip**: press **«Last ned pakkseddel (uten priser)»** for warehouse/delivery
     use, or **«Last ned pakkseddel (med priser)»** to include net unit prices and line totals.
   - **Direct EEA email**: under **«Send på e-post via EØS-leverandør»**, enter
     **«Mottakerens e-postadresse»** (automatically prefilled when the customer
     has a saved «E-post (faktura)» under «Kunder og leverandører», and saved
     back onto the customer on the first successful send if previously empty),
     optional **«Emne»** and **«Melding»**, choose whether to
     tick **«Legg ved PDF (og ekstra vedlegg på faktura)»** and **«Inkluder kundelenke med
     lesebekreftelse»**, then press **«Send dokument på e-post»**.
5. Follow up in **«Kundelenker og lesebekreftelser»**:
   - **«Lesebekreftelse»** updates automatically when the customer opens the link (number of
     views and timestamp).
   - **«Svar på tilbud»** shows whether the customer accepted or declined a quote, who signed,
     and any decline comment.
   - Press **«Trekk tilbake»** on an active row if you want to invalidate a link immediately.
6. Sent and failed emails appear in **«E-postlogg for utsendte dokumenter»**.

## Steps: what the customer does on «Vis dokument» (`/vis-dokument/`)

1. The customer opens the full link (`/vis-dokument/#token=...`). The secret token stays in
   the browser fragment and is never sent in query strings.
2. On the page they see the seller and buyer details, line items, VAT totals, and (for
   invoices) **«Betalingsinformasjon»** with remaining amount, **«Kontonummer»**, **«KID»**,
   and **«Forfallsdato»**.
3. Press **«Last ned PDF»** to save the official invoice or quote PDF. If extra files were
   attached to the invoice, they appear under **«Vedlegg»** with a **«Last ned»** button each.
4. For an open quote, the card **«Svar på tilbudet»** lets the customer enter **«Navn på den
   som svarer»**, an optional **«Kommentar eller begrunnelse»**, and click either
   **«Aksepter tilbud»** or **«Avslå tilbud»**. The quote's status updates immediately in
   Myntos.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Dokumentlenken virker ikke» on `/vis-dokument/` | The link is missing `#token=...`, has expired, or was revoked | Create a new link under «Kundelenker, pakkseddel og e-post» and send the full URL |
| «E-postutsending av dokumenter er midlertidig utilgjengelig …» | Direct document email delivery is not available right now | Copy a kundelenke or download the PDF and send it manually (business invoices should go as EHF) |
| «Svarfristen har utløpt» on a shared quote | The quote's `valid_until` date has passed | Update the validity date or create a new quote before sharing a fresh link |

## Good to know

- For Norwegian B2B customers on Peppol, EHF e-invoicing remains the primary delivery channel:
  [Send an invoice to the customer](https://myntos.no/llms/help/invoices/send-an-invoice-to-the-customer.md).
- Revoking a share link stops future access immediately while preserving the read-receipt
  history and any recorded quote decision.
- Supplementary invoice attachments shown under «Vedlegg» are separate from statutory ledger
  documentation in «Bilag».

## Related

- [Send an invoice to the customer](https://myntos.no/llms/help/invoices/send-an-invoice-to-the-customer.md)
- [Create and send a quote](https://myntos.no/llms/help/invoices/create-and-send-a-quote.md)
- [Convert a quote to an invoice](https://myntos.no/llms/help/invoices/convert-a-quote-to-an-invoice.md)
- [Run mass invoicing, automatic purring plans, and inkasso export](https://myntos.no/llms/help/invoices/run-mass-invoicing-and-auto-purring.md)
- An agent with a key can manage share links, pakksedler, attachments, and EEA email through
  the API: [myntos-utsendelse](https://myntos.no/llms/skills/myntos-utsendelse.md)
