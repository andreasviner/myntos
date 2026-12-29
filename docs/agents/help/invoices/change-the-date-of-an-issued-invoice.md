---
title: Change the date of an issued invoice
description: How a person changes the invoice date (fakturadato) of an already-issued sales invoice in Myntos using the automatic credit note and replacement invoice flow on the Faktura page. Use when someone asks how to change or fix the date on an invoice they already issued.
pages: /faktura/
skill: myntos-faktura
---

# Change the date of an issued invoice

Under Norwegian bookkeeping law (bokføringsforskriften § 5-2-7), an issued
invoice can never be overwritten in place. When only the date needs to be
corrected, Myntos handles the full compliant bookkeeping automatically in the
background: it issues a full credit note (kreditnota) dated today (per GBS 1),
issues a replacement invoice with the chosen invoice date, and transfers any
already-recorded customer payments onto the new invoice via account 1500
without touching bank reconciliation (account 1920).

## They might ask

- «Hvordan endrer jeg fakturadato på en faktura som allerede er utstedt?»
- «Jeg fikk feil dato på fakturaen»
- «Kan jeg tilbakedatere en faktura i Myntos?»
- "How do I change the invoice date on an issued invoice in Myntos?"

## Before they start

- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or «Eier». A «Leser» or «Revisor» cannot change dates.
- The invoice must be an issued sales invoice (`faktura`) that has not been
  credited (in full or in part), written off as bad debt, or charged reminder
  fees.
- Both today's period (for the credit note) and the target invoice date's
  period must be open (not locked under «Periodelås» and not in a closed
  financial year).

## Steps

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`) and switch to
   the «Fakturaer» tab.
2. Click the issued invoice in the list to open its detail view.
3. Click «Endre dato» next to «Fakturadato» under «Dokument og betaling» (or
   click «Endre fakturadato» in the action bar at the top of the detail card).
4. Under «Endre fakturadato», choose «Ny fakturadato».
   - During the first 15 Norwegian business days of a month, a shortcut button
     «Bruk … (siste dag i forrige måned)» lets them pick the last day of the
     preceding month (per bokføringsforskriften § 5-1-3).
   - Directly below the date field, Myntos shows which credit note number and
     replacement invoice number will be created (and notes that if the original
     invoice was never sent to the customer, only the new invoice needs to be
     sent).
   - Read any warnings carefully if they appear (for example backdating beyond
     § 5-1-3, GBS 1 cross-month notes, already-filed VAT periods, or a reminder
     to resend both documents if the invoice was already sent to the customer).
5. Optionally expand «Avansert og regnskapsdetaljer» if they want to adjust
   «Forfallsdato» (shifted automatically using the original payment terms),
   «Leveringsdato», or add a «Merknad på kreditnotaen (valgfritt)», or inspect
   «Regnskapsføring i bakgrunnen» («Kreditnota (bakgrunn)», «Ny faktura», and
   automatic «Innbetalinger» transfer).
6. Press «Endre fakturadato». This step is irreversible: Myntos posts the
   credit note, replacement invoice, and any payment transfer atomically, then
   opens the new invoice with a summary banner.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Endre dato» or «Endre fakturadato» button | The invoice is a draft, credit note, already credited, written off, or the role is «Leser» or «Revisor» | For a draft, open «Endre» and edit «Fakturadato» directly |
| «Perioden … er låst» | Either today's month or the target month is locked | Unlock the period under «Periodelås» first, if permitted |
| «Regnskapsåret … er lukket» | The target year is closed | Reopen the year under «Årsavslutning» first |
| Warning about «bokføringsforskriften § 5-1-3» | New sales documents should normally be dated today, or on the last day of the preceding month within the first 15 business days | If the invoice was actually issued earlier in another program, credit the Myntos invoice and book the original PDF under «Bokfør» (`/kontantstrom/`) or «Hent regnskapet fra et annet program» (`/tidligere-program/`) instead |

## Good to know

- Under GBS 1 (*Kreditnota*) and bokføringsforskriften § 5-2-7, the background
  credit note always carries today's date. If the original invoice was issued
  in the same month, the original and credit note cancel to 0 kr in that month.
- If the original invoice was already sent by EHF, email, or a share link, the
  replacement invoice has a new invoice number and a new KID, so both the
  credit note and the new invoice must be sent to the customer.
- When creating a new invoice, «Fakturadato» can also be chosen before issuing
  under «Levering og betaling».

## Related

- [Change the due date of an unpaid invoice](https://myntos.no/llms/help/invoices/change-the-due-date-of-an-unpaid-invoice.md)
- [Correct an issued invoice](https://myntos.no/llms/help/invoices/correct-an-issued-invoice.md)
- [Credit an invoice](https://myntos.no/llms/help/invoices/credit-an-invoice.md)
- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- An agent with a key can preview and run this through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
