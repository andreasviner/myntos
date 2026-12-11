---
title: Add a company logo to invoices and the company selector
description: How a person uploads, previews or removes the company logo printed on invoice, credit note, quote, packing slip and payment reminder PDFs and shown in the multi-company selector in Myntos, and how to issue an invoice in English. Use when someone asks how to put their logo on invoices, show their logo in the company switcher, or make an English invoice PDF.
pages: /faktura/ /organisasjon/
skill: myntos-faktura
---

# Add a company logo to invoices and the company selector

A company can upload one PNG, JPEG or WebP logo (up to 2 MB). The logo is
normalised automatically and appears in two places:

- **On customer PDFs:** top left corner of newly rendered and archived sales
  invoices, credit notes, quotes, order confirmations, packing slips and
  payment reminders. Already issued documents keep the archived PDF they were
  issued with.
- **In the web company selector:** next to the company's name in the top-right
  header, in the «Selskaper» switcher menu when the account has multiple
  companies, and on «Klientoversikt» (`/klienter/`).

## They might ask

- «Hvordan legger jeg til firmalogo på fakturaene mine?»
- «Hvordan får jeg firmalogo i selskapsvelgeren?»
- «Kan jeg endre eller fjerne logoen på faktura-PDF?»
- «Hvordan lager jeg en faktura på engelsk?»
- "How do I upload a company logo for invoices and the company selector in Myntos?"

## Before they start

- The role «Medlem», «Administrator» or «Eier» to upload or remove a logo. A
  «Leser» or «Revisor» can preview the current logo but cannot change it.
- A PNG, JPEG or WebP image file, at most 2 MB.

## Steps: upload or remove the company logo from company settings

1. Click the company's name at the top right of any page and choose
   «Innstillinger for selskapet» (`https://myntos.no/organisasjon/`).
2. Under the «Selskapet» tab, scroll to «Firmalogo».
3. Press «Last opp firmalogo» (or click or drag a PNG, JPEG or WebP file onto
   the upload bar). The logo uploads immediately.
4. A preview appears both as it looks on paper and under «I selskapsvelgeren»,
   and the header company selector updates immediately.
5. To replace the logo later, press «Bytt logo» or drop a new image onto the
   preview bar. To remove it, press «Fjern logo».

## Steps: upload or remove the company logo from Faktura

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`).
2. Click the tab «Innstillinger» at the top of the page, then scroll to «Firmalogo på faktura-PDF og i selskapsvelgeren».
3. Press «Last opp firmalogo» (or click or drag a PNG, JPEG or WebP file onto
   the upload bar). The logo uploads immediately.
4. To replace the logo later, press «Bytt logo» or drop a new image onto the
   preview bar. To remove it, press «Fjern logo».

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
| «Firmalogoen kan være maks 2 MB.» or unsupported format error | The image exceeds 2 MB or is not a valid PNG, JPEG or WebP (for example SVG) | Export the logo as PNG, JPEG or WebP under 2 MB and upload again |
| No «Last opp firmalogo» or «Bytt logo» button under «Firmalogo» / «Innstillinger» | Their role is «Leser» or «Revisor» | Ask an «Administrator» or «Eier» for a role that may write («Medlem» or higher) |

## Good to know

- Transparent PNG and WebP backgrounds are flattened onto white so the logo
  looks crisp on paper, in every PDF reader, and in dark mode inside the
  company selector.
- Companies without an uploaded logo show clean initials in the multi-company
  selector so every row stays aligned.
- EHF XML files carry structured invoice data only; the logo is embedded in the
  PDF representation.

## Related

- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- [Download an invoice](https://myntos.no/llms/help/invoices/download-an-invoice.md)
- [Switch to another company](https://myntos.no/llms/help/overview/switch-company.md)
- [See what is registered about the company](https://myntos.no/llms/help/company-and-access/see-company-details.md)
- An agent with a key can upload or remove the logo through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
