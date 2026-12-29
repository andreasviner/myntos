---
title: Register a payment on an invoice
description: How a person records in Myntos that a customer has paid an issued invoice, in full or in part, with «Registrer innbetaling» on the Faktura page; what the statuses «Ubetalt», «Delvis betalt», «Betalt» and «Forfalt» mean; and how to mark a paid invoice as unpaid again («Marker som ubetalt») or reverse a single payment («Reverser»). Use when someone asks how to mark an invoice as paid, how to unpay an invoice marked paid by mistake, why an invoice still shows as unpaid, or why «Inn i år» on the overview is lower than the income.
pages: /faktura/
skill: myntos-faktura
---

# Register a payment on an invoice

An issued invoice is income in the books the day it is issued, and an amount
the customer owes (account 1500, kundefordringer). When the money comes, that
is a second entry: the bank account goes up and 1500 goes down. Myntos never
does this by itself on the due date, because the due date is when the money
should come, not when it came: a customer who pays late, pays part or never
pays would show as having paid. The person registers the payment when they
see it on the bank statement, with the date and amount the statement shows.

If the company has connected its bank with Open Banking (PSD2), Myntos syncs
booked bank movements automatically (and you can also press «Synkroniser bank»
above the «Utstedte fakturaer og utkast» list on the «Fakturaer» tab). Any NOK
payment whose KID and exact amount uniquely match one open NOK invoice is
settled automatically as «Betalt». For manual `camt.053` statements, partial
payments, or payments without a KID, reconcile under «Bankavstemming»:
[Handle an invoice payment in the bank](https://myntos.no/llms/help/bank/handle-an-invoice-payment-in-the-bank.md).

## They might ask

- «Hvordan markerer jeg en faktura som betalt?»
- «Hvordan markerer jeg en faktura som ubetalt igjen?»
- «Jeg markerte feil faktura som betalt, hvordan angrer jeg?»
- «Kunden har betalt, men fakturaen står fortsatt som ubetalt»
- «Kunden betalte bare en del av fakturaen»
- «Hvorfor viser «Inn i år» mindre enn inntektene?»
- "How do I mark an invoice as paid or unpaid in Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- The invoice is issued, not a draft and not credited.
- **If they already entered the payment some other way, that entry must be
  reversed first**, or the money counts twice. Before this was built, a
  payment was often entered as a manual voucher (debit 1920, credit 1500) on
  «Manuelt bilag», or as a sale under «Bokfør». Reverse it:
  [Reverse a manual voucher](https://myntos.no/llms/help/opening-balance-and-year-end/reverse-a-manual-voucher.md)
  or [Reverse a payment](https://myntos.no/llms/help/payments/reverse-a-payment.md).
  An entry recorded as a sale counted the income twice as well, so reversing
  it also corrects the income.

## Steps

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`) and switch to
   the «Fakturaer» tab.
2. In the list «Utstedte fakturaer og utkast», find the invoice. Its status pill
   shows whether it is paid: blue «Ubetalt», amber «Delvis betalt», green
   «Betalt», or red «Forfalt» (and «Delvis betalt, forfalt») when past its due
   date.
3. Press «Registrer innbetaling» on its row (or click the row and press
   «Registrer innbetaling» in the detail card). A card opens below the compact
   list, titled «Innbetaling på faktura … til …», showing «Å betale»,
   «Forfallsdato», «Betalt» and «Står igjen».
4. Fill in:
   - «Dato»: the day the money came, as the bank statement shows it. It
     cannot be after today.
   - «Beløp» (or «Betalt i NOK» on a foreign-currency invoice): filled in with
     what is left. Change it if the customer paid less; anything less is a part
     payment, and the rest stays open. On a foreign-currency invoice, also
     check «Avregnet beløp i <valuta>» if it is a partial foreign payment; any
     NOK exchange difference is booked automatically to **8060 Valutagevinst**
     (agio) or **8160 Valutatap** (disagio).
   - «Betalt til»: «Bankkontoen (1920)» for a transfer, «Kontanter (1900)» for
     cash.
   - If the customer paid more than is owed on the invoice and the excess
     should be kept as a customer advance, tick «Før overskytende beløp som
     forskudd fra kunde (konto 2900)». Account 1500 is then settled up to the
     open balance (marking the invoice «Betalt») and the excess is credited to
     **2900 Forskudd fra kunder** with the customer attached.
5. Press «Registrer innbetalingen». The page says «Faktura … er betalt.», or
   for a part payment «Innbetalingen er registrert. Det står … igjen.» The
   payment appears under «Innbetalinger» on the card, and the invoice's
   status in the list changes.
6. Press «Lukk» to close the card.

## Undo a payment registered by mistake (mark as unpaid)

A registered payment is a posted voucher and cannot be edited or deleted under
Norwegian bookkeeping law (bokføringsloven § 9); Myntos posts an offsetting
reversal voucher in the same period instead.

To mark a paid invoice as unpaid in one step:

1. Click the invoice row in «Utstedte fakturaer og utkast» to open its detail
   card.
2. Press «Marker som ubetalt» in the action bar at the top of the detail card
   (this button also appears right beside «Lukk» in the payment card right after
   marking an invoice paid).
3. Confirm the prompt («Markere faktura … som ubetalt?»). Myntos posts an
   offsetting reversal voucher for the payment (or all standing payments), and
   the page says «Faktura … er markert som ubetalt.» The invoice returns to
   «Ubetalt» (or «Forfalt» if past its due date) immediately.

To undo a single instalment (for example on a partially paid invoice):

1. Click the invoice row to open its detail card and scroll to «Innbetalinger»
   (or open «Registrer innbetaling» on a partially paid invoice).
2. Press «Reverser» beside the wrong payment and confirm
   («Reversere innbetalingen på … fra …?»).
3. The page confirms the reversal, and the invoice is owed that amount again so
   the right payment can be registered.

The same payment can also be reversed with «Reverser» in the register under
«Bokfør», where it is listed as «Innbetaling på faktura». «Rediger» is not
offered there for it, because a corrected entry would no longer be linked to
the invoice.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Registrer innbetaling» on the row | The invoice is a draft, a credit note, credited or paid, or their role is «Leser», «Revisor» or «Salg og faktura» | A draft is issued first: [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md) |
| «det står … kr igjen på faktura …, og innbetalingen er på … kr» | The amount is more than is left and overpayment is not ticked | Either enter only what is left, or tick «Før overskytende beløp som forskudd fra kunde (konto 2900)» to book the excess as a customer advance |
| «faktura … er allerede betalt» | Nothing is left to pay | Check «Innbetalinger» on the card: it may have been registered already |
| «datoen … er fram i tid» | The date is after today | Use the date the money came |
| «regnskapsåret … er avsluttet» | The payment's year is closed | An administrator must reopen the year under «Årsavslutning» first, or the payment is dated in the open year it actually came in |
| «Skriv beløpet som kom inn, for eksempel 1 250,00.» | «Beløp» is empty, zero or not a number | Type the amount |
| «Innbetalingen ble ikke registrert.» | Something went wrong, and nothing was posted | Reload the page and try again |

## Good to know

- The payment is a voucher of type «Innbetaling på faktura», debit the bank
  (or cash), credit 1500 with the customer, and no VAT: the VAT was counted
  when the invoice was issued.
- It counts in «Inn i år» on «Oversikt», which counts money in, not income.
  Until an invoice is paid, its amount is income but not «Inn i år».
- One invoice may be paid in as many instalments as the customer likes. Each
  is its own voucher.
- An invoice credited after it was paid shows «Kreditert», and the card still
  shows what was paid. When the company pays the customer back, register the
  refund directly on the credit note with «Registrer utbetaling / refusjon»:
  [Refund a credit note](https://myntos.no/llms/help/invoices/refund-a-credit-note.md).
- **Invoices brought over from a previous program (SAF-T / opening balance):**
  Unpaid invoices imported via SAF-T or entered as open items on account 1500
  in «Inngående balanse» are not listed under «Faktura». When the customer pays
  one of those invoices, settle it directly on «Bankavstemming» (`/bank/`)
  using «Kundefordring (innbetaling, konto 1500)» (or the automatic 1-click
  «Åpen kundefordring (konto 1500)» suggestion), under «Bokfør»
  (`/kontantstrom/`), or on «Manuelt bilag»
  (`https://myntos.no/manuelt-bilag/`): **Debet 1920** (bank) and **Kredit
  1500** (kundefordringer) with the customer selected and **no VAT**. Never
  book it as a new sale under «Bokfør», or the income will be counted twice.

## Related

- [Invoice in a foreign currency](https://myntos.no/llms/help/invoices/invoice-in-foreign-currency.md)
- [Refund a credit note](https://myntos.no/llms/help/invoices/refund-a-credit-note.md)
- [Use a KID on an invoice](https://myntos.no/llms/help/invoices/use-a-kid-on-an-invoice.md)
- [Read the overview](https://myntos.no/llms/help/overview/read-the-overview.md)
- An agent with a key can register a payment through the API, if the person
  allowed it: [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
