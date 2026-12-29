---
title: Run mass invoicing, automatic purring plans, and inkasso export
description: How to organize customers into kundegrupper and create batch draft invoices in one step, configure and run a Norwegian statutory automatic purring plan (betalingspåminnelse, purring, inkassovarsel), and export overdue receivables as JSON and CSV for Norwegian debt-collection agencies. Use when someone asks how to invoice many customers at once, set up automatic payment reminders, or export claims to Kravia, Kredinor, Intrum, or Svea.
pages: /massefakturering/
skill: myntos-utsendelse
---

# Run mass invoicing, automatic purring plans, and inkasso export

The page **«Utsendelse, kundegrupper og purreplan»** (`/massefakturering/`) collects two
high-volume invoicing workflows in one workspace:

1. **Kundegrupper og massefakturering**: group customers who receive the same fee, retainer,
   or membership charge, and generate **one draft invoice per customer** in a single atomic
   step. Drafts are never issued automatically. You review and issue them under «Faktura».
2. **Purreplan og inkasso**: define your escalation timeline under Norwegian debt-collection
   law (`inkassoforskriften §§ 1-2, 1-3` and `inkassoloven § 9`), preview overdue invoices
   ready for their next notice, issue the due reminders in batch, and build a structured
   JSON + Norwegian CSV hand-off package for debt-collection agencies (Kravia, Kredinor,
   Intrum, Svea).

## They might ask

- «Hvordan massefakturerer jeg en gruppe kunder eller medlemmer i Myntos?»
- «Hvordan lager jeg en kundegruppe?»
- «Hvordan setter jeg opp automatisk purreplan med purregebyr og forsinkelsesrente?»
- «Hvordan kjører jeg forfalte purringer samlet?»
- «Hvordan eksporterer jeg ubetalte fakturaer til inkasso (Kravia, Kredinor, Intrum, Svea)?»
- "How do I invoice a group of customers at once or set up automatic reminders?"

## Before they start

- Customers registered under «Parter» (only parties of type customer can be added to a
  customer group).
- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or
  «Eier» to create customer groups, generate mass invoice drafts, or run due
  reminders. Saving changes to the company purring plan requires accounting
  write access («Medlem», «Regnskapsfører», «Administrator» or «Eier»). A
  «Leser» or «Revisor» can inspect groups, preview overdue notices, and export
  the read-only inkasso package.

## Steps: create a customer group and generate mass invoice drafts

1. Open **«Utsendelse, kundegrupper og purreplan»** (`/massefakturering/`) on the first tab
   **«Kundegrupper og massefakturering»**.
2. Under **«Ny kundegruppe»**, enter **«Gruppenavn»**, **«Standard betalingsfrist (dager)»**
   (default 14), and an optional **«Beskrivelse»**, then press **«Opprett kundegruppe»**.
3. In **«Kundegrupper»**, add customers to the group using the customer selector and
   **«Legg til»** button on the group card. Remove members anytime without deleting the
   customer record.
4. Scroll to **«Massefakturer kundegruppe»**:
   - Pick the group under **«Velg kundegruppe»**.
   - Optionally override **«Betalingsfrist (dager)»**, **«Ordrenummer»**, **«Leveringsdato»**,
     or **«Merknad på faktura»**.
   - Fill in one or more lines under **«Fakturalinjer som legges på hvert utkast»** (press
     **«Legg til linje»** to add more).
5. Press **«Opprett fakturautkast for gruppen»**.
6. A confirmation banner shows how many drafts were created and links straight to
   **«Åpne utkast under Faktura →»**, where you review and issue each invoice.

## Steps: configure and run the automatic purring plan

1. Click the tab **«Purreplan og inkasso»** (you can also configure the same
   plan settings under «Innstillinger for selskapet» → «Tilpasning» →
   «Automatisk purreplan» at `/organisasjon/#purreplan`).
2. In **«Automatisk purreplan»**:
   - Tick **«Aktiver planlagt purreløp»**.
   - Check the statutory thresholds:
     - **«Betalingspåminnelse (dager etter forfall)»** (default 7 days; must be less than the
       formal purring day).
     - **«Formell purring med gebyr (minst 14 dager)»** (default 15 days; minimum 14 days
       after the original due date under `inkassoforskriften § 1-2`).
     - **«Inkassovarsel (minst 14 dager etter purring)»** (default 30 days; must be at least
       14 days after formal purring under `inkassoforskriften § 1-3` and `inkassoloven § 9`).
   - Choose whether to tick **«Beregn lovbestemt forsinkelsesrente automatisk»** and
     **«Send varsler på e-post via EØS-post når aktivert»**.
   - Press **«Lagre purreplan»**.
3. Under **«Forfalte fakturaer klare for neste varsel»**, inspect the preview table showing
   each overdue invoice, days overdue, recommended next notice, legal fee, statutory default
   interest, and new total. Press **«Oppdater forfalte»** to refresh.
4. Press **«Kjør forfalte purringer nå»** to issue the due notices. Each notice archives a
   five-year PDF (bokføringsloven § 13) and books any non-zero fee (`3900`) and interest
   (`8050`) against `1500 Kundefordringer`.

## Steps: export overdue invoices to inkasso

1. On **«Purreplan og inkasso»**, scroll to **«Oversendelse til inkasso»**.
2. Press **«Lag inkassopakke (JSON og CSV)»**.
3. Review the summary tiles and table, paying special attention to the **«Inkassoklar»**
   column: Norwegian `inkassoloven §§ 9–10` requires that an `inkassovarsel` has been sent
   and its 14-day payment deadline has elapsed before debt-collection transfer.
4. Press **«Last ned CSV for inkasso»** to save the UTF-8 semicolon-delimited CSV file with
   debtor org.nr., address, invoice dates, KID, remaining principal, booked fees, statutory
   default interest, and reminder history for Kravia, Kredinor, Intrum, or Svea.

## Good to know

- Mass invoicing **never auto-issues** or assigns invoice numbers; every created invoice starts
  as a safe draft (`utkast`) so you retain full control before booking revenue and VAT.
- Automatic purring follows the exact same statutory rules as single-invoice reminders: at
  most two fee-bearing notices per invoice and at least 14 days between them. See
  [Send a payment reminder or inkassovarsel](https://myntos.no/llms/help/invoices/send-a-payment-reminder.md).
  When automatic email sending is enabled, Myntos sends to the last invoice email recipient
  or falls back to the customer's saved «E-post (faktura)» so invoices delivered by EHF or
  share link can also receive email reminders.
- If a fee or interest voucher from a reminder run was posted by mistake, reverse its voucher
  under «Bilag» or «Bokfør». If a claim becomes permanently uncollectible, write it off
  under «Faktura»:
  [Write off an unpaid invoice (tap på fordring)](https://myntos.no/llms/help/invoices/write-off-an-unpaid-invoice.md).

## Related

- [Share an invoice or quote through the customer portal, download a pakkseddel, or send by EEA email](https://myntos.no/llms/help/invoices/share-invoice-and-quote-portal.md)
- [Send a payment reminder or inkassovarsel](https://myntos.no/llms/help/invoices/send-a-payment-reminder.md)
- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- [Set up recurring invoices](https://myntos.no/llms/help/invoices/set-up-recurring-invoices.md)
- An agent with a key can manage customer groups, generate mass draft invoices, run the
  purring plan, and build inkasso bundles through the API:
  [myntos-utsendelse](https://myntos.no/llms/skills/myntos-utsendelse.md)
