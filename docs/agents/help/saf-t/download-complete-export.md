---
title: Download a complete export (ZIP)
description: How a person downloads a complete ZIP archive of all accounting material in Myntos (SAF-T for every year, bilag attachments, issued invoices as PDF and EHF, bank statements, archived filings, and imported documents with SHA-256 checksums) using «Last ned alt (ZIP)» on the SAF-T or Slett selskapet page. Use when someone asks how to download all bilag, back up everything, or take all their data out of Myntos.
pages: /saft/ /slett-selskap/
skill: myntos-saft
---

# Download a complete export (ZIP)

SAF-T Financial carries the general ledger and balances, not the receipts and
PDFs behind each voucher. When a company needs a complete copy of everything it
must keep for five years under bokføringsloven § 13, Myntos packages the whole
archive into one ZIP file with a `README.txt` manifest and SHA-256 checksums.

## They might ask

- «Hvordan laster jeg ned alle bilagene mine fra Myntos?»
- «Kan jeg få en komplett eksport med både SAF-T og bilag i en ZIP-fil?»
- «Hvordan tar jeg sikkerhetskopi av hele regnskapet før jeg avslutter?»
- "How do I download all my receipts, invoices and SAF-T files at once?"

## Before they start

- Any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier») on `/saft/`. On
  `/slett-selskap/`, only «Eier» can open the page.
- Make sure the right company is active at the top (switch with «Bytt selskap»
  if needed).

## Steps

1. Open «Mer» in the top menu → «SAF-T» (`https://myntos.no/saft/`). If they
   are about to delete the company, the same button is also shown at the top of
   `https://myntos.no/slett-selskap/` under «1. Last ned regnskapet først».
2. To download a portable **non-SAF-T regnskapsdump** (best for moving to
   Kronel or re-importing into Myntos with all bilag images and PDFs intact),
   go to the «Regnskapsdump (PDF, bilder og data)» card and press «Last ned
   regnskapsdump (ZIP)» (or «Last ned dump for <år> (ZIP)» for a single year).
3. For the SAF-T-based repatriation archive, scroll to the «Komplett eksport»
   card and press «Last ned alt (ZIP)».
4. The browser downloads `myntos-dump-<organisasjonsnummer>-<yyyymmdd>.zip`
   (for regnskapsdump) or `myntos-eksport-<organisasjonsnummer>-<yyyymmdd>.zip`
   (for komplett eksport).

## What is inside the ZIP

- `README.txt`: company name, organisation number, export timestamp, folder
  counts, and SHA-256 checksums for every file.
- `saft/`: SAF-T Financial XML for every financial year with posted entries. If
  a year has blocking errors (or predates 2025), Myntos places a `.txt` note
  explaining why in that year's folder instead of stopping the whole download.
- `bilag/`: every archived voucher attachment named by voucher number and id,
  plus `begrunnelser.txt` for manual voucher explanations.
- `fakturaer/`: rendered PDF and frozen EHF XML for every issued sales invoice
  and credit note.
- `bank/`: every archived camt.053 bank statement file.
- `innleveringer/`: archived MVA, skattemelding, RF-1086, and årsregnskap XMLs
  and receipts.
- `importerte-dokumenter/`: any documents kept from a previous program's export.
- `mottatt/`: received incoming EHF invoices and e-mailed bilag attachments.

## Good to know

- The archive contains personal data about customers, suppliers, and receipts.
  Store it safely and share it only with people who should have it (such as an
  auditor or a new accountant).
- If any year in `saft/` has a `feil.txt` note instead of XML, fix the errors
  shown on `/saft/` and download the ZIP again:
  [Check a SAF-T file](https://myntos.no/llms/help/saf-t/check-a-saf-t-file.md).

## Related

- [Move your books to another program](https://myntos.no/llms/help/saf-t/move-your-books-to-another-program.md)
- [Delete a company](https://myntos.no/llms/help/company-and-access/delete-a-company.md)
- [Notify Skatteetaten about EEA storage (§ 7-5)](https://myntos.no/llms/help/saf-t/notify-skatteetaten-eea-storage.md)
- Both ZIP archives («Last ned alt (ZIP)» and «Last ned regnskapsdump (ZIP)»)
  are human-only downloads in the browser because they contain unmasked archived
  documents and filings; an agent with a key can download SAF-T XML or Excel
  through the API: [myntos-saft](https://myntos.no/llms/skills/myntos-saft.md)
