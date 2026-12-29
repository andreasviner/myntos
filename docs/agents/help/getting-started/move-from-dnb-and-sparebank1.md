---
title: Move from DNB Regnskap or SpareBank 1 Regnskap (Unimicro) to Myntos
description: How a person exports SAF-T XML/ZIP, saldobalanse (CSV, Excel, or PDF), customer and supplier lists, and voucher ZIP archives from DNB Regnskap, SpareBank 1 Regnskap, or Uni Economy (all powered by Unimicro) and imports them into Myntos on /tidligere-program/ and /inngaende-balanse/. Use when someone asks how to switch from DNB Regnskap, SpareBank 1 Regnskap, or Unimicro to Myntos.
pages: /tidligere-program/ /inngaende-balanse/
skill: myntos-tidligere-program
---

# Move from DNB Regnskap or SpareBank 1 Regnskap (Unimicro) to Myntos

DNB Regnskap and SpareBank 1 Regnskap are both built on the **Unimicro** (Uni
Economy) accounting platform, so they share the same export menus and file
formats. Export the **SAF-T Regnskap** file for every financial year kept
there (preferred, because it carries the full chart of accounts, opening and
closing balances, customers, suppliers, and vouchers), and download the
separate **bilag archive (ZIP)** plus payslips and reports **before**
cancelling the subscription. Access to the export menus ends when the
subscription ends, while bokføringsloven § 13 requires keeping primary
documentation for five years.

## They might ask

- «Hvordan flytter jeg regnskapet fra DNB Regnskap til Myntos?»
- «Hvordan bytter jeg fra SpareBank 1 Regnskap til Myntos?»
- «Hvor finner jeg SAF-T-eksport i DNB Regnskap eller Unimicro?»
- «Jeg har bare saldobalansen eller årsregnskapet som PDF fra DNB Regnskap, kan jeg bruke den i Myntos?»
- "How do I move my books from DNB Regnskap or SpareBank 1 Regnskap to Myntos?"

## Before they start

