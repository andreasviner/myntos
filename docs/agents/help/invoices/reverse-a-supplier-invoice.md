---
title: Reverse a supplier invoice
description: How a person reverses an unpaid supplier invoice on the Leverandørfakturaer page in Myntos when it was entered with the wrong amount, date, supplier or VAT code. Use when someone asks how to delete, cancel or correct a supplier invoice in Myntos.
pages: /leverandorfaktura/
skill: myntos-leverandorfaktura
---

# Reverse a supplier invoice

Posted supplier invoices cannot be edited or deleted under bokføringsloven. To
undo or correct one entered by mistake, reverse it on «Leverandørfakturaer»:
Myntos posts a mirrored reversal voucher in the same period so the original and
reversal net to zero, and then a corrected invoice can be registered.

## They might ask

- «Hvordan sletter eller retter jeg en leverandørfaktura?»
- «Hvordan reverserer jeg en leverandørfaktura som ble ført feil?»
- "How do I cancel or fix a supplier bill in Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- The financial year of the invoice must be open.
- **No ordinary bank/cash payments may still stand on the invoice.** If a
  bank or cash payment was already registered, reverse the payment voucher
  first under «Bokfør»
  ([Reverse a payment](https://myntos.no/llms/help/payments/reverse-a-payment.md)).
  Automatic prepayment offset vouchers created when booking a prepaid incoming
  EHF invoice are reversed automatically together with the supplier invoice.

## Steps

1. Open «Leverandørfakturaer» (`https://myntos.no/leverandorfaktura/`).
2. Find the unpaid supplier invoice under «Ubetalte», «Forfalte» or «Alle».
3. Press «Reverser» on the invoice card.
4. Read the confirmation dialog and press OK.
5. The invoice's status changes to «Reversert» (visible under the «Alle» tab)
   and the reversal voucher is posted in the same period.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Reverser» button on an invoice that has payments | Standing payments exist against account 2400 | Reverse the payment voucher(s) under «Bokfør» first, then return here and press «Reverser» |
| «regnskapsåret … er avsluttet» | The invoice's financial year is closed | Reopen the year under «Årsavslutning» before reversing |

## Good to know

- Both the original purchase voucher and the reversal stay in the bilagsjournal
  under «Bilag» for audit trail compliance.

## Related

- [Register a supplier invoice](https://myntos.no/llms/help/invoices/register-a-supplier-invoice.md)
- [Reverse a payment](https://myntos.no/llms/help/payments/reverse-a-payment.md)
- An agent with a key can do this through the API:
  [myntos-leverandorfaktura](https://myntos.no/llms/skills/myntos-leverandorfaktura.md)
