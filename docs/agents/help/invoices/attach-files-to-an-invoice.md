---
title: Attach files to an invoice (vedlegg in EHF and PDF)
description: How a person attaches supporting files such as receipts, timesheets or specifications under «Vedlegg (valgfritt)» on /faktura/ so they are embedded in the EHF e-invoice sent over Peppol, plus file types, size limits and what happens for PDF customers. Use when someone asks how to attach a vedlegg, kvittering or timeliste to a sales invoice or EHF in Myntos.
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
- "How do I attach a receipt or timesheet to an invoice or EHF in Myntos?"

## Steps

1. Open «Faktura» (`https://myntos.no/faktura/`) and start or open a draft under **«Ny faktura»**
   (`/faktura/?ny=1`). Make sure you are on `/faktura/`, not `/produkter/`.
2. Fill in **«Kjøper»**, **«Levering og betaling»** and **«Linjer»** (for
   example adding a line for reimbursable travel expenses / «Reiseutlegg»).
3. Scroll right below the **«Linjer»** section to **«Vedlegg (valgfritt)»**.
4. Click **«Legg til vedlegg»**, choose the file from your device, and
   optionally enter a short description. You can add multiple files here.
   (The attachment section only appears for drafts: once an invoice is issued,
   its EHF file is frozen and cannot be changed.)
5. Press **«Se over fakturaen»**. Check the **«Vedlegg»** summary in the review
   to confirm that your files are listed as ready for EHF.
6. Press **«Utsted og send som EHF»** (for business customers on Peppol). After
   issuing, the confirmation card shows **«Vedlegg på fakturaen»** marked
   **«Inkludert i EHF»**. Later, click the invoice row in «Utstedte fakturaer og
   utkast» to view or download files under **«Vedlegg på fakturaen»**, or press
   **«Vedlegg»** in the detail card to manage attachments.

## Good to know

- **Allowed EHF formats:** **PDF, PNG, JPEG, CSV, XLSX and ODS** (the exact
  MIME types allowed by Peppol BIS Billing 3.0). **WebP** images can be
  uploaded for download and customer portal links (`/vis-dokument/`), but
  Peppol BIS 3.0 does not allow WebP inside EHF; Myntos warns about this in
  the review so you can upload PDF, PNG or JPEG instead.
- **Size and count limits:** up to **10 MB per file**, **maximum 10 files per
  invoice**, and **maximum 15 MB total** embedded inside an EHF invoice.
- **Attach before issuing for EHF:** An EHF file is built and frozen at the
  moment of issuing. Files attached before issuing are embedded in the EHF and
  locked against deletion. Files attached *after* issuing are only available via
  download or customer document links (`/vis-dokument/`), never inside the EHF.
- **For PDF / non-EHF customers:** Attachments are embedded in the EHF XML file,
  not merged into the invoice PDF itself. When a customer cannot receive EHF
  (for example a private customer), download the invoice PDF with «Last ned PDF»
  and send the attachment files alongside it, or share the customer document
  link (`/vis-dokument/`).
- **Rebilling expenses (`utlegg`):** Add the expense as an invoice line under
  «Linjer» and attach the receipt PDF or photo under «Vedlegg (valgfritt)». If
  you track projects, you can also log reimbursable expenses with optional
  markup under «Timer og prosjekter» (`https://myntos.no/timer/`) and pull them into a draft
  invoice.

## Related

- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- [Send an invoice to the customer](https://myntos.no/llms/help/invoices/send-an-invoice-to-the-customer.md)
- [Bill project expenses and markup to a customer](https://myntos.no/llms/help/invoices/bill-expenses-and-markup-from-projects.md)
- [Share customer invoice/quote links, download pakkseddel and send via EEA email](https://myntos.no/llms/help/invoices/share-invoice-and-quote-portal.md)
