---
title: Credit an invoice
description: How a person reverses an issued invoice in full or in part with a credit note (kreditnota / delkreditnota) using «Krediter» on the Faktura page in Myntos, and what that does in the books. Use when someone asks how to make a full or partial credit note, cancel an issued invoice, or reduce an amount billed by mistake.
pages: /faktura/
skill: myntos-faktura
---

# Credit an invoice

An issued invoice cannot be changed or deleted. It is corrected with a credit
note (kreditnota): a document of its own, with its own number in the same
series, that either cancels the **whole** invoice (full kreditnota) or credits
selected lines, quantities or prices (delkreditnota). Multiple partial credit
notes may be issued against the same invoice as long as their cumulative gross
total never exceeds the original invoice total. **A credit note is issued the
moment it is confirmed and cannot be undone.** If the invoice went to the
customer as EHF, the credit note goes the same way in the same press, so the
customer's accounting system updates the balance immediately.

## They might ask

- «Hvordan lager jeg en kreditnota?»
- «Kan jeg lage en delkreditnota på bare noen linjer?»
- «Hvordan kansellerer jeg en faktura?»
- «Jeg sendte fakturaen ved en feil»
- "How do I issue a full or partial credit note in Myntos?"

## Before they start

- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- The invoice is issued and still has remaining creditable balance (not already
  credited in full).

## Steps

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`) and switch to
   the «Fakturaer» tab.
2. In the list «Utstedte fakturaer og utkast», click the issued invoice to open
   its detail card, then press «Krediter».
3. The «Kreditnota» card opens, showing the original amount, any amount already
   credited and remaining creditable amount. Choose one of the two modes:
   - **«Full kreditnota (reverser hele fakturaen)»**: reverses the entire
     invoice (available when no partial credit note has been issued yet).
   - **«Delkreditnota (velg linjer, antall eller beløp)»**: adjust quantities,
     unit prices or discounts on the lines to credit, or remove lines that
     should remain billed.
4. Optionally type an explanation in «Merknad på kreditnotaen (valgfritt)». If
   the original invoice went as EHF, a notice says the credit note will be sent
   as EHF over Peppol right away.
5. Press «Utsted kreditnota».
6. The page confirms «Kreditnota … er utstedt.», and for one sent as EHF also
   «EHF-en er sendt over Peppol. Vi venter på kvittering fra kundens
   system.» The credit note appears in the list with status «Kreditnota». A
   fully credited invoice changes to «Kreditert»; a partially credited invoice
   shows the reduced remaining receivable.
7. If the invoice did not go as EHF, send the credit note the way the invoice
   went: «PDF» on its row, and send the file:
   [Send an invoice to the customer](https://myntos.no/llms/help/invoices/send-an-invoice-to-the-customer.md).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Krediter» in the detail card | The invoice is a draft, already credited in full, is itself a credit note, or their role is «Leser» or «Revisor» | A draft is deleted instead: [Delete a draft invoice](https://myntos.no/llms/help/invoices/delete-a-draft-invoice.md) |
| «fakturaen er allerede kreditert» | The invoice has already been credited in full | Nothing more to do |
| Message saying the credited amount exceeds the remaining creditable balance | The partial credit note lines total more than what remains uncredited on the invoice | Reduce quantities or prices so the gross total stays within the remaining balance |
| «Krediteringen feilet.» or another message at the top | It could not be issued | Reload the page and try again |
| «Kreditnota … er utstedt. Den ble ikke sendt som EHF: …» | The credit note is issued and in the books, but the send did not go | Read the reason; press «Send som EHF» on the credit note's row, or send its PDF: [Send an invoice to the customer](https://myntos.no/llms/help/invoices/send-an-invoice-to-the-customer.md) |

## Good to know

- The credit note is dated today, not on the invoice's date, so a VAT period
  already reported is not changed.
- It carries no KID: nothing is paid on it.
- Partial credit notes reduce the invoice's open receivable automatically, so
  payment registration and reminders reflect only what is still owed.
- If the customer has already paid more than remains after crediting, transfer
  the refund from the bank and register it directly on the credit note with
  «Registrer utbetaling / refusjon» (which debits 1500 with the customer and
  credits 1920):
  [Refund a credit note](https://myntos.no/llms/help/invoices/refund-a-credit-note.md).
  Do not register money already received as a payment on a replacement invoice:
  it came once, and registering it again would put it in the bank twice.
- To replace a wrong invoice altogether, issue a full credit note and write a
  new one:
  [Correct an issued invoice](https://myntos.no/llms/help/invoices/correct-an-issued-invoice.md).

## Related

- [Refund a credit note](https://myntos.no/llms/help/invoices/refund-a-credit-note.md)
- [Download an invoice](https://myntos.no/llms/help/invoices/download-an-invoice.md)
- An agent with a key can issue full or partial credit notes through the API,
  if the person allowed it: [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
