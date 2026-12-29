---
title: Keep agreements and other documents in the document archive
description: How a person uploads, finds, renames, refiles and deletes loan agreements, signed contracts, leases and other supporting papers in the Dokumentarkiv page or directly under a loan, contract, customer or supplier in Myntos. Use when someone asks where to store a loan agreement (aksjonærlån), contract or general company document beside the books.
pages: /dokumentarkiv/ /laan/ /avtaler/ /parter/
skill: myntos-dokumentarkiv
---

# Keep agreements and other documents in the document archive

The «Dokumentarkiv» page (`https://myntos.no/dokumentarkiv/`) is the
company's filing cabinet beside the books: a place for shareholder loan
agreements (*aksjonærlån*), signed contracts, leases, insurance policies and
board resolutions that belong with the accounting records without being the
receipt behind a single posted entry. Each document can optionally be filed
under a customer or supplier (`/parter/`), a loan (`/laan/`) and a contract
(`/avtaler/`), and viewed or uploaded directly from any of them.

**This is not the bilag archive.** Receipts and invoices behind a payment
belong on the voucher under «Bokfør» (`/kontantstrom/`), where Norwegian
bookkeeping law keeps them for five years and nothing can delete them.
Documents in «Dokumentarkiv» **can be deleted permanently**, and once deleted
a file cannot be recovered.

## They might ask

- «Hvor kan jeg legge ved låneavtalen på et aksjonærlån?»
- «Kan jeg lagre en avtale eller kontrakt på en kunde i Myntos?»
- «Hvor finner jeg dokumentarkivet i Myntos?»
- «Hvordan sletter eller flytter jeg et dokument i dokumentarkivet?»
- "Where do I attach a loan agreement or contract in Myntos?"

## Before they start

- Any accounting role («Leser», «Revisor», «Medlem», «Regnskapsfører»,
  «Administrator», «Eier») can open «Dokumentarkiv» and download stored
  documents.
- Uploading, renaming, refiling and deleting documents require «Medlem», «Regnskapsfører»,
  «Administrator» or «Eier» (`ledger:write`).
- Accepted formats: PDF, PNG, JPEG, WebP, GIF, HEIC, Word (`.docx`), Excel
  (`.xlsx`), PowerPoint (`.pptx`) and OpenDocument (`.odt`, `.ods`), up to
  25 MB per file. The format is checked from the file's bytes.

## Steps: upload and organise documents on «Dokumentarkiv»

1. Open «Dokumentarkiv» from the «Mer» menu under «Regnskap og kontroll» or
   quick search (`Ctrl+K` / `Cmd+K`), or go directly to
   `https://myntos.no/dokumentarkiv/`.
2. Under «Last opp dokument», click «Velg filer, eller dra dem hit» (or drop
   one or more files onto the upload zone).
3. Optional: fill in «Tittel» (when uploading a single file; if left blank,
   the filename is used) and choose what to file the document under in «Kunde
   eller leverandør», «Lån» and «Avtale» (each dropdown appears when the
   company has items of that type).
4. Press «Last opp» (or «Last opp N filer» for multiple files).
5. Find documents later under «Dokumenter» by typing in the search field or
   filtering with «Arkivert under». Click a document's title to download it.
6. To rename a document or change what it is filed under, press «Endre» on its
   row, adjust the fields and save.
7. To delete a document permanently, press «Slett» on its row, read the
   warning, and press «Slett for godt» (or «Avbryt» to cancel). Deleting
   cannot be undone.

## Steps: attach or view documents directly on a loan, contract, customer or supplier

1. Open «Lån og utbytte» (`https://myntos.no/laan/`), «Avtaler, utleie og
   kontrollskjemaer» (`https://myntos.no/avtaler/`) or «Kunder og
   leverandører» (`https://myntos.no/parter/`).
2. On the loan card, contract row or customer/supplier row, press «Dokumenter»
   (shown as «Dokumenter (n)» when documents are already attached).
3. Click a document title to download it, press «Legg ved dokument» to upload
   files filed directly under that item, or press «Slett» and «Slett for godt»
   to remove a file.
4. Press «Hele dokumentarkivet» inside the panel to open `/dokumentarkiv/`
   filtered to that exact loan, contract or customer/supplier.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Last opp dokument» card or «Legg ved dokument» button | Their role is «Leser» or «Revisor» | Ask an «Administrator» or «Eier» for «Medlem» access or higher |
| File rejected as unsupported format | The file is empty or not one of the accepted PDF, image or office formats | Save or export the document as PDF and upload again |
| File rejected as too large | The file exceeds 25 MB | Compress the PDF or scan at a lower resolution and upload again |
| «Kunde eller leverandør», «Lån» or «Avtale» dropdown is not shown | The company has not registered any items of that type yet | Register the customer, loan or contract first, or upload the document unfiled and file it later with «Endre» |

## Good to know

- Deleting a customer, supplier, loan or contract never deletes its archived
  documents: they stay in «Dokumentarkiv» as unfiled («Ikke arkivert under
  noe») and can be refiled later.
- All files in «Dokumentarkiv» are included under `dokumentarkiv/` when you
  download «Komplett eksport» («Last ned alt (ZIP)») on `/saft/`.
- When a company is closed and eventually purged after statutory retention
  (or deleted immediately if it has no bookkeeping entries), all stored
  archive files are removed from storage with it.

## Related

- [Manage loans, amortization schedules and AS dividends](https://myntos.no/llms/help/opening-balance-and-year-end/manage-loans-and-dividends.md)
- [Manage contracts, leases and HMS checklists](https://myntos.no/llms/help/overview/manage-contracts-leases-and-checklists.md)
- [See your customers and suppliers](https://myntos.no/llms/help/customers-and-suppliers/see-your-customers-and-suppliers.md)
- [Attach a receipt to a payment already registered](https://myntos.no/llms/help/payments/attach-a-document-to-a-payment.md)
- An agent with a key can manage the archive through the API:
  [myntos-dokumentarkiv](https://myntos.no/llms/skills/myntos-dokumentarkiv.md)
