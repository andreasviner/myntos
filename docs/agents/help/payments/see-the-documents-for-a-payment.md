---
title: See the documents for a payment
description: How a person opens the receipt, invoice or photos attached to a payment in the register on the Bokfør page in Myntos: the «Bilagsfil» column, «Vis info» and the file list with thumbnails. Use when someone asks where their uploaded receipts are, how to download a bilag, or how to see which files belong to a payment.
pages: /kontantstrom/
skill: myntos-kontantstrom
---

# See the documents for a payment

Every file attached to a payment is kept in the bilag archive and can be
opened from the register on the «Bokfør» page. Stored files are never
hard-deleted (bokføringsloven § 13 requires five years of retention after the
financial year ends). If the wrong file was attached by mistake, open «Vis
info» and press **«Fjern»** next to the file to hide it from the voucher while
preserving it in the audit trail under «Vis 1 fjernet vedlegg».

## They might ask

- «Hvor finner jeg kvitteringene jeg har lastet opp?»
- «Hvordan laster jeg ned et bilag fra Myntos?»
- «Hvilke filer hører til denne betalingen?»
- "Where are my receipts stored in Myntos?"

## Before they start

Any role with access to the books («Leser», «Revisor», «Medlem»,
«Regnskapsfører», «Administrator» or «Eier») can see the documents.

## Steps

1. Open «Bokfør» in the top menu (`https://myntos.no/kontantstrom/`).
2. Find the payment in the register below the form. The «Bilagsfil» column
   shows:
   - one file: a badge with its kind and size, «PDF 184 kB» or «BILDE 2.1 MB».
     Click it to download the file.
   - several files: «3 FILER». Click it to open the list.
   - nothing, or «Legg ved bilag»: no file is attached yet.
3. For the full list, click «Vis info» at the end of the row. Under the
   payment's details, «Bilagsfil» or «Bilagsfiler (3)» lists every file by
   name, with a small picture of each photo. Click a file to download it.
   «Skjul info» closes it again.

## Good to know

- Files are downloaded rather than opened in the page; the browser saves
  them or opens them in its own viewer.
- A payment that was corrected shows the files of every entry in the
  correction together, because the receipt stays on the original entry.
- The register loads 200 entries per page; click «Vis flere» at the bottom to
  load older payments, or use the year, period, counterparty and search filters
  above the table (or open «Bilag» on `/bilag/`) to locate older files directly.

## Related

- [Attach a receipt to a payment already registered](https://myntos.no/llms/help/payments/attach-a-document-to-a-payment.md)
- [Read the payment register](https://myntos.no/llms/help/payments/read-the-payment-register.md)
- An agent with a key can fetch documents through the API:
  [myntos-kontantstrom](https://myntos.no/llms/skills/myntos-kontantstrom.md)
