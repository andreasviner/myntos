---
title: Bring your books over from the previous program's SAF-T files
description: How a person moving to Myntos from Tripletex, Fiken, PowerOffice Go, Conta, Visma, DNB, SpareBank 1, Uni Economy, 24SevenOffice, Duett, Xledger, Luca, Systima, Xero, QuickBooks or another program uploads export files (SAF-T, Tripletex Årsregnskap ZIP/CSV, SIE4, GBAT10, general ledger CSV/Excel, or bilag ZIPs) on the page «Hent regnskapet fra et annet program», lets Myntos auto-detect the format and read them on the server, checks what will be posted and posts it, earlier years and the unfinished current year alike. Use when someone asks how to import SAF-T or another accounting export, whether earlier years or this year's vouchers can come over, why the import is slow, or whether they can leave the page while it runs.
pages: /tidligere-program/
skill: myntos-tidligere-program
---

# Bring your books over from the previous program's SAF-T files

Every Norwegian accounting program exports **SAF-T files**, one per financial
year, with the chart of accounts, every balance, the customers and suppliers and
every voucher. In addition to SAF-T (XML, ZIP, and complete exports with nested
ZIPs such as Fiken and Visma eAccounting), Myntos also automatically detects and
reads **Tripletex Årsregnskap dumps** (ZIP or loose CSVs), **Nordic SIE4**
(`.se`/`.si`), **Norwegian GBAT10**, and **general ledger CSV or Excel (`.xlsx`)
exports**, plus additional files like **bilag ZIP archives**, **saldobalanse**,
**customer/supplier lists**, and **product lists** dropped in the same box.

