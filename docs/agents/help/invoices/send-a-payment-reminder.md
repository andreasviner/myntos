---
title: Send a payment reminder or inkassovarsel
description: How to issue a betalingspåminnelse, formal purring with purregebyr, or inkassovarsel with statutory forsinkelsesrente on an overdue invoice in Myntos, download the archived PDF, and understand Norwegian 14-day and fee-cap rules. Use when a customer has not paid past the due date.
pages: /faktura/
skill: myntos-purring
---

# Send a payment reminder or inkassovarsel

When an issued sales invoice is past its due date (`forfallsdato`) and still unpaid or
partially paid, Myntos can prepare a printable Norwegian **Betalingspåminnelse**,
**Purring** (with optional purregebyr), or **Inkassovarsel** (inkassoloven § 9), calculate
statutory default interest (**forsinkelsesrente**), archive the PDF for five years
(bokføringsloven § 13), and book any fee or interest directly onto the customer's
receivable.

Manual reminders created on «Faktura» are downloaded as archived PDFs to send to the
customer yourself. If you want Myntos to issue and e-mail reminders automatically on a
schedule (via EEA e-mail), enable «Automatisk purreplan» under «Innstillinger for
selskapet» → «Tilpasning» → «Purreplan» (`https://myntos.no/organisasjon/#purreplan`)
or run reminders on «Massefakturering» (`https://myntos.no/massefakturering/`,
[Run mass invoicing and automatic reminders](https://myntos.no/llms/help/invoices/run-mass-invoicing-and-auto-purring.md)).

## They might ask

- «Hvordan sender jeg purring i Myntos?»
- «Hvordan lager jeg inkassovarsel?»
- «Hvor mye kan jeg kreve i purregebyr og forsinkelsesrente?»
- «Hvor finner jeg PDF-en for en purring jeg sendte tidligere?»
- "How do I send a payment reminder on an overdue invoice?"

## Before they start

- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or
  «Eier» to issue a new reminder («Leser» and «Revisor» can still view sent
  reminders and download their PDFs).
- The invoice must be issued («Forfalt» or «Delvis betalt, forfalt»). Drafts, credit
  notes, paid, credited, and written-off invoices cannot be reminded.

## Statutory rules Myntos checks automatically

- **Betalingspåminnelse (uten gebyr)**: allowed any day after the due date. Fee is always
  `0,00 kr`; statutory interest is optional.
- **Purring (med purregebyr)** (inkassoforskriften §§ 1-2 and 1-3): a reminder fee is only
  allowed when sent at least **14 days** after the original due date and with at least a
  **14-day** new payment deadline. The fee is capped at **1/20 of the inkassosats**,
  rounded to the nearest krone (`35,00 kr` through 2025; `38,00 kr` from 2026). At most
  **two** fee-bearing notices may be sent on one invoice, at least 14 days apart.
- **Inkassovarsel (inkassoloven § 9)**: allowed earliest **14 days** after the original
  due date, must grant at least **14 days** to pay, and automatically prints the mandatory
  collection warning text on the PDF.
- **Forsinkelsesrente** (forsinkelsesrenteloven § 3): calculated daily on the remaining
  unpaid invoice principal only (never on prior fees or interest) using Finansdepartementet's
  half-yearly statutory rate.

## Steps

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`) and switch to
   the «Fakturaer» tab.
2. In the list «Utstedte fakturaer og utkast», find the overdue invoice and
   press **«Purring»** on its row (or click the invoice to open its detail card
   and press **«Purring / inkassovarsel»**). On a paid or written-off invoice,
   click the row to open its detail card and press **«Purringer»** to view
   earlier notices and download their archived PDFs.
3. A card titled «Purring og inkassovarsel for faktura …» opens below the
   compact list, showing days overdue, remaining principal, maximum legal
   purregebyr, and the current statutory interest rate.
4. Choose **«Type varsel»**:
   - «Betalingspåminnelse (uten gebyr)»
   - «Purring (med purregebyr)»
   - «Inkassovarsel (inkassoloven § 9)»
5. Check or adjust:
   - **«Purredato»**: defaults to today.
   - **«Ny forfallsdato»**: automatically set to at least 14 days ahead for purring and
     inkassovarsel.
   - **«Purregebyr (kr)»**: prefilled with the legal ceiling when eligible (or `0.00`).
   - **«Beregn forsinkelsesrente»**: tick to include daily statutory default interest.
   - **«Merknad på purringen (valgfritt)»**: optional free text printed on the PDF.
6. Review **«Forhåndsvisning av purring»**, including the new total, whether a ledger
   voucher will be booked, and (for inkassovarsel) the mandatory statutory wording.
7. Press **«Opprett betalingspåminnelse og lag PDF»**, **«Opprett purring og lag PDF»**,
   or **«Opprett inkassovarsel og lag PDF»**.
8. Under **«Sendte purringer og varsler»**, press **«Last ned PDF»** to download the
   archived notice and send it to the customer. Press **«Lukk»** when finished.

## Good to know

- When purregebyr or forsinkelsesrente is above `0,00 kr`, Myntos posts a VAT-exempt
  voucher (debit `1500 Kundefordringer`, credit `3900 Annen driftsinntekt` for fee and/or
  `8050 Renteinntekt` for interest) and attaches the reminder PDF to the voucher in
  «Bilag». The invoice's remaining amount increases by the fee and interest so registering
  the customer's payment settles everything cleanly.
- If a fee or interest reminder was booked by mistake, reverse its voucher under «Bokfør»
  or «Bilag» (see [Reverse a payment](https://myntos.no/llms/help/payments/reverse-a-payment.md)).

## Related

- [Register a payment on an invoice](https://myntos.no/llms/help/invoices/register-a-payment-on-an-invoice.md)
- [Write off an unpaid invoice (tap på fordring)](https://myntos.no/llms/help/invoices/write-off-an-unpaid-invoice.md)
- An agent with a key can preview and issue reminders through the API:
  [myntos-purring](https://myntos.no/llms/skills/myntos-purring.md)