- Read the general changeover order first (switch at a period or year break,
  finish payroll and A-meldinger, close finished periods, then export):
  [Move your books to Myntos](https://myntos.no/llms/help/getting-started/move-your-books-to-myntos.md).
- In Myntos, the person needs the role «Medlem», «Regnskapsfører»,
  «Administrator» or «Eier» (adding missing accounts to the chart of accounts
  requires «Regnskapsfører», «Administrator» or «Eier»).
- In DNB Regnskap / SpareBank 1 Regnskap, export access requires company
  administrator rights inside the accounting module. If an external accountant
  holds the books, ask them for the SAF-T files and bilag archive in writing.

## Steps: export your data from DNB Regnskap or SpareBank 1 Regnskap (Unimicro)

1. **Export SAF-T Regnskap XML/ZIP (preferred).** Open
   «Innstillinger → Importsentral → SAF-T eksport» (in Uni Economy, also shown
   as «Eksport SAF-T»). Choose the financial year starting 1 January and
   download **one SAF-T file per financial year** for every year you want in
   Myntos, plus the running year up to today if moving mid-year. If prompted
   for a SAF-T version, pick **v1.30** for periods up to and including 2026
   (v1.40 applies from 1 January 2027).
2. **Export the saldobalanse (CSV, Excel `.xlsx`, or PDF).** Open
   «Rapporter → Saldobalanse» (choose the full closed year through
   31 December, «saldobalanse etter årsoppgjøret», so last year's result is
   already posted to equity). Download it as Excel (`.xlsx`) or CSV, and keep
   a digital PDF copy (or the prior-year «Årsregnskap» PDF) for the company's
   five-year archive and as a fallback if SAF-T is unavailable.
3. **Export customer and supplier lists («Kundeliste» and «Leverandørliste»).**
   If you are not importing full SAF-T history, export customers from
   «Salg → Kunder» and suppliers from «Kjøp → Leverandører» (or via
   «Innstillinger → Importsentral») as Excel (`.xlsx`) or CSV. Export your
   product register if needed.
4. **Download the bilag archive (ZIP) and payroll records.** SAF-T holds the
   ledger entries, not the receipt and invoice PDFs. Export voucher attachments
   («Bilag» / «Bilagsarkiv» / «Dokumenter») as a ZIP archive, together with
   sent sales invoice PDFs and any payslips and A-melding receipts if payroll
   was run in DNB Regnskap or SpareBank 1 Regnskap.

## Steps: import into Myntos

### Option A: bring over full books and history on «Hent regnskapet fra et annet program»

1. Open `https://myntos.no/tidligere-program/` (or press «Hent regnskapet» on
   «Oversikt» or «Inngående balanse»).
2. Under «Programmet du kommer fra», optionally pick «DNB Regnskap»,
   «SpareBank 1 Regnskap», or «Uni Economy (Unimicro)».
3. In the card «Last opp regnskapsfilene», drag your SAF-T files (XML or ZIP,
   one per consecutive year) into «Slipp eksportfiler fra det gamle programmet
   her». You can drop a bilag ZIP archive or customer/supplier Excel/CSV lists
   in the same box: Myntos auto-detects each file and routes supporting files
   to «Gjenkjente tilleggsfiler» below the form, where you can press
   «Forhåndsvis» before importing them.
4. Press «Last opp og les filene». Wait until it says «Lastet opp. Myntos
   leser filene nå.»; you may close the page while the server reads the files.
5. Inspect «Dette blir ført»: check each year, the opening balance, any items
   under «Legges til i Myntos», and optional account remappings under «Alle
   kontoer i filen». Anything shown in red must be resolved before posting.
6. Press «Før … bilag». **This cannot be undone** (posted vouchers are
   permanent under bokføringsloven).
7. If the company is VAT-registered, tick the periods already filed from DNB
   Regnskap or SpareBank 1 Regnskap under «Mva-meldingene det gamle programmet
   leverte» and press «Merk som levert fra det gamle programmet» so Myntos will
   never file a duplicate VAT return:
   [Mark a VAT period as filed from another program](https://myntos.no/llms/help/vat/mark-a-termin-filed-in-another-program.md).

See the full walkthrough:
[Bring your books over from the previous program's SAF-T files](https://myntos.no/llms/help/opening-balance-and-year-end/bring-your-books-over-from-saf-t-files.md).

### Option B: enter only the opening balance on «Inngående balanse»

Use this when starting fresh in Myntos on 1 January without bringing over
prior years' individual vouchers:

1. Open `https://myntos.no/inngaende-balanse/`.
2. In the card «Saldoer per 1. januar …», use «Last inn SAF-T-fil eller
   saldobalanse» to upload either the SAF-T file (XML/ZIP) or the exported
   saldobalanse (CSV or Excel `.xlsx`).
   - If the person only has a digital prior-year **saldobalanse PDF** or
     **årsregnskap PDF** (and cannot export SAF-T, CSV, or Excel), Myntos
     supports previewing it via the opening-balance PDF preview endpoint
     (`POST /api/v1/companies/{company_id}/inngaende-balanse/pdf/forhandsvis`,
     which an AI agent with a key can call directly). It extracts 4-digit NS
     4102 balance-sheet accounts (`1000`-`2999`) for `/inngaende-balanse/`
     prefill, separates any income-statement accounts (`3000`-`8999`) with a
     warning, verifies debit/credit balance with exact decimals, and stores
     nothing until posted.
3. Inspect the prefilled rows: assets (`1000`-`1999`) in «Debet», equity and
   liabilities (`2000`-`2999`) in «Kredit», unsettled year-end VAT on `2740`
   (not `2700`/`2710`), and optional open customer/supplier items on `1500`
   and `2400`.
4. Press «Kontroller» and check «Gjennomgå før føring» (fix any red items via
   «Tilbake til skjemaet»):
   [Review an opening balance](https://myntos.no/llms/help/opening-balance-and-year-end/review-an-opening-balance.md).
5. Press «Før inngående balanse». **This cannot be undone**; mistakes later
   are fixed by reversing and replacing the opening voucher.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Importsentral» or «SAF-T eksport» is missing in DNB Regnskap or SpareBank 1 Regnskap | The user does not have administrator rights in the Unimicro module, or the accountant owns the subscription. | Ask the company administrator or accountant for the SAF-T file and bilag archive in writing, or export the closed-year saldobalanse (Excel/CSV/PDF) to start from `/inngaende-balanse/`. |
| «PDF-filen inneholder ingen lesbar tekst (ser ut som et skannet bilde). …» | The uploaded PDF is a scanned photo rather than a digital export from DNB/SpareBank 1. | Export a digital PDF, CSV, or Excel (`.xlsx`) saldobalanse directly from «Rapporter → Saldobalanse», or use SAF-T. |
| Warnings about income-statement accounts (`3000`-`8999`) skipped, or the balance sheet does not balance | The saldobalanse was exported before the previous year was closed, so last year's profit/loss is not yet on equity (`2050`/`2080`). | Export the saldobalanse **after** year-end close («saldobalanse etter årsoppgjøret»), or import the running year's SAF-T file on `/tidligere-program/` if switching mid-year. |
| «Før …» is greyed out with «Bare en administrator, regnskapsfører eller eier kan legge til kontoer …» | The person's role in Myntos is «Medlem» and the import needs new accounts in the chart of accounts (`ledger:chart`). | Ask a «Regnskapsfører», «Administrator» or «Eier» to post the import or add the missing accounts under «Kontoplan». |
| A year before the last is cut short («Bare det siste året kan være uferdig») | The SAF-T export for an earlier year did not cover 1 January to 31 December. | Export that full financial year from «Importsentral → SAF-T eksport» and upload again. |

## Good to know

- **What to keep for five years (bokføringsloven § 13):** SAF-T Regnskap
  XML/ZIP for every financial year, the bilag archive (ZIP of receipts and
  supplier invoices), sent sales invoice PDFs, customer/supplier lists,
  saldobalanse and approved annual accounts, and payroll payslips/A-meldinger.
- **Physical bank account numbers are never imported automatically.** After
  importing, register the company's 11-digit DNB or SpareBank 1 bank account
  number(s) under «Innstillinger for selskapet» (`/organisasjon/#selskap`) for
  invoicing and bank reconciliation.
- **Parallel run («parallellkjøring»).** If keeping DNB Regnskap or SpareBank
  1 Regnskap alongside Myntos for a transition period, upload a fresh SAF-T
  file under «Sammenlign med det gamle programmet» on `/tidligere-program/` to
  verify every account, party, and VAT term matches:
  [Compare Myntos with the previous program](https://myntos.no/llms/help/opening-balance-and-year-end/compare-myntos-with-the-previous-program.md).

## Related

- [Move your books to Myntos from another program](https://myntos.no/llms/help/getting-started/move-your-books-to-myntos.md)
- [Move to Myntos from DNB Regnskap, SpareBank 1, Visma or another program](https://myntos.no/llms/help/getting-started/move-from-another-program.md)
- [Set up the books for your company](https://myntos.no/llms/help/getting-started/set-up-the-books-for-your-company.md)
- [Bring your books over from the previous program's SAF-T files](https://myntos.no/llms/help/opening-balance-and-year-end/bring-your-books-over-from-saf-t-files.md)
- [Import the opening balance from a SAF-T file](https://myntos.no/llms/help/opening-balance-and-year-end/import-a-saf-t-file.md)
- [Import a saldobalanse](https://myntos.no/llms/help/opening-balance-and-year-end/import-a-saldobalanse.md)
- [Enter an opening balance](https://myntos.no/llms/help/opening-balance-and-year-end/enter-an-opening-balance.md)
- An agent with a key can do this through the API:
  [myntos-tidligere-program](https://myntos.no/llms/skills/myntos-tidligere-program.md)
  and
  [myntos-inngaende-balanse](https://myntos.no/llms/skills/myntos-inngaende-balanse.md)
