---
title: Convert a quote to an invoice
description: How a person converts a quote (tilbud) or order confirmation (ordrebekreftelse) into a draft sales invoice in one click on the Tilbud og ordre page in Myntos, and then checks and issues it on Faktura. Use when someone asks how to invoice an accepted quote or turn an order confirmation into a bill.
pages: /tilbud/ /faktura/
skill: myntos-tilbud
---

# Convert a quote to an invoice

Once a customer accepts a quote or order confirmation, you can turn it into a
draft sales invoice in one click. Every line, discount, VAT code, language
choice, delivery date and reference is copied over with identical totals to the
exact øre. Nothing is posted to the books until you review and issue the draft
invoice on «Faktura».

## They might ask

- «Hvordan gjør jeg om et tilbud til en faktura?»
- «Hvordan fakturerer jeg en ordrebekreftelse i Myntos?»
- «Blir fakturaen sendt med en gang når jeg gjør om et tilbud?»
- "How do I convert a quote or order confirmation to an invoice in Myntos?"

## Before they start

- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or
  «Eier» (converting creates a sales invoice draft, so «Tilbud og ordre»,
  «Leser» and «Revisor» cannot convert quotes).
- A quote or order confirmation on «Tilbud og ordre» with at least one line,
  whose status is not «Avslått» or already «Fakturert».
- To **issue** the resulting draft invoice afterwards, the company needs a bank
  account under «Innstillinger for selskapet»
  ([Add a bank account](https://myntos.no/llms/help/company-and-access/add-a-bank-account.md)).

## Steps

1. Open the company menu at the top right and select «Tilbud og ordre»
   (`https://myntos.no/tilbud/`).
2. Find the quote or order confirmation in «Oversikt over tilbud og ordrer».
3. Press «Opprett fakturautkast →» on the row.
4. Myntos creates a draft sales invoice, sets the quote's status to «Fakturert»
   and shows a green confirmation banner at the top of the page.
5. Press «Åpne fakturautkast i Faktura →» (or «Åpne i Faktura →» on the row) to
   go straight to «Faktura» (`https://myntos.no/faktura/`).
6. Open the new draft invoice on «Faktura», review the § 5-1 compliance check
   and issue it as usual ([Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Tilbudet er allerede omgjort til faktura» | This quote has already been converted once | Press «Åpne i Faktura →» to find the draft or issued invoice under «Faktura» |
| «Et avslått tilbud kan ikke omgjøres til faktura» | The quote is marked «Avslått» | Create a new quote if the customer changed their mind |
| No «Opprett fakturautkast →» button on the row | Either the quote has no lines, is «Avslått», is already «Fakturert», or their role cannot write invoices («Tilbud og ordre», «Leser» or «Revisor») | Press «Handlinger» then «Rediger» to add lines, or ask a «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or «Eier» |

## Good to know

- Converting a quote **never issues or sends the invoice automatically**. The
  new invoice starts as a draft («Utkast») so you can check the due date, KID,
  bank account and EHF delivery before issuing.
- The quote number (such as `T-1`) is copied into the invoice's «Ordrenummer»
  field automatically.
- Once converted, the quote is locked in status «Fakturert» so it cannot be
  invoiced twice by accident.

## Related

- [Create and send a quote or order confirmation](https://myntos.no/llms/help/invoices/create-and-send-a-quote.md)
- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- An agent with a key can convert quotes through the API:
  [myntos-tilbud](https://myntos.no/llms/skills/myntos-tilbud.md)
