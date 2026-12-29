---
title: Refund a credit note
description: How a person books a bank or cash refund paid back to a customer against an issued credit note (kreditnota) using «Registrer utbetaling / refusjon» on the Faktura page in Myntos, and how to reverse a refund entered by mistake. Use when someone asks how to pay back a credited invoice, refund a credit note, or clear a negative customer balance on account 1500.
pages: /faktura/
skill: myntos-faktura
---

# Refund a credit note

When a customer has already paid an invoice that is later credited (in full or
in part), the credit note credits account 1500 (kundefordringer), leaving a
credit balance owed back to the customer. Once the company transfers the refund
from the bank, register it directly on the credit note so 1500 and the customer
sub-ledger balance back to zero.

## They might ask

- «Hvordan bokfører jeg tilbakebetaling av en kreditnota?»
- «Kunden hadde allerede betalt fakturaen før jeg krediterte den»
- «Hvordan registrerer jeg refusjon til kunden?»
- "How do I book a refund on a credit note in Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- The credit note has been issued:
  [Credit an invoice](https://myntos.no/llms/help/invoices/credit-an-invoice.md).
- The money has actually left the company's bank account (or cash till): read
  the date and amount off the bank statement. Never register a refund before it
  has been paid.

## Steps

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`) and switch to
   the «Fakturaer» tab.
2. In «Utstedte fakturaer og utkast», find the issued credit note (status «Kreditnota» or
   «Kreditnota (delvis utbetalt)»).
3. Press «Registrer utbetaling / refusjon» on its row. A card opens titled
   «Utbetaling / refusjon på kreditnota … til …», showing «Kreditnota totalt»,
   «Allerede utbetalt» and «Gjenstår å utbetale».
4. Fill in:
   - «Dato»: the day the refund was transferred (cannot be after today).
   - «Utbetalt beløp (kr)» (or «Utbetalt i NOK» on a foreign-currency credit
     note): prefilled with the remaining refundable amount. Enter a smaller
     amount for a partial refund.
   - «Utbetalt fra»: «Bankkontoen (1920)» or «Kontanter (1900)».
   - On a foreign-currency credit note, «Avregnet beløp i <valuta>» defaults to
     the full remaining foreign balance; any NOK currency difference is booked
     automatically to **8060 Valutagevinst** (if fewer NOK left the bank than
     carried on 1500) or **8160 Valutatap** (if more NOK left the bank).
5. Press «Registrer utbetaling / refusjon». Myntos posts an immutable voucher
   (debit 1500 with the customer and linked to the credit note, credit 1920 or
   1900, VAT-free). The status updates to «Kreditnota (utbetalt)» or
   «Kreditnota (delvis utbetalt)».
6. Press «Lukk» to close the card.

## Undo a refund registered by mistake

A posted refund voucher cannot be edited or deleted; reverse it instead.

1. Click the credit note row to open its detail card (or press «Utbetalinger» /
   «Registrer utbetaling / refusjon» on a partially refunded credit note).
2. Under «Registrerte utbetalinger», press «Reverser» beside the wrong entry
   and confirm.
3. Myntos posts a reversing voucher that restores the credit note's refundable
   balance automatically. Register the correct refund afterwards.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Registrer utbetaling / refusjon» on the row | The document is a draft or a sales invoice (not an issued credit note), is already refunded in full, or their role is «Leser» | Credit the invoice first, or click the credit note row and open «Utbetalinger» in the detail card to view or reverse an existing refund |
| «det står … igjen å utbetale på kreditnota …» | Cumulative refunds cannot exceed the credit note total | Enter an amount within «Gjenstår å utbetale» |
| «datoen … er fram i tid» | The date is after today | Use the date the money left the bank |
| «regnskapsåret … er avsluttet» | The refund date falls in a closed year | Reopen the year under «Årsavslutning» or use the actual date in the open year |

## Related

- [Credit an invoice](https://myntos.no/llms/help/invoices/credit-an-invoice.md)
- [Register a payment on an invoice](https://myntos.no/llms/help/invoices/register-a-payment-on-an-invoice.md)
- [Invoice in a foreign currency](https://myntos.no/llms/help/invoices/invoice-in-foreign-currency.md)
- An agent with a key can register a credit-note refund through the API, if the
  person allowed it: [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