Myntos reads the ledger files and brings **every year in them** over in one
go: the opening balance (inngående balanse) from the earliest file, the
accounts, customers, suppliers and avdelinger it needs, and each year's vouchers
under the old program's own numbers. Earlier years are fine, as far back as the
files go, and so is the year the person is in (its file runs to the day it was
taken). The reading and the posting happen on Myntos's server: once the files
are uploaded the person may close the page. Once posted, the vouchers cannot be
edited, only corrected in the old program. The receipts and invoices behind
them (the PDFs) are not in SAF-T. From Tripletex they come over afterwards from
its printout of the vouchers:
[Bring the documents behind the vouchers over from Tripletex](https://myntos.no/llms/help/opening-balance-and-year-end/bring-the-documents-over-from-tripletex.md).
From Fiken or Visma eAccounting complete exports they are kept automatically;
from other programs a bilag ZIP can be dropped directly on the page to match
attachments to imported vouchers, and unmatched files are archived safely.

## They might ask

- «Kan Myntos hente inn regnskapet fra Tripletex?»
- «Kan jeg ta med tidligere år også?»
- «Jeg har lastet opp SAF-T-filene, men finner ikke bilagene»
- «Må jeg holde siden åpen mens filene leses?»
- "Can I import my SAF-T files into Myntos?"

## Before they start

- The role «Medlem», «Administrator» or «Eier». When the files need accounts
  the chart of accounts does not have, only «Administrator» or «Eier» can post.
- The export files from the old program: SAF-T (one per year, each from
  1 January, the years one after another with none missing, every year but the
  last one whole, ZIP or XML, at most 2 GB in all, not split in parts), or a
  complete export from Fiken (`fiken-komplett-….zip`) or Visma eAccounting
  (with nested SAF-T ZIPs), or a Tripletex Årsregnskap dump (`Årsregnskap (YYYY)
  - Åpent.zip` or loose CSVs), or SIE4 (`.se`/`.si`), GBAT10, or a general
  ledger CSV/Excel (`.xlsx`). Where to find them in each program:
  [Move your books to Myntos](https://myntos.no/llms/help/getting-started/move-your-books-to-myntos.md).
- Nothing registered in Myntos yet for the months the files cover. If there is,
  they choose a date before the first of those entries under «Flere valg» →
  «Til og med (valgfritt)». Under «Flere valg» → «Eksportformat» Myntos defaults
  to «Automatisk gjenkjenning (anbefalt)», which can be overridden if needed.

## Steps

1. Open `https://myntos.no/tidligere-program/`: the button «Hent regnskapet» on
   «Oversikt» (shown while the books are empty), on «Inngående balanse», on
   the move guides under «Kom i gang», or the link «Hent regnskapet fra et
   annet program» in the note at the bottom of «Oversikt». A move guide's
   «Hent regnskapet» opens it with that program chosen.
2. **Moving from Kronel or importing a Myntos dump (without SAF-T):** At the
   top of the page, two dedicated cards handle portable regnskapsdump ZIPs:
   - **«Flytt fra Kronel»**: pick `kronel-dump-….zip` and press «Les inn fra
     Kronel».
   - **«Importer Myntos-dump»**: pick `myntos-dump-….zip` and press «Les inn
     Myntos-dump».
   Both read the entire accounting archive without SAF-T, attach every bilag
   PDF and image straight onto its imported voucher automatically, restore
   products, and archive invoices and remaining documents. Skip directly to
   step 5 below after pressing the button.
3. For other programs, optionally choose the program under «Programmet du kommer fra» (20 named
   programs plus «Annet program»). It adds a link to the move guide for finding
   the export files in that program, says what becomes of the documents behind
   the vouchers, for «Tripletex» shows the card for its printout further down
   (step 11), and for «Fiken» and «Visma eAccounting» says under the upload box
   that the complete export can be uploaded as it is. Myntos chooses the program
   by itself when a file names it (the SAF-T header, Tripletex CSV dump, SIE4
   header, or Fiken/Visma export) and says so: «Filene er fra Fiken, så Fiken er
   valgt som programmet du kommer fra.» The expandable «Støttede programmer og
   eksportformater» list under the form summarizes all supported programs.
3. In the card «Last opp regnskapsfilene», drag the files into the box «Slipp
   eksportfiler fra det gamle programmet her», or press it to choose them.
   Myntos automatically detects each file's format, program, year, and org.nr.,
   and shows a badge beside each file («Fjern» takes one out):
   - Ledger exports (SAF-T, complete exports, Tripletex Årsregnskap ZIP/CSV,
     SIE4, GBAT10, Hovedbok CSV/Excel) stay in the main upload list.
   - Tripletex's PDF printout of vouchers goes automatically to «Vedlegg fra
     Tripletex» further down.
   - Additional files (a generic bilag ZIP archive, a saldobalanse CSV/Excel,
     plain-language sales invoice or expense spreadsheets, customer/supplier
     list, or product list) appear in «Gjenkjente tilleggsfiler» below the
     upload card, where the person can preview («Forhåndsvis») and import them
     directly, or click «Åpne i tabellvisning» to inspect every invoice or
     expense row before importing.
   - Files meant for another page (bank statements `camt.053`, EHF invoices) are
     left out with a line pointing to Bank or Innkommende.
4. Press «Last opp og les filene». A bar shows the upload; keep the page open
   until it says «Lastet opp. Myntos leser filene nå.»
5. The card «Myntos leser filene» shows how far it has come («Leser «2025.zip»
   (1 av 2)»). **They may close the page now**: the work is on the server, and
   the result is there when they come back (the overview shows «SAF-T-filene
   er lest» with «Se over og før»).
6. «Dette blir ført» shows the review:
   - one sentence summing it up («Filene fra Tripletex gir 601 nye bilag for
     2025–2026. Regnskapet i Myntos starter da i 2025, ikke i 2026.»);
   - a row per year, with the period, the number of vouchers, the months, and
     marks «Nytt år i Myntos», «Ikke ferdig» or «… hentet før»;
   - what happens to the opening balance;
   - under «Legges til i Myntos», tiles with how many accounts, customers and
     suppliers, and avdelinger and products will be added. Each opens to a
     short list, with «Søk i listen» when it is long;
   - for Fiken's complete export, «Dokumentene i eksporten»: how many files
     will be kept and their size, a tile «dokumenter tas vare på» that opens
     to the export's folders, and «filer tas ikke vare på» with the reason for
     each (locked with a password, over 100 MB);
   - anything in red stops the post; «… merknader å lese» opens the notes.
7. Press «Før … bilag» (it names the number). This cannot be undone. The card
   shows «Myntos fører regnskapet», then for an export «Myntos tar vare på
   dokumentene» with a count, and may be closed again.
8. «Regnskapet er hentet» says what was posted, and for an export how many
   documents were kept. From there: «Se bilagene»
   (the vouchers on «Bilag»), «Inn og ut av banken», and «Avslutt …» for an
   earlier year. Every year's result and balance sheet is on «Regnskapet år
   for år» on the overview.
9. For a VAT-registered company, «Mva-meldingene det gamle programmet
   leverte» lists the VAT terms of the imported years that are over and not
   yet filed or marked. Tick the ones the old program filed and press «Merk
   som levert fra det gamle programmet». Terms where the files carry the old
   program's own VAT settlement are ticked already; the others are left for
   the person to decide. Each ticked term is marked «Sendt fra et annet
   program» on the MVA page, with the deadline as the day it was sent, so it is
   no longer overdue and Myntos will not send a melding that would replace it.
   It can be undone per term on the MVA page:
   [Mark a VAT period as filed from another program](https://myntos.no/llms/help/vat/mark-a-termin-filed-in-another-program.md).
10. Check the running year with a fresh file:
    [Compare Myntos with the previous program](https://myntos.no/llms/help/opening-balance-and-year-end/compare-myntos-with-the-previous-program.md).
11. From Tripletex, bring the receipts and invoices over in the card «Vedlegg
    fra Tripletex» further down the same page, shown when «Tripletex» is
    chosen under «Programmet du kommer fra»:
    [Bring the documents behind the vouchers over from Tripletex](https://myntos.no/llms/help/opening-balance-and-year-end/bring-the-documents-over-from-tripletex.md).
    From Fiken's complete export they are kept already, under «Dokumenter fra
    eksporten» on the same page:
    [Find the documents from Fiken's complete export](https://myntos.no/llms/help/opening-balance-and-year-end/find-the-documents-from-fikens-export.md).

«Forkast» throws away files read by mistake, before anything is posted.

## Importing sales invoices or expenses from Excel or CSV (no debits/credits)

If the person tracked invoices or expenses in Excel, Google Sheets, or a simple
list instead of a double-entry ledger, use the card **«Importer salgsfakturaer
eller utgifter fra Excel / CSV»** on `https://myntos.no/tidligere-program/`:

1. Choose **«Salgsfakturaer»** or **«Utgifter / leverandørfakturaer»**.
2. Optionally press **«Last ned mal for salgsfakturaer (.csv)»** or **«Last ned
   mal for utgifter (.csv)»** to get a ready-to-edit CSV template with Norwegian
   column headers.
3. Choose the `.xlsx` or `.csv` file under **«Velg Excel- eller CSV-fil (.xlsx,
   .csv)»**.
4. Choose import options:
   - For **Salgsfakturaer**: under «Hvordan skal fakturaene importeres?», pick
     **«Opprett som utkast (anbefalt)»** (editable drafts under «Faktura») or
     **«Utsted og bokfør direkte»** (issues compliant invoices immediately, with
     an optional «Registrer innbetaling for rader med betalingsdato» tickbox).
     Rows sharing the same invoice number are grouped onto one invoice.
   - For **Utgifter / leverandørfakturaer**: under «Standard status når
     Status-kolonnen er tom», pick **«Allerede betalt (bank)»** (books directly
     in Betalinger) or **«Ubetalt leverandørfaktura (2400)»** (registers open
     supplier bills under «Leverandørfakturaer» so payment can be registered
     against each bill). Categories (e.g. Programvare, Kontorrekvisita, Husleie)
     or 4-digit NS 4102 account numbers are matched automatically, with a
     fallback chosen under «Standard kategori hvis kolonnen mangler».
5. Press **«Forhåndsvis»** to inspect net, VAT, gross, categories, new
   customers/suppliers, and any row errors without saving anything.
6. Press the confirm button (**«Importer … fakturautkast»**, **«Utsted og bokfør
   … fakturaer»**, or **«Importer … utgifter»**), then follow **«Åpne Faktura»**,
   **«Åpne Betalinger»**, or **«Åpne Leverandørfakturaer»**.

## The notes Myntos may show

| The note starts | What it means |
| --- | --- |
| «Konto … er bankkontoen …, og er merket som bankkonto …» | The old program kept the company's bank on another account than 1920 (Tripletex keeps a farm's driftskreditt on 2390), and the file says so. The account is marked as a bank account, so «Oversikt» counts the money on it. Nothing is moved; it can be undone with «Ikke bankkonto» on «Kontoplan»: [Mark an account as a bank account](https://myntos.no/llms/help/chart-of-accounts/mark-an-account-as-a-bank-account.md) |
| «Konto … er bankkontoen …. Be en administrator eller eier merke den …» | The same, but the person may not change the kontoplan | An «Administrator» or «Eier» presses «Merk som bankkonto» on «Kontoplan» |
| «Regnskapet i Myntos starter i …, ikke i …» | The files go further back than the books in Myntos did; those years are added |
| «Filen for … har ingen saldoer per 1. januar …» | The books began in that year in the old program (the farm's Tripletex books began in June). Nothing to post as opening balance; everything is in the vouchers |
| «Inngående balanse for … (bilag …) reverseres, og en ny føres per 1. januar …» | An opening balance posted for a later year is replaced by one from the earliest file, so nothing counts twice. Accounts the person had moved in it (the driftskreditt to 1920) are moved in the new one too |
| «Årene … er ferdige i det gamle programmet, men åpne i Myntos.» | Close them under «Årsavslutning», oldest first: [What closing a year locks](https://myntos.no/llms/help/opening-balance-and-year-end/what-closing-a-year-locks.md) |
| «Bilagene har mva, og Mva-siden i Myntos regner dem med …» | The old program filed those VAT returns. **Never send them again from Myntos**; tick them under «Mva-meldingene det gamle programmet leverte» once the books are posted (step 9), or mark them one by one on the MVA page ([how](https://myntos.no/llms/help/vat/mark-a-termin-filed-in-another-program.md)) |
| «… bilag i filen har linjer på flere datoer …» | Tripletex keeps an invoice and its payment in one voucher. Myntos posts each date as its own voucher, with the date after the number (2026-1-0109) |
| «Filen fører mva på 2711 …» | Myntos keeps output VAT on 2700 and input VAT on 2710; the line's text keeps the old account |
| «… av linjene i filen har flere mva-koder …» | The old program put two rates on one line, such as a sale with both 25 and 15 % on one income account. Myntos keeps one code on a line, so each code got a line of its own on the same account, with the file's base and VAT. The MVA page and the comparison come out as in the old program |
| «… av linjene i filen fører omvendt avgiftsplikt (kode 86) som to mva-oppføringer …» | Fiken writes a service bought from abroad as the VAT owed and the same VAT deducted, both on the cost line. Myntos keeps that as one entry, and the VAT return gets both the output VAT and the deduction, as Skatteetaten wants it |
| «… av linjene i filen har mva-beløpet på motsatt side av linjen …» | Fiken writes all VAT as a debit, also on sales. Myntos put the VAT the same way as its line, so a sale is output VAT and a credit note takes it back. Read as written, every sale would have been a deduction |
| «… av linjene i filen har grunnlag 0, men mva som er satsen av linjens beløp …» | Fiken writes the base as 0. Myntos used the line's amount as the base wherever the VAT is exactly the rate of it, so the VAT return has its grunnlag |
| «Saldoene i filen går ikke i null: differansen … er underskudd for …» | The old program had not moved the year before's result to equity; it is put on 2050 |
| «Filen grupperer … som …, som ikke passer …» | A new account got Myntos's own post in the næringsspesifikasjon; the accountant can look at it under «Kontoplan» |

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Filene kunne ikke leses» with «… slutter …. Bare det siste året kan være uferdig» | A year before the last is cut short | Export that year whole, and upload again |
| «filen for … mangler. Årene må komme etter hverandre …» | A year missing between two files | Upload the missing year too |
| «… og … gjelder begge …» | Two files for one year | Upload one per year |
| «filen er regnskapet til org.nr. …» | Another company's file | Choose the right company at the top, or export this company's |
| «filen sier at den har … bilag, men Myntos fant …» | The download was cut short | Download the file again |
| «SAF-T-filen er delt i … deler …» | The program split a large file | Export a shorter period |
| «… har ingen SAF-T-fil i seg», «… er et regneark …», «… har dokumenter, men ingen SAF-T-fil» | A ZIP or workbook without the SAF-T files: from Fiken, «fiken-bilag-…», «fiken-dokumenter-…» or the Excel workbook | Upload the SAF-T file for each year, or Fiken's complete export |
| «… er en PDF, ikke en SAF-T-fil» | A printout or a receipt sent as a SAF-T file | Tripletex's printout goes in «Vedlegg fra Tripletex»; from other programs the PDFs stay in the old program's archive |
| «… har mer enn 300 000 bilagslinjer …» or «… er mer enn 1 GB XML …» | One year is more than Myntos reads from a file | Export a shorter period from the old program |
| «Myntos har allerede … bilag fra … til … som ikke kom fra filen.» (in red) | Payments already registered in Myntos for those months | «Forkast», upload again with «Til og med» the day before the first of them |
| «… av linjene har flere mva-koder med grunnlag som til sammen er mer enn linjens beløp …» (in red) | A line's VAT codes cover more than the line itself. Myntos cannot tell how much of the line each code is for, and guessing would put the wrong VAT on the melding | Report it under «Meld feil eller ønsker», naming the bilag the message lists: [Report a bug or ask for something](https://myntos.no/llms/help/feedback/report-a-bug-or-ask-for-something.md). Meanwhile, «Til og med» the day before the first of them brings over everything before it |
| «Ingenting ble ført: regnskapet har endret seg siden filene ble lest.» | Something was registered between reading and posting | Read the new review, and post again if it is right |
| «Før …» is greyed out, with «Bare en administrator eller eier kan legge til kontoer …» | The person is «Medlem» and the files need new accounts | Ask an administrator or owner to post it |
| «Regnskapsåret … er avsluttet i Myntos …» | A year in the files is closed in Myntos | Reopen it under «Årsavslutning», or leave its file out |
| «Regnskapet er ført, men ikke alle dokumentene i eksporten ble tatt vare på. …» | The books are posted; storing the export's documents stopped halfway | Press «Ta vare på resten av dokumentene»; what is kept already is not kept twice |

## Good to know

- The vouchers are not listed under «Betaling», which shows payments
  registered in Myntos. They are under «Bilag», where «Ført fra» → «Tidligere
  program» picks them out:
  [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md).
  They count in every balance, the MVA page, the year-end and the SAF-T export.
- Uploading the same files again brings only what is new; vouchers already
  brought over are skipped. «Tidligere innlesinger» lists what was posted, and
  when.
- Myntos keeps the uploaded files only until they are posted or thrown away,
  and at most 14 days. From Fiken's complete export it keeps every document
  for good once the books are posted, on no voucher. From other programs the
  documents stay in the old program's archive; keep it, with the SAF-T files:
  they are the documentation of those years.
- An opening balance on its own, without vouchers, is entered on «Inngående
  balanse»:
  [Import the opening balance from a SAF-T file](https://myntos.no/llms/help/opening-balance-and-year-end/import-a-saf-t-file.md).

## Related

- [Find the documents from Fiken's complete export](https://myntos.no/llms/help/opening-balance-and-year-end/find-the-documents-from-fikens-export.md)
- [Bring the documents behind the vouchers over from Tripletex](https://myntos.no/llms/help/opening-balance-and-year-end/bring-the-documents-over-from-tripletex.md)
- [Compare Myntos with the previous program](https://myntos.no/llms/help/opening-balance-and-year-end/compare-myntos-with-the-previous-program.md)
- [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md)
- [Move your books to Myntos](https://myntos.no/llms/help/getting-started/move-your-books-to-myntos.md)
- An agent with a key can do this through the API:
  [myntos-tidligere-program](https://myntos.no/llms/skills/myntos-tidligere-program.md)
