---
title: Move your books to another program
description: How a person takes their accounts out of Myntos with the SAF-T file, one file per financial year, to import into another Norwegian accounting program or hand to a new accountant, and what the file does not include. Use when someone is leaving Myntos, changing accounting program, or asks how to get their data out.
pages: /saft/
skill: myntos-saft
---

# Move your books to another program

The accounts belong to the company, and Myntos gives them back both as
standard SAF-T XML files (one per financial year) and as a complete ZIP archive
that includes all receipts, invoices, bank statements, and archived filings
alongside every year's SAF-T file.

## They might ask

- «Hvordan tar jeg med meg regnskapet fra Myntos til et annet program?»
- «Kan jeg eksportere regnskapet mitt fra Myntos?»
- «Vi skal bytte til Tripletex, hva trenger de fra Myntos?»
- "How do I export all my accounting data from Myntos?"

## Before they start

- Any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier»).
- Which years the new program or accountant wants. Often only the last closed
  year is needed to start, plus the current year so far.

## Steps

1. Open «Mer» in the top menu → «SAF-T» (`https://myntos.no/saft/`).
2. If they are moving to **Kronel** (our AI-free sister program) or want a
   portable non-SAF-T archive with all bilag PDFs, images, invoice PDFs, CSV
   reports, and JSON, go to «Regnskapsdump (PDF, bilder og data)» and press
   «Last ned regnskapsdump (ZIP)». Kronel reads this ZIP directly under «Flytt
   fra Myntos», and Myntos auto-detects and imports it under «Hent regnskapet
   fra et annet program».
3. For everything with SAF-T included (all SAF-T years, bilag, issued invoices,
   bank statements, and archived filings), scroll to «Komplett eksport» and
   press «Last ned alt (ZIP)».
4. Or, to download one SAF-T XML per year directly, pick a year with «‹» and
   «›» and press «Last ned SAF-T-filen». Repeat for each year needed.
5. If the download button for a year is missing, fix what the check reports
   first:
   [Check a SAF-T file](https://myntos.no/llms/help/saf-t/check-a-saf-t-file.md).
6. Import the SAF-T files or regnskapsdump in the new program, or give the
   complete ZIP archive to the new accountant.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Filen lages ikke før feilene over er rettet. …» | The check found errors | [Check a SAF-T file](https://myntos.no/llms/help/saf-t/check-a-saf-t-file.md) |
| «Selskapet har ikke noe regnskap for … i Myntos.» | No books for that year in Myntos | Only years kept in Myntos can be exported |

## Good to know

- Closing the last full year on «Årsavslutning» before exporting gives the
  new program a clean starting point.
- SAF-T alone does not carry the bilag (PDFs and images of receipts and
  invoices); «Last ned alt (ZIP)» includes all of them together with SHA-256
  checksums:
  [Download a complete export (ZIP)](https://myntos.no/llms/help/saf-t/download-complete-export.md).
- The files contain personal data about customers and suppliers. Hand them
  only to the new program or accountant.
- When the books are in the new program, an owner can delete the company from
  Myntos. Its accounts are then kept locked for the five years the law
  requires, bilag included, and can be opened again until then:
  [Delete a company](https://myntos.no/llms/help/company-and-access/delete-a-company.md).

## Related

- [Download a complete export (ZIP)](https://myntos.no/llms/help/saf-t/download-complete-export.md)
- [Export a SAF-T file](https://myntos.no/llms/help/saf-t/export-a-saf-t-file.md)
- [What SAF-T is for](https://myntos.no/llms/help/saf-t/what-saf-t-is-for.md)
- [Delete a company](https://myntos.no/llms/help/company-and-access/delete-a-company.md)
- An agent with a key can download SAF-T XML and Excel exports through the API
  (complete ZIP and regnskapsdump ZIP downloads are human-only in the browser):
  [myntos-saft](https://myntos.no/llms/skills/myntos-saft.md)
