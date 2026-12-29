---
title: Pay a supplier invoice
description: How a person records a full or partial payment of an unpaid supplier invoice (or refund of a supplier credit note) on the Leverandørfakturaer page in Myntos. Use when someone asks how to mark a supplier bill as paid or record a part payment against account 2400.
pages: /leverandorfaktura/
skill: myntos-leverandorfaktura
---

# Pay a supplier invoice

Registering a payment on a supplier invoice posts a voucher that debits account
2400 (Leverandørgjeld) and credits bank (1920) or cash (1900), with no extra
VAT lines because input VAT was already booked on the invoice date. Payment
status («Ubetalt», «Delvis betalt», «Forfalt», «Betalt») is always derived from
account 2400, never stored separately.

## They might ask

- «Hvordan registrerer jeg at jeg har betalt en leverandørfaktura?»
- «Hvordan delbetaler jeg en regning fra leverandør?»
- «Hvordan markerer jeg en leverandørfaktura som betalt?»
- "How do I mark a supplier bill as paid in Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- The payment has actually left the bank account (Myntos refuses future
  payment dates).
- If they import camt.053 bank statements under «Bankavstemming», they can
  also settle the supplier invoice directly from the outgoing bank line: see
  [Pay a supplier invoice from a bank line](https://myntos.no/llms/help/bank/pay-a-supplier-invoice-in-the-bank.md).

## Steps

1. Open «Leverandørfakturaer» (`https://myntos.no/leverandorfaktura/`).
2. Under the «Ubetalte» or «Forfalte» tab, find the supplier invoice.
3. Press «Registrer betaling» (or «Registrer tilbakebetaling» on a supplier
   credit note).
4. Fill in «Betalingsdato» (the date the money left the bank), «Beløp (NOK)»
   (pre-filled with the remaining balance; lower it for a part payment), and
   «Betalt via» («Bank (1920)» or «Kontant (1900)»).
5. Press «Bokfør betaling». The voucher is posted immediately and the invoice
   moves to «Betalt» (or «Delvis betalt» if an amount remains).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «betalingsdatoen kan ikke ligge fram i tid» | «Betalingsdato» is after today | Wait until the bank has executed the payment, then register it |
| «beløpet (…) er høyere enn det som står igjen …» | The amount exceeds the remaining balance | Enter at most the remaining balance on the invoice and book any excess separately |
| «leverandørfakturaen er allerede betalt i sin helhet» | Nothing remains open on the invoice | Check the payment list on the invoice card |
| «leverandørfaktura … krever godkjent attestering før betaling» | The company has an active payment-blocking approval rule matching this invoice | Press «Send til attestering» on the invoice card and wait until it is «Godkjent» under «Attestering» |
| No «Registrer betaling» button | The invoice is already paid or reversed, or their role is «Leser» | Check the status badge on the invoice card |

## Good to know

- To undo a payment recorded by mistake, reverse the payment voucher under
  «Bokfør» (`https://myntos.no/kontantstrom/`): see
  [Reverse a payment](https://myntos.no/llms/help/payments/reverse-a-payment.md).
  The supplier invoice automatically becomes open again.

## Related

- [Register a supplier invoice](https://myntos.no/llms/help/invoices/register-a-supplier-invoice.md)
- [Set up and use approval flows (attestering)](https://myntos.no/llms/help/invoices/set-up-approval-flow.md)
- [Pay a supplier invoice from a bank line](https://myntos.no/llms/help/bank/pay-a-supplier-invoice-in-the-bank.md)
- An agent with a key can do this through the API:
  [myntos-leverandorfaktura](https://myntos.no/llms/skills/myntos-leverandorfaktura.md)
