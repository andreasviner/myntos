---
title: Move your books to Myntos from another program
description: How a person moves a company's bookkeeping to Myntos from Fiken, Tripletex, PowerOffice Go, Conta or another Norwegian accounting program, following the Kom i gang guides, in what order, and what Myntos takes in from the SAF-T files (the balances and the vouchers, earlier years too) and what it leaves (the documents behind them, except from Tripletex, whose printout of the vouchers brings them too). Use when someone asks how to switch to Myntos, whether Myntos can import SAF-T, or when is the best time to move.
pages: /kom-i-gang/
---

# Move your books to Myntos from another program

Every Norwegian accounting program must be able to export the books as a
SAF-T file per financial year. **Myntos brings the books over from those
files**: the opening balance from the earliest one, the accounts and the
customers and suppliers, and every year's vouchers, earlier years and the
running one alike, read on Myntos's server so the page can be closed while it
works. What SAF-T does not carry stays behind: the documents (PDFs) behind the
vouchers, payroll, timesheets and projects. So moving is also about getting
those **out** of the old program safely before cancelling it, and the company
must keep them for five years.

## They might ask

- «Hvordan bytter jeg fra Fiken til Myntos?»
- «Kan Myntos importere SAF-T?»
- «Når er det lurt å bytte regnskapsprogram?»
- «Hva skjer med en ubetalt faktura sendt fra mitt tidligere program hvis jeg avslutter kontoen der?»
- "How do I move my accounting to Myntos?"

## Before they start

Pick the guide for the program they are leaving, on «Kom i gang»
(`https://myntos.no/kom-i-gang/`, headed «Ta med deg regnskapet fra der du er
nå»), under «Velg programmet du kommer fra»:

