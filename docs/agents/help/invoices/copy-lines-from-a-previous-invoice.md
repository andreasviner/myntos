---
title: Copy an existing invoice as a template
description: How a person copies any existing invoice, draft, or credit note into a new draft on the Faktura page in Myntos (using «Kopier» in the list or «Kopier som ny faktura» in the detail view), or copies just the lines from the latest invoice to the same customer. Use when someone asks how to duplicate an invoice, reuse an existing invoice as a template, or send a similar invoice again.
pages: /faktura/
skill: myntos-faktura
---

# Copy an existing invoice as a template

When a new invoice shares most details with an earlier one, you can copy any
existing invoice directly into a fresh draft. Buyer details, line items,
discounts, currency, PDF language, references, delivery place, invoice note,
and bank account selection are carried over; the copy gets fresh dates (today's
delivery date and the same payment-term span in days), no invoice number yet,
and a fresh KID when issued.

## They might ask

- «Hvordan kopierer jeg en eksisterende faktura?»
- «Kan jeg bruke en tidligere faktura som mal?»
- «Hvordan sender jeg samme faktura igjen?»
- «Jeg fakturerer samme kunde hver måned»
- "How do I copy or duplicate an invoice as a template in Myntos?"

## Before they start

- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- At least one existing invoice, draft, or credit note on the «Faktura» page.

## Steps: copy any existing invoice into a new draft

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`) and click the
   «Fakturaer» tab.
2. Find the invoice you want to reuse in «Utstedte fakturaer og utkast» (you can
   filter by status such as «Betalt» or «Ubetalt», document type, year, or use
   the search box, and sort by clicking «Nr.», «Dato», «Kjøper», «Beløp», or
   «Status»).
3. Click any invoice row in the list to open its detail card and press
   **«Kopier som ny faktura»** (paid, credited, and written-off rows also show a
   direct **«Kopier»** shortcut in the list).
4. Myntos creates a fresh unnumbered draft, switches to the «Ny faktura» tab
   with it loaded in the editor, and confirms «Kopi opprettet som nytt utkast
   fra … Kontroller datoer, linjer og beløp før du utsteder.»
5. Adjust dates, quantities, descriptions, or notes as needed, then press
   «Se over fakturaen» to check and issue:
   [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md).

## Alternative: copy only the lines inside a new invoice form

On the «Ny faktura» tab, once you select a customer (or type their
«Organisasjonsnummer»), a button **«Kopier linjene fra faktura …»** (or
«Kopier linjene fra forrige utkast») appears under «Linjer». Pressing it
replaces the form's lines with the lines from the latest invoice to that
customer and fills in «Deres referanse / kontaktperson» if empty.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Kopier» button | Their role is «Leser» or «Revisor» | Ask an «Administrator» or «Eier» for «Salg og faktura», «Medlem» or higher |

## Good to know

- Copying never alters the original invoice and never consumes an invoice number
  until the new draft is issued.
- Old KIDs, attachments, and foreign exchange rates are deliberately not copied
  so the new invoice starts clean.
- For invoices sent on a fixed monthly, quarterly, or annual schedule, you can
  also create a template under the tab **«Faste fakturaer»**:
  [Set up recurring invoices](https://myntos.no/llms/help/invoices/set-up-recurring-invoices.md).

## Related

- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- [Set up recurring invoices](https://myntos.no/llms/help/invoices/set-up-recurring-invoices.md)
- An agent with a key can copy any invoice into a fresh draft via
  `POST /api/v1/companies/{company_id}/faktura/{document_id}/kopier`:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
