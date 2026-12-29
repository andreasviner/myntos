---
title: Record and apply a supplier prepayment
description: How a person records an advance payment or deposit paid to a supplier on account 1480 or 1570 under Forskuddsbetalinger on /leverandorfaktura/, applies it against the final supplier invoice, or reverses it. Use when someone asks how to book forskuddsbetaling til leverandør in Myntos.
pages: /leverandorfaktura/
skill: myntos-leverandorfaktura
---

# Record and apply a supplier prepayment

When you pay a deposit or advance to a supplier before receiving the final
invoice, you should not deduct VAT or expense the purchase yet. Under
«Forskuddsbetalinger» on `/leverandorfaktura/`, Myntos books the advance as a
balance-sheet receivable (`1480` or `1570`) and later offsets it cleanly against
the supplier invoice on `2400`.

## They might ask

- «Hvordan bokfører jeg forskuddsbetaling eller depositum til en leverandør?»
- «Hvordan avregner jeg et forskudd mot leverandørfakturaen når den kommer?»
- «Hvorfor føres forskudd til leverandør uten mva på 1480?»
- «Hvordan reverserer jeg en forskuddsbetaling til leverandør?»
- "How do I record and apply a supplier prepayment in Myntos?"

## Before they start

- Creating, applying, or reversing supplier prepayments requires «Medlem», «Regnskapsfører»,
  «Administrator», or «Eier».
- The supplier must exist in your register (or be added under «Ny leverandør» /
  `/parter/`).
- The payment date and offset date must be in an open month and financial year.

## Steps

### Record the prepayment

1. Open `https://myntos.no/leverandorfaktura/` and click «Forskuddsbetalinger»
   at the top (or scroll to the «Forskuddsbetalinger» card).
2. Choose «Leverandør», «Betalingsdato», and enter «Beløp (NOK, uten mva)».
3. Select «Forskuddskonto» («1480 Forskuddsbetaling til leverandører» for goods
   and inventory, or «1570 Andre kortsiktige fordringer / forskudd leverandører»
   for services/other prepayments) and «Betalt fra konto» (typically `1920`).
4. Optionally add «Referanse / ordre (valgfritt)» and «Beskrivelse (valgfritt)»,
   then press «Registrer forskuddsbetaling». Myntos books Debit `1480`/`1570` /
   Credit `1920` without VAT and shows the open amount in «Åpne
   forskuddsbetalinger (1480 / 1570)».

### Apply the prepayment when the invoice arrives

1. Register the supplier invoice as usual under «Registrer leverandørfaktura»
   (with the full amount and VAT codes from the invoice).
2. Scroll to «Forskuddsbetalinger», find the open prepayment for that supplier,
   and press «Avregn mot faktura».
3. Choose the invoice under «Leverandørfaktura (samme leverandør)», confirm
   «Avregningsdato» and «Beløp (NOK)», and press «Bokfør avregning». Myntos
   books Debit `2400` / Credit `1480`/`1570` and reduces the remaining payable
   on the supplier invoice.
4. If the invoice is larger than the prepayment, pay only the remaining balance
   on the invoice card.

### Reverse a prepayment

- On an unapplied prepayment, press «Reverser forskudd» and enter a short reason
  (at least 5 characters). If the prepayment has already been applied to an
  invoice, reverse the offset first.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Ingen åpne fakturaer fra samme leverandør» under «Avregn mot faktura» | The final supplier invoice has not been registered yet, or was registered under a different supplier | Register the supplier invoice under the exact same «Leverandør» first |
| VAT was charged on the supplier's prepayment request | Under Norwegian VAT rules, input VAT is generally deducted on the actual invoice/delivery, not an informal deposit | Book the advance without VAT on `1480`/`1570`, then book the full VAT on the final «Leverandørfaktura» |

## Good to know

- One prepayment can be split across multiple invoices from the same supplier by
  adjusting «Beløp (NOK)» when pressing «Avregn mot faktura».
- Always pay the supplier from the same currency or convert to NOK on the
  payment date so the `1480`/`1570` balance clears cleanly.

## Related

- [Register a supplier invoice](https://myntos.no/llms/help/invoices/register-a-supplier-invoice.md)
- [Pay a supplier invoice](https://myntos.no/llms/help/invoices/pay-a-supplier-invoice.md)
- [Reverse a supplier invoice](https://myntos.no/llms/help/invoices/reverse-a-supplier-invoice.md)
- An agent with a key can record and apply supplier prepayments through the API:
  [myntos-leverandorfaktura](https://myntos.no/llms/skills/myntos-leverandorfaktura.md)
