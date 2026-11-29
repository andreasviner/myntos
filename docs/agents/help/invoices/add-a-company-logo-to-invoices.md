---
title: Add a company logo to invoices
description: How a person uploads, previews or removes the company logo printed on invoice and credit note PDFs in Myntos, and how to issue an invoice in English. Use when someone asks how to put their logo on invoices or how to make an English invoice PDF.
pages: /faktura/
skill: myntos-faktura
---

# Add a company logo to invoices

A company can upload a PNG or JPEG logo (up to 512 KB) to appear in the top
left corner of its sales invoice and credit note PDFs. The logo is normalised
and embedded directly into newly generated and archived PDFs. Already issued
invoices keep the archived PDF they were issued with.

## They might ask

- «Hvordan legger jeg til firmalogo på fakturaene mine?»
- «Kan jeg endre eller fjerne logoen på faktura-PDF?»
- «Hvordan lager jeg en faktura på engelsk?»
- "How do I add our company logo to invoice PDFs in Myntos?"

## Before they start

- The role «Medlem», «Administrator» or «Eier» to upload or remove a logo. A
  «Leser» can preview the current logo but cannot change it.
- A PNG or JPEG image file, at most 512 KB.

## Steps: upload or remove the company logo

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`).
2. Click the tab «Firmalogo» at the top of the page.
3. Under «Velg bildefil (PNG eller JPEG, maks 512 KB)», pick the logo file.
4. Press «Last opp firmalogo». A preview appears immediately, and all new
   invoice drafts, issued invoices and credit notes will include it.
5. To remove the logo later, press «Fjern logo».

## Steps: create an English invoice PDF

1. On the «Fakturaer» tab under «Levering og betaling», change «Språk på
   faktura-PDF» from «Norsk (bokmål)» to «Engelsk (English)».
2. Preview the result in «Se over fakturaen». All headings, columns and totals
   appear in English (`INVOICE`, `Invoice no.`, `Due date`, `Total due`,
   `Account number`, `KID`), while mandatory Norwegian legal disclosures
   (`Org.nr. … MVA`, `Foretaksregisteret`, reverse-charge notice) stay intact.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Error saying the file is too large or unsupported | The image exceeds 512 KB or is not a valid PNG/JPEG (for example SVG or WebP) | Export the logo as PNG or JPEG under 512 KB and upload again |
| No upload form on «Firmalogo» | Their role is «Leser» | Ask an «Administrator» or «Eier» for a role that may write |

## Good to know

- Transparent PNG backgrounds are flattened onto white so the logo looks crisp
  on paper and in every PDF reader.
- EHF XML files carry structured invoice data only; the logo is embedded in the
  PDF representation.

## Related

- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- [Download an invoice](https://myntos.no/llms/help/invoices/download-an-invoice.md)
- An agent with a key can upload or remove the logo through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
