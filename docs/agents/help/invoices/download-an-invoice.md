---
title: View and download an invoice
description: How a person opens an issued invoice or credit note on the Faktura page in Myntos to inspect its line items, buyer and payment details, attachments, and inline PDF preview, or downloads the PDF or EHF e-invoice file. Use when someone asks how to open an issued invoice, see the items on an invoice, find the PDF, get the EHF file, or preview a draft before issuing it.
pages: /faktura/
skill: myntos-faktura
---

# View and download an invoice

Every issued invoice and credit note can be opened directly on the Faktura page
to inspect its line items, buyer and payment details, VAT totals, recorded
payments, attachments, and inline PDF preview. Every invoice and credit note
can also be downloaded as a PDF (the readable copy for the customer), and an
issued one has an EHF file, the electronic invoice format businesses receive. A
draft has a PDF too, marked as a draft and without a number, which is a good
way to see the invoice before issuing it.

## They might ask

- «Hvordan åpner jeg en utstedt faktura for å se linjene?»
- «Hvor finner jeg PDF-en av fakturaen?»
- «Hvordan laster jeg ned EHF-filen?»
- «Kan jeg se fakturaen før jeg sender den?»
- "How do I open an issued invoice to see its items in Myntos?"
- "Where do I download an invoice as PDF in Myntos?"

## Before they start

- Any role with invoice or read access («Salg og faktura», «Leser», «Revisor»,
  «Medlem», «Regnskapsfører», «Administrator», or «Eier»). «Ansatt» and
  «Tilbud og ordre» have no access to invoices.

## Steps

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`) and switch to
   the «Fakturaer» tab (readers land on «Fakturaer» automatically).
2. In the list «Utstedte fakturaer og utkast» (scrollable with sticky column
   headers, filterable by status, document type, year, «Skjul krediterte», or
   search, and sortable by clicking «Nr.», «Dato», «Kjøper», «Beløp», or
   «Status»; choosing «Faktura» in the type dropdown also excludes fully
   credited invoices unless the «Kreditert» status tab is selected, and your
   selected filters and sort order are remembered in the browser per company),
   click the invoice number or its row to select it. The list compacts while the invoice
   detail card is open below it, showing «Kjøper», «Dokument og betaling»,
   «Varelinjer» with quantities, unit prices, VAT and totals, any
   «Innbetalinger» or «Vedlegg på fakturaen», and action buttons for «Last ned
   PDF», «Vis PDF» (inline preview on browsers with a built-in PDF viewer),
   «Last ned EHF» and «Se bilaget i regnskapet». Press «Lukk» (or click the
   selected row again) to close it and expand the list again.
3. To download the PDF directly from the list without opening the invoice, press
   «PDF» on its row. To download the EHF file, click the invoice row and press
   «Last ned EHF» in the detail card.
4. Right after issuing, the card «Faktura … er utstedt» shows the PDF on the
   page and has the same files as «Last ned PDF» and «Last ned EHF».
5. For a draft, the fullscreen review («Se over fakturaen») shows the PDF on
   the screen before it is issued, and «Last ned PDF» in the top bar downloads
   it.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Last ned EHF» in the detail card | The invoice is a draft; the EHF is made at issue | Issue it first, or use the PDF |

## Good to know

- The files are named `faktura-<nummer>.pdf`, `faktura-<nummer>.xml`, or
  `kreditnota-…` for a credit note; a draft's PDF is `faktura-utkast.pdf`.
- The EHF file is frozen at issue and downloads exactly as it was made.
- The PDF of every issued invoice is also filed in the bilag archive with the
  entry in the books, and kept for five years.

## Related

- [Send an invoice to the customer](https://myntos.no/llms/help/invoices/send-an-invoice-to-the-customer.md)
- An agent with a key can download both files through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
