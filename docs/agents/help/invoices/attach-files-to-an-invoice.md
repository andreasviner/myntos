---
title: Attach files to an invoice (vedlegg in EHF and PDF)
description: How a person attaches supporting files such as receipts, timesheets or specifications under «Vedlegg» on /faktura/ so they are embedded in the EHF e-invoice sent over Peppol, or downloads one single merged PDF with all visual attachments via «Last ned PDF med vedlegg» without modifying the archived invoice PDF. Use when someone asks how to attach a vedlegg, kvittering or timeliste to a sales invoice or EHF, or how to download an invoice PDF merged with its attachments in Myntos.
pages: /faktura/
skill: myntos-faktura
---

# Attach files to an invoice (vedlegg in EHF and PDF)

You can attach supporting files such as travel receipts (kvitteringer på utlegg),
timesheets (timelister) or specifications directly to a draft sales invoice in
Myntos. When you issue and send the invoice as **EHF over Peppol**, every
compatible file attached before issuing is embedded inside the EHF XML file
(`AdditionalDocumentReference`) so the customer receives it straight inside
their accounting system together with the invoice.

## They might ask

- «Hvordan legger jeg til vedlegg på en faktura?»
- «Kan jeg sende med vedlegg (kvittering eller timeliste) i en EHF-faktura i Myntos?»
- «Jeg ser ikke feltet for vedlegg i Ny faktura»
- «Hvordan dokumenterer jeg utlegg som skal faktureres kunden?»
- «Kan jeg laste ned faktura og vedlegg samlet i en enkelt PDF?»
- "How do I attach a receipt or timesheet to an invoice, or download a single merged PDF with attachments in Myntos?"

## Steps

1. Open «Faktura» (`https://myntos.no/faktura/`) and start or open a draft under **«Ny faktura»**
   (`/faktura/?ny=1`). Make sure you are on `/faktura/`, not `/produkter/`.
2. Fill in **«Kjøper»**, dates and **«Linjer»** (for example adding a line for
   reimbursable travel expenses / «Reiseutlegg»).
3. Right below the **«Linjer»** section, find the **«Vedlegg»** bar.
4. Click **«Legg til filer»** and choose one or more files from your device.
   (The attachment bar only appears for drafts: once an invoice is issued, its
   EHF file is frozen and cannot be changed.)
5. Press **«Se over fakturaen»**. Check the **«Vedlegg»** summary in the review
   to confirm that your files are listed as ready for EHF.
6. Press **«Utsted og send som EHF»** (for business customers on Peppol). After
   issuing, the confirmation card shows **«Vedlegg på fakturaen»** marked
   **«Inkludert i EHF»**. Later, open the invoice in «Utstedte fakturaer og
   utkast» to view attachments, press **«Last ned PDF med vedlegg»** for a
   single merged PDF, or press **«Vedlegg»** to manage files.

## Good to know

- **Allowed EHF formats and limits:** **PDF, PNG, JPEG, CSV, XLSX and ODS**
  (Peppol BIS Billing 3.0), up to **10 MB per file**, **maximum 10 files per
  invoice**, and **maximum 15 MB total** embedded inside an EHF invoice.
  **WebP** works for downloads and `/vis-dokument/` links, not inside EHF.
- **Attach before issuing for EHF:** An EHF file is built and frozen at the
  moment of issuing. Files attached before issuing are embedded in the EHF and
  locked against deletion. Files attached *after* issuing are only available via
  download or customer document links (`/vis-dokument/`), never inside the EHF.
- **Single merged PDF («Last ned PDF med vedlegg»):** For PDF / non-EHF
  customers, click **«Last ned PDF med vedlegg»** on the invoice or draft to
  download one merged PDF containing the invoice PDF plus all attached PDF pages
  and images (JPEG, PNG, WebP fitted to A4). Non-visual files (CSV, XLSX, ODS)
  are skipped gracefully and stay downloadable separately or via
  `/vis-dokument/`. Merging runs on demand in memory and **never alters the
  immutable invoice PDF archived at issue** (bokføringsloven § 13). Use
  «Last ned PDF» when you want only the invoice PDF itself.
- **Rebilling expenses (`utlegg`):** Add the expense as an invoice line under
  «Linjer» and attach the receipt PDF or photo under «Vedlegg» using «Legg til
  filer». If you track projects, you can also log reimbursable expenses with
  optional markup under «Timer og prosjekter» (`https://myntos.no/timer/`) and
  pull them into a draft invoice.

## Related

- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- [Send an invoice to the customer](https://myntos.no/llms/help/invoices/send-an-invoice-to-the-customer.md)
- [Bill project expenses and markup to a customer](https://myntos.no/llms/help/invoices/bill-expenses-and-markup-from-projects.md)
- [Share customer invoice/quote links, download pakkseddel and send via EEA email](https://myntos.no/llms/help/invoices/share-invoice-and-quote-portal.md)
