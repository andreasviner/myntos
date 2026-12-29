---
title: Pay a supplier invoice from a bank line
description: How a person settles an unpaid supplier invoice directly from an outgoing bank line on the Bankavstemming page in Myntos, using «Før som betaling av leverandørfaktura …» when Myntos matches the line by KID, amount, invoice number or supplier name. Use when someone asks how to match an outgoing bank payment against an open supplier bill on account 2400.
pages: /bank/
skill: myntos-bank
---

# Pay a supplier invoice from a bank line

When a supplier invoice was booked as unpaid onto account 2400
(Leverandørgjeld), the outgoing bank line on «Bankavstemming» should settle
that open bill rather than book the cost a second time. Myntos automatically
suggests matching open supplier invoices on unmatched outgoing lines based on
KID, remaining amount, invoice number and supplier name. Pressing «Før som
betaling av leverandørfaktura …» posts debit 2400 / credit 1920 with the bank's
exact date and amount and reconciles the line in one step.

## They might ask

- «Hvordan avstemmer jeg en betaling mot en ubetalt leverandørfaktura i banken?»
- «Skal jeg føre en betalt leverandørfaktura som nytt bilag under Bankavstemming?»
- "How do I match an outgoing bank line to an unpaid supplier bill in Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- The supplier invoice is already registered under «Leverandørfakturaer»
  (`https://myntos.no/leverandorfaktura/`) and is still open («Ubetalt»,
  «Delvis betalt» or «Forfalt»).
- The camt.053 bank statement containing the outgoing payment has been imported
  under «Bankavstemming».

## Steps

1. Open «Bankavstemming» (`https://myntos.no/bank/`).
2. Under «Ikke avstemt», find the outgoing payment line.
3. Look at the suggested open supplier invoice («Trolig leverandørfaktura» or
   «Mulig leverandørfaktura») showing the invoice number, supplier, due date,
   outstanding amount and why it matched.
4. Press «Før som betaling av leverandørfaktura …».
5. Confirm the dialog and press OK.
6. The bank line moves to reconciled («Ført fra denne linjen som bilag …»),
   and on «Leverandørfakturaer» the bill updates to «Betalt» (or «Delvis
   betalt» for a partial payment).

Do not press «Før som nytt bilag» on a line that pays an already booked
supplier invoice, or the cost and VAT would be counted twice.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No supplier invoice suggestion appears | The bill was not registered yet, was already marked paid, or its amount is lower than the bank line | Check «Leverandørfakturaer»; if the payment was already registered by hand, press «Bekreft» on the suggested payment voucher instead |
| «beløpet (…) er høyere enn det som står igjen …» | The bank line is larger than the open balance on that invoice (for instance one batch payment covering two bills) | Press «Flere valg» → «Fordel på flere fakturaer» on the bank line ([Match one bank line to multiple invoices](https://myntos.no/llms/help/bank/match-one-bank-line-to-multiple-invoices.md)), or register each invoice's payment under «Leverandørfakturaer» |
| «Vi fikk ikke ført betalingen.» | Something went wrong and nothing was posted | Reload the page and try again |

## Good to know

- To undo a payment posted from a bank line, reverse the payment voucher under
  «Bokfør» and press «Fjern avstemmingen» on the bank line. The supplier
  invoice becomes open again automatically.

## Related

- [Pay a supplier invoice](https://myntos.no/llms/help/invoices/pay-a-supplier-invoice.md)
- [Handle an invoice payment in the bank](https://myntos.no/llms/help/bank/handle-an-invoice-payment-in-the-bank.md)
- An agent with a key can do this through the API:
  [myntos-bank](https://myntos.no/llms/skills/myntos-bank.md)
