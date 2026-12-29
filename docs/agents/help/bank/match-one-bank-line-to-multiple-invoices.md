---
title: Match one bank line to multiple invoices
description: How to settle several open customer invoices (account 1500) from one incoming bank line, or several open supplier invoices (account 2400) from one outgoing bank line, in a single balanced voucher using «Fordel på flere fakturaer» on the Bankavstemming page in Myntos. Use when a customer pays multiple invoices in one transfer or you paid several supplier bills in one bank payment.
pages: /bank/
skill: myntos-bank
---

# Match one bank line to multiple invoices

When a customer pays two or more invoices in a single bank transfer, or you pay
several supplier invoices in one outgoing payment, «Fordel på flere fakturaer»
on the bank line posts one balanced multi-line payment voucher (one bank line
on 1920 and one settlement line on 1500 or 2400 per invoice, each carrying its
own customer or supplier) and reconciles the bank line in the same step.

## They might ask

- «Kunden betalte tre fakturaer i samme overføring, hvordan fører jeg det?»
- «Hvordan avstemmer jeg en banklinje mot flere leverandørfakturaer?»
- «Kan jeg dele en innbetaling på flere åpne fakturaer samtidig?»
- "How do I match one bank transaction against multiple invoices in Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- An unmatched bank line under «Bevegelser på kontoen» on «Bankavstemming»
  (`https://myntos.no/bank/`).
- The customer invoices must already be issued (under «Faktura») or the
  supplier invoices already booked (under «Leverandørfakturaer») with open
  balances remaining.

## Steps

1. Open «Bankavstemming» (`https://myntos.no/bank/`) and locate the unmatched
   bank line.
2. Open «Flere valg» on the line and press «Fordel på flere fakturaer».
3. For an incoming payment, Myntos lists open customer invoices (account 1500);
   if open supplier credit notes also exist, you can switch «Hva skal gjøres
   opp?» to «Leverandørkreditnotaer (konto 2400)». For an outgoing payment,
   Myntos lists open supplier invoices (account 2400).
4. Tick each invoice covered by the transfer. Myntos pre-fills the open balance
   (or the remaining portion of the bank line), and you can adjust any row's
   amount for a partial payment.
5. Check the summary bar: «Gjenstår» must reach `0,00 kr` to the exact øre, and
   no row may exceed that invoice's open balance. If a customer overpaid
   (meaning «Gjenstår» is positive after ticking the invoice(s) they paid),
   tick «Kunden betalte … for mye – bokfør restbeløpet på egen konto» and
   choose «Restkonto for overbetaling» (default «Skylder kunden (2900 Forskudd
   fra kunder)», or e.g. «Øreavrunding (7740)» or «Annen driftsinntekt
   (3900)»).
6. Optionally enter «Beskrivelse (valgfritt)», then press «Bokfør fordeling».
7. The bank line moves to reconciled («Ført fra denne linjen som bilag …»), and
   every settled invoice updates to «Betalt» or «Delvis betalt» automatically.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Bokfør fordeling» stays disabled | The selected shares do not add up to the exact bank line amount (and overpayment booking is not enabled), or a share exceeds an invoice's open balance | Adjust the amounts until «Gjenstår» is `0,00 kr`, or tick the overpayment checkbox when the customer paid too much |
| «Ett eller flere beløp er høyere enn utestående på fakturaen.» | One row is larger than what is still owed on that invoice | Lower that row to at most the open balance shown next to the invoice |
| «Ingen ubetalte kundefakturaer å fordele på.» or «Ingen ubetalte leverandørfakturaer å fordele på.» | No open invoices exist for that direction yet | Issue the customer invoice on «Faktura» or register the supplier bill on «Leverandørfakturaer» first |
| «Måneden er låst» | The bank line's booking date falls in a locked accounting period | Unlock the month under «Periodelås og hendelseslogg» before posting |

## Good to know

- You can mix invoices across different customers (or different suppliers) on
  the same transfer: each settlement line keeps its own party so
  kundereskontro (1500) and leverandørreskontro (2400) stay reconciled to the
  øre.
- To undo the whole settlement, reverse that single payment voucher and remove
  the bank match: every invoice it settled reopens to its previous open balance
  at once. See
  [Undo a voucher posted from a bank line](https://myntos.no/llms/help/bank/undo-a-voucher-posted-from-a-bank-line.md).

## Related

- [Handle an invoice payment in the bank](https://myntos.no/llms/help/bank/handle-an-invoice-payment-in-the-bank.md)
- [Pay a supplier invoice from a bank line](https://myntos.no/llms/help/bank/pay-a-supplier-invoice-in-the-bank.md)
- An agent with a key does the same through the API:
  [myntos-bank](https://myntos.no/llms/skills/myntos-bank.md)
