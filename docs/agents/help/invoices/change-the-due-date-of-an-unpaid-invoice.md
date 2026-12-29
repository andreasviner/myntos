---
title: Change the due date of an unpaid invoice
description: How a person updates the payment due date (forfallsdato) on an unpaid, partially paid, or overdue issued invoice on the Faktura page in Myntos without issuing a credit note. Use when someone asks how to extend a customer's due date or fix a mistyped due date on an already-issued invoice.
pages: /faktura/
skill: myntos-faktura
---

# Change the due date of an unpaid invoice

When an issued sales invoice is unpaid, partially paid, or overdue and only the
payment deadline (`forfallsdato`) needs to change, Myntos lets you update the
due date directly without crediting and re-issuing the invoice. Revenue, VAT
period, posted ledger vouchers, frozen EHF XML, and the archived original PDF
in the bilag archive remain untouched.

## They might ask

- «Hvordan endrer jeg forfallsdato på en ubetalt faktura?»
- «Kunden bad om utsatt forfall, må jeg kreditere fakturaen?»
- «Jeg skrev feil forfallsdato på fakturaen»
- "How do I change the due date on an unpaid or overdue invoice in Myntos?"

## Before they start

- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or «Eier». A «Leser» or «Revisor» cannot change due dates.
- The invoice must be an issued sales invoice (`faktura`) with an open balance
  («Ubetalt», «Delvis betalt», or «Forfalt»). Paid, fully credited, or
  written-off invoices and credit notes cannot have their due date changed.

## Steps

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`) and switch to
   the «Fakturaer» tab.
2. Click the unpaid or overdue invoice in the list to open its detail card.
3. Under «Dokument og betaling», next to «Forfallsdato», click «Endre forfallsdato».
4. Pick the new «Ny forfallsdato» (must be on or after the invoice date) and
   click «Lagre».
5. Myntos updates the due date immediately, refreshes overdue status and
   cash-flow/aging figures, and prints the updated due date if you download a
   fresh PDF copy for the customer.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Endre forfallsdato» button | The invoice is a draft, credit note, paid, credited, written off, or the role is «Leser» or «Revisor» | For a draft, open «Endre» and edit «Forfallsdato» directly |
| «Ny forfallsdato … kan ikke være før fakturadato» | The chosen due date is earlier than the invoice date | Pick a date on or after «Fakturadato», or change the invoice date instead |
| «Ny forfallsdato … er den samme som dagens forfallsdato» | The selected date matches the current due date | Pick a different date |

## Good to know

- Updating «Forfallsdato» does not change «Fakturadato», line items, VAT, or
  the posted `SALG` voucher, and does not resend an EHF invoice. If the
  customer needs an updated copy, download the PDF from the detail card and
  send it to them.
- If «Fakturadato» itself is wrong, use «Endre fakturadato» instead (which
  handles the statutory credit note and replacement invoice automatically).

## Related

- [Change the date of an issued invoice](https://myntos.no/llms/help/invoices/change-the-date-of-an-issued-invoice.md)
- [Send a payment reminder](https://myntos.no/llms/help/invoices/send-a-payment-reminder.md)
- [View and download an invoice](https://myntos.no/llms/help/invoices/download-an-invoice.md)
- An agent with a key can update the due date through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
