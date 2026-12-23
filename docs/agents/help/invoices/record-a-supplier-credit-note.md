---
title: Record a supplier credit note
description: How to book a supplier credit note (leverandørkreditnota) in Myntos depending on whether the original supplier bill is unpaid on 2400 (Leverandørfakturaer) or was already booked directly against bank on Bokfør (KONTANT). Use when someone asks how to register or post a credit note received from a supplier.
pages: /leverandorfaktura/ /kontantstrom/
skill: myntos-leverandorfaktura
---

# Record a supplier credit note

A credit note from a supplier (leverandørkreditnota) reduces a cost and input
VAT. Where you book it depends on how the original purchase was entered so
account `2400` (Leverandørgjeld) never ends up with a stray negative balance.

## They might ask

- «Hvordan fører jeg en kreditnota fra en leverandør?»
- «Hvordan registrerer jeg en leverandørkreditnota i Myntos?»
- «Fakturaen er redusert med en kreditnota så vi bare skal betale restbeløpet»
- "How do I book a supplier credit note in Myntos?"

## Before they start

- The role «Medlem», «Administrator» or «Eier».
- Check whether the original invoice was booked as an unpaid bill under
  «Leverandørfakturaer» (`2400`) or directly against bank under «Bokfør»
  (`KONTANT`, `1920`).

## Steps

### Case 1: Original invoice is unpaid under «Leverandørfakturaer» (2400)

1. Open «Leverandørfakturaer» (`https://myntos.no/leverandorfaktura/`).
2. Under «Registrer leverandørfaktura», tick «Dette er en leverandørkreditnota».
3. Pick the same supplier, enter the credit note number, date, cost category,
   VAT code (matching the original bill, or `0` if not VAT-registered), and
   positive gross amount.
4. Press «Registrer kreditnota». Myntos debits `2400` and credits the cost
   account (and `2710` if VAT applies).
5. When paying the remaining balance, register only the actual bank transfer
   against the original invoice.

### Case 2: Original purchase was booked directly on «Bokfør» (1920)

- **If the original bill was not paid in full (only the reduced net amount
  leaves the bank):** Open «Bokfør» (`https://myntos.no/kontantstrom/`), click
  «Rediger» on the original payment, update the amount to what was actually
  paid (or click «Reverser» and re-enter under «Leverandørfakturaer»), and
  attach both the invoice and the credit note.
- **If the full amount was already paid and the supplier refunds money to the
  bank:** Book the refund against `1920` (debit `1920`, credit the cost
  account with the matching VAT code) instead of booking onto `2400`.

## Good to know

- Never book the same supplier credit note both under «Leverandørfakturaer»
  and as a manual voucher on «Manuelt bilag»: that counts the reduction twice.
- Do not book a supplier credit note onto `2400` if there is no matching
  supplier invoice on `2400`: that leaves a negative balance on `2400`.
- A supplier credit note on `2400` reduces the open balance total, while
  offsetting («avregne») a supplier credit note directly against an open
  supplier invoice is not yet a separate button in Myntos.

## Related

- [Register a supplier invoice](https://myntos.no/llms/help/invoices/register-a-supplier-invoice.md)
- [Reverse a supplier invoice](https://myntos.no/llms/help/invoices/reverse-a-supplier-invoice.md)
- [Correct a payment](https://myntos.no/llms/help/payments/correct-a-payment.md)
- An agent with a key can do this through the API:
  [myntos-leverandorfaktura](https://myntos.no/llms/skills/myntos-leverandorfaktura.md)
