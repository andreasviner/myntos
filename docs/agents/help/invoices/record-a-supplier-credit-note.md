---
title: Record a supplier credit note
description: How to book a supplier credit note (leverandørkreditnota) in Myntos, offset it directly against an unpaid supplier invoice on 2400 («Avregn mot faktura») or reverse an offset («Reverser avregning»), or handle a credit note when the original purchase was booked directly on Bokfør (KONTANT). Use when someone asks how to register, post, or offset a credit note received from a supplier.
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
- «Hvordan avregner jeg en leverandørkreditnota mot en ubetalt leverandørfaktura?»
- "How do I book and offset a supplier credit note against a supplier invoice in Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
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
5. **Offset the credit note against the unpaid supplier invoice:** click
   **«Avregn mot faktura»** on the open supplier credit note row, pick the
   unpaid supplier invoice from the same supplier and currency, confirm the
   offset amount (defaults to the maximum eligible amount) and date, and submit.
   Myntos posts a zero-cash, VAT-free offset voucher on `2400` in journal
   `KJOP`, immediately reducing the open balance on both the credit note and
   the supplier invoice so only the remaining net amount stays payable.
6. If an offset was applied to the wrong invoice or amount, press
   **«Reverser avregning»** and enter a written reason (at least 5 characters)
   to post a mirrored reversal voucher and reopen both documents automatically.
7. When paying any remaining balance on the invoice, register only the actual
   bank transfer against the invoice.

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
- **Offsetting on `2400` («Avregn mot faktura»):** Both documents must belong
  to the same supplier and currency. Offsetting posts an immutable zero-cash
  voucher in journal `KJOP` (and automatically books any realized FX carrying
  difference to `8060`/`8160` for foreign-currency bills). To undo a mistake,
  use **«Reverser avregning»** rather than reversing the invoice first (a
  document with active offsets cannot be reversed until its offsets are
  reversed).

## Related

- [Register a supplier invoice](https://myntos.no/llms/help/invoices/register-a-supplier-invoice.md)
- [Reverse a supplier invoice](https://myntos.no/llms/help/invoices/reverse-a-supplier-invoice.md)
- [Correct a payment](https://myntos.no/llms/help/payments/correct-a-payment.md)
- An agent with a key can do this through the API:
  [myntos-leverandorfaktura](https://myntos.no/llms/skills/myntos-leverandorfaktura.md)