- «Flytte fra Fiken»: [Move from Fiken](https://myntos.no/llms/help/getting-started/move-from-fiken.md)
- «Flytte fra Tripletex»: [Move from Tripletex](https://myntos.no/llms/help/getting-started/move-from-tripletex.md)
- «Flytte fra PowerOffice Go»: [Move from PowerOffice Go](https://myntos.no/llms/help/getting-started/move-from-poweroffice-go.md)
- «Flytte fra Conta»: [Move from Conta](https://myntos.no/llms/help/getting-started/move-from-conta.md)
- «Flytte fra et annet program» (DNB Regnskap, SpareBank 1, Visma, Luca and
  the rest): [Move from another program](https://myntos.no/llms/help/getting-started/move-from-another-program.md)

The «Kom i gang» menu at the top of myntos.no (shown when signed out) lists
the same guides.

## Steps

The page's checklist «Før du flytter», in its order. The order matters more
than the speed:

1. **«Flytt ved et periodeskille».** A new year is best. In the middle of a
   year Myntos brings the year's vouchers over from the SAF-T file, and the
   boundary between two VAT terms is then the simplest point: the old program
   files the terms before it, Myntos the rest.
2. **«Fullfør lønnsåret i det gamle programmet».** If they have run payroll
   this year, finish it and send the a-meldinger from the old program. The
   a-melding is cumulative through the year.
3. **«Avslutt perioden før du eksporterer».** A SAF-T file is a snapshot.
   Anything posted in the period after the export means exporting again.
4. **«Last ned alt før du sier opp».** The duty to keep the books (as a rule
   five years after the end of the financial year) follows the company, not
   the subscription. Download before cancelling.
5. **«Lagre kopien et sted du finner den igjen».** A cloud folder with
   two-factor sign-in is enough; a laptop's downloads folder is not.

Then, under «Slik starter du i Myntos»:

6. **«Opprett konto og selskap».**
   [Create a Myntos account](https://myntos.no/llms/help/getting-started/create-an-account.md),
   then [set up the books](https://myntos.no/llms/help/getting-started/set-up-the-books-for-your-company.md)
   with «Første regnskapsår i Myntos» set to the first year they will post in
   Myntos.
7. **«Last opp SAF-T-filene under «Hent regnskapet fra et annet program»».**
   One file per year, as far back as they want the books in Myntos, and the
   running year's file up to today: SAF-T (XML/ZIP), Fiken or Visma
   eAccounting complete exports, Tripletex Årsregnskap dumps (ZIP/CSV), SIE4,
   GBAT10, general ledger or flat sales/expense CSV/Excel (`.xlsx`) lists, or a
   generic voucher PDF ZIP archive; Myntos auto-detects the format and program.
   Myntos reads them on its server, so the
   page can be closed while it works, and shows what will be posted: the
   opening balance from the earliest file, each year's vouchers, and the
   accounts and customers and suppliers it will add:
   [Bring your books over from the previous program's SAF-T files](https://myntos.no/llms/help/opening-balance-and-year-end/bring-your-books-over-from-saf-t-files.md).
   With only a saldobalanse (CSV or Excel `.xlsx`), or to type it in, the
   opening balance alone goes on «Inngående balanse»:
   [Enter an opening balance](https://myntos.no/llms/help/opening-balance-and-year-end/enter-an-opening-balance.md).
8. **«Se over og før».** Everything is posted in one go after a yes, under the
   old program's voucher numbers; the vouchers are then on «Bilag». In a
   parallel run, the same page compares the two programs with a fresh file.
   Earlier years that are finished are closed under «Årsavslutning».
9. **«Legg inn nye kunder og leverandører når de kommer».** The ones in the
   SAF-T files came with them.
10. **«Før fra og med datoen du flyttet».** Register payments in Myntos from
    the changeover date. Keep the old program's bilag archive with the SAF-T
    files: the documents behind the vouchers that came over are there. From
    Tripletex they can also be put in Myntos from the printout of the vouchers:
    [Bring the documents behind the vouchers over from Tripletex](https://myntos.no/llms/help/opening-balance-and-year-end/bring-the-documents-over-from-tripletex.md).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| A menu in the old program that does not match the guide | Vendors move menus. The guides were checked against the vendors' help pages on 13 August 2026. | Each guide lists its sources under «Kilder»; the vendor's help page is newer than the guide. Searching the vendor's help for «SAF-T» is fastest. |
| No export at all in the old program | Desktop programs and spreadsheets have no SAF-T. | Upload flat CSV/Excel (`.xlsx`) sales and expense sheets or a generic voucher ZIP archive on `/tidligere-program/`, and import the saldobalanse for the last closed year on `/inngaende-balanse/`. |

## Good to know

- **Keep both the SAF-T file and the documents.** SAF-T holds the entries,
  not necessarily the receipts and invoices behind them, and bokføringsloven
  requires both.
- **Payroll, timesheets and projects are outside SAF-T Regnskap.** Export
  what they need from those parts separately.
- **Unpaid invoices already sent from the old program:** An invoice that was
  already issued and sent remains legally valid and payable to the company's
  bank account even after the old subscription is cancelled (unless the old
  provider routed payment through its own factoring/collection account or a
  provider-hosted portal link). Download the sent invoice PDF and SAF-T export
  before closing the old account, and when the customer pays later, register
  the payment in Myntos on `1500` using «Kundefordring (innbetaling, konto
  1500)» on `/kontantstrom/` or `/bank/` so revenue is not double-booked.
- **SAF-T versions:** v1.30 for periods up to and including 2026, v1.40 for
  periods from 1 January 2027, if the old program asks.

## Related

- [Set up the books for your company](https://myntos.no/llms/help/getting-started/set-up-the-books-for-your-company.md)
- [Enter an opening balance](https://myntos.no/llms/help/opening-balance-and-year-end/enter-an-opening-balance.md)
- [Import the opening balance from a SAF-T file](https://myntos.no/llms/help/opening-balance-and-year-end/import-a-saf-t-file.md)
- [Import a saldobalanse](https://myntos.no/llms/help/opening-balance-and-year-end/import-a-saldobalanse.md)
