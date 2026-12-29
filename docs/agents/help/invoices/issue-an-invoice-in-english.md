---
title: Issue an invoice or quote in English
description: How a person switches Språk på faktura-PDF or Språk på PDF to Engelsk (English) on /faktura/ and /tilbud/, including recurring invoices, while keeping mandatory Norwegian legal fields intact. Use when someone asks how to send an English invoice or quote in Myntos.
pages: /faktura/ /tilbud/
skill: myntos-faktura
---

# Issue an invoice or quote in English

When invoicing foreign customers or international teams, you can switch the PDF
language to English on single invoices, recurring invoices («Faste fakturaer»),
quotes, and order confirmations («Tilbud og ordrebekreftelse»). Norwegian
statutory details (org.nr., MVA, Foretaksregisteret) remain intact on the
document.

## They might ask

- «Hvordan lager jeg en faktura på engelsk i Myntos?»
- «Kan jeg sende tilbud eller ordrebekreftelse på engelsk?»
- «Kan faste fakturaer sendes på engelsk?»
- «Hvordan fakturerer jeg en utenlandsk kunde i EUR eller USD på engelsk?»
- "How do I issue an invoice or quote in English in Myntos?"

## Before they start

- Creating invoices requires «Salg og faktura», «Medlem», «Regnskapsfører»,
  «Administrator», or «Eier» (creating quotes also allows «Tilbud og ordre»).
- Remember that your own line descriptions («Beskrivelse») and free text
  («Fritekst på fakturaen» / «Innledningstekst» / «Vilkår») are not
  auto-translated; write those in English when issuing an English PDF.

## Steps

### On a sales invoice (`/faktura/`)

1. Open `https://myntos.no/faktura/` and fill in «Kjøper» and dates as usual.
2. Expand **«Avansert»** and under «Språk på faktura-PDF», choose «Engelsk
   (English)».
3. If you are billing in a foreign currency (such as EUR or USD), select the
   currency and click «Hent kurs fra Norges Bank» to populate «Valutakurs».
4. If the sale is an export of goods or services to a foreign buyer outside
   Norway, pick the appropriate 0 % export VAT code on each line (or tick
   «Omvendt avgiftsplikt (kjøper beregner mva)» when applicable).
5. Write the line descriptions in English, click «Se over fakturaen», verify
   that «Språk på PDF» shows «Engelsk (English)», and press «Utsted fakturaen»
   (or «Utsted uten å sende»).

### On a recurring invoice («Faste fakturaer»)

1. Open the «Faste fakturaer» tab on `https://myntos.no/faktura/`.
2. Set «Språk på faktura-PDF» to «Engelsk (English)» when creating or editing
   the recurring template. Every invoice generated from the schedule will use
   English headings and labels.

### On a quote or order confirmation (`/tilbud/`)

1. Open `https://myntos.no/tilbud/` under «Nytt tilbud eller
   ordrebekreftelse».
2. Choose «Dokumenttype» («Tilbud» or «Ordrebekreftelse») and set «Språk på
   PDF» to «Engelsk (English)».
3. Save the draft and download or send the English PDF. When you later convert
   the quote to an invoice, check «Språk på faktura-PDF» on the resulting draft.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Headings on the PDF are English, but line items are in Norwegian | Only document labels and headings are switched by «Språk på faktura-PDF»; line text is whatever you typed | Edit the draft before issuing and type the line descriptions and «Fritekst på fakturaen» in English |
| Need IBAN / SWIFT on the invoice for a foreign customer | Foreign banks cannot pay to a Norwegian 11-digit account number alone | Configure IBAN and BIC/SWIFT on your bank account under `/organisasjon/#selskap` (which prints them automatically on foreign-currency invoices and EHF), or add them in «Fritekst på fakturaen» |

## Good to know

- Norwegian statutory details (org.nr., MVA, Foretaksregisteret) are kept on
  English PDFs so your English invoices still comply with
  bokføringsforskriften § 5-1-1.
- You cannot change the language after an invoice is issued; credit and reissue
  if you accidentally issued a Norwegian PDF to a customer who requires English.

## Related

- [Invoice in foreign currency](https://myntos.no/llms/help/invoices/invoice-in-foreign-currency.md)
- [Set up recurring invoices](https://myntos.no/llms/help/invoices/set-up-recurring-invoices.md)
- [Create and send a quote](https://myntos.no/llms/help/invoices/create-and-send-a-quote.md)
- An agent with a key can create English invoices through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
