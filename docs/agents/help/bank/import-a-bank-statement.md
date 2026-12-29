---
title: Import a bank statement
description: How a person imports bank transactions on the Bankavstemming page in Myntos, automatically via Open Banking (PSD2) or Folio API v2 (/organisasjon/#tilkoblinger), or by uploading a camt.053 (XML), CSV, or digital PDF bank statement («Last opp PDF-kontoutskrift»), and what each refusal means. Use when someone asks how to get their bank transactions into Myntos, how to import a CSV or PDF bank statement, how to sync Folio, or why a statement file was rejected.
pages: /bank/
skill: myntos-bank
---

# Import a bank statement

Myntos compares what the bank says moved on the company's account with what
has been entered in the books. You can get transactions into «Bankavstemming»
automatically when the bank is connected via **Open Banking (PSD2)** or via
**Folio API v2** (0 kr under `/organisasjon/#tilkoblinger` → «Bank» →
«Folio»), or by uploading an ISO 20022 **`camt.053` XML** file, a bank
**`CSV`** file, or a **digital PDF bank statement**
(«Last opp PDF-kontoutskrift») from online banking. Uploaded files are archived as primary
documentation under bokføringsloven and cannot be deleted afterwards, and
nothing already posted in the ledger is changed.

## They might ask

- «Hvordan får jeg banktransaksjonene inn i Myntos?»
- «Hvordan importerer jeg en CSV-fil eller PDF-kontoutskrift fra banken?»
- «Kan jeg laste opp kontoutskriften som PDF i Myntos?»
- «Hvordan kobler jeg til Folio API for banktransaksjoner?»
- «Henter Myntos kontoutskrift automatisk fra banken?»
- «Myntos avviser filen fra banken»
- "How do I import my bank statement, CSV, or PDF into Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier» in this company. A «Leser»
  does not see the import or PSD2 sync controls.
- The bank account must already be registered on the company, under
  «Selskapet» → «Kontonummer»:
  [Add a bank account](https://myntos.no/llms/help/company-and-access/add-a-bank-account.md).
- Either an active PSD2 bank connection, a Folio API v2 connection on
  `/organisasjon/#tilkoblinger`, or a `camt.053` (`.xml`), `CSV` (`.csv`), or
  digital `PDF` (`.pdf`) statement downloaded from online banking:
  [Get a camt.053, CSV or PDF file from the bank](https://myntos.no/llms/help/bank/get-a-camt053-file-from-the-bank.md).

## Steps

### Automatic sync when PSD2 is connected

1. Open «Oversikt» → «Bankavstemming» (`https://myntos.no/bank/`).
2. When the company has an active PSD2 connection, the card «Hent direkte fra
   bank (PSD2)» appears at the top. Myntos automatically fetches updated booked
   statements from the bank in the background (twice daily) and when you open
   «Bankavstemming» if an account has not synced recently.
3. To fetch immediately on demand, press «Synkroniser alle kontoer» (or
   «Synkroniser fra bank (PSD2)» on a single account).

### Automatic sync from Folio (0 kr via API key)

1. Open «Innstillinger for selskapet» → «Tilkoblinger»
   (`https://myntos.no/organisasjon/#tilkoblinger`), filter on «Bank», and
   press «Koble til» next to **«Folio»** using an API key created at
   `https://app.folio.no/til/api-tilgang`:
   [Connect a webshop, payment provider, POS system, or bank](https://myntos.no/llms/help/company-and-access/connect-webshop-or-pos.md).
2. Press «Synkroniser nå» (or let scheduled syncing pull booked movements
   automatically). Folio transactions and balances appear directly on
   «Bankavstemming» (`/bank/`), deduplicated cleanly against any earlier Folio
   CSV imports.

### Import a camt.053 (XML) file

1. Open «Bankavstemming» (`https://myntos.no/bank/`). Check that the right
   company is shown in the page heading.
2. Open «Importer kontoutskrift» (it starts collapsed when PSD2 is connected
   and lines already exist, and open otherwise). Under «Fil fra nettbanken
   (camt.053 eller CSV)», choose or drag the `.xml` file downloaded from online
   banking.
3. Press «Importer».
4. The page answers «Importert: 12 nye bevegelser.» (with «…, 3 fantes fra
   før.» when some already existed). The movements appear under «Bevegelser på
   kontoen», and the statement under «Importerte kontoutskrifter».

### Import a CSV file

1. Open «Bankavstemming» (`https://myntos.no/bank/`) and verify the company
   name in the page heading.
2. Open «Importer kontoutskrift» if collapsed, and under «Fil fra nettbanken
   (camt.053 eller CSV)», choose or drag your `.csv` file from online banking.
3. Myntos reads the file automatically (supporting DNB, SpareBank 1, Nordea,
   Sbanken, Handelsbanken, Folio, Danske Bank, Bulder, Revolut, Wise, and
   generic CSVs) and opens «Forhåndsvisning av CSV» directly below the upload
   box.
4. Check «Bankkonto i selskapet» to confirm which registered bank account the
   CSV belongs to, review any warnings and the sample rows, and leave «Hopp
   over linjer som allerede finnes på kontoen (samme dato og beløp)» ticked if
   the period overlaps an earlier import or PSD2 sync.
5. If a column was not detected as expected, open «Tilpass kolonner
   (avansert)», adjust the delimiter or columns (date, amount or in/out,
   description, counterparty, KID, archive reference, balance, or «Snu fortegn
   på beløp»), and press «Oppdater forhåndsvisning».
6. Press «Importer … nye bevegelser» to archive the CSV and import the lines.

### Import a digital PDF bank statement

1. Open «Bankavstemming» (`https://myntos.no/bank/`) and verify the company
   name in the page heading.
2. Open «Importer kontoutskrift» if collapsed, and find
   **«Last opp PDF-kontoutskrift»**.
3. Choose or drag a digital `.pdf` statement downloaded from online banking
   (supports DNB, SpareBank 1, Nordea, Sbanken, Folio, and other Norwegian
   banks) and press **«Forhåndsvis PDF»**.
4. Review the detected bank, target bank account, period, balance verification
   status, warnings, and every extracted transaction row (if the company has
   built-in KI turned on and deterministic parsing needed AI assistance,
   double-check each row carefully).
5. Confirm the target account and press **«Importer fra PDF»**. Myntos archives
   the original PDF as primary documentation (`pdf-v1`), deduplicates against
   any overlapping `camt.053`, CSV, Folio, or PSD2 lines, and shows the new
   movements under «Bevegelser på kontoen».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Importer kontoutskrift» box | Their role is «Leser» | Ask a «Medlem», «Regnskapsfører», «Administrator» or «Eier» to import it |
| «Velg filen du lastet ned fra nettbanken.» | No file was chosen | Choose a `.xml` or `.csv` file, then press «Importer» |
| «Selskapet har ingen registrert bankkonto ennå.» or «kontoutskriften gjelder …, som ikke er registrert på dette selskapet …» with link «Legg til kontoen under Selskapet» | The bank account is missing on the company, or it is another company's statement | Check the company in the heading. If it is right, add the account (an «Administrator» or «Eier» can) and import again |
| «fant ingen datokolonne i CSV-filen …» or «fant ingen beløpskolonne …» | Unusual column headings or delimiter in the CSV | Open «Tilpass kolonner (avansert)», choose the right delimiter and columns, and press «Oppdater forhåndsvisning» |
| «filen er en PDF, ikke en CSV-fil …» | A PDF was dropped into the camt.053/CSV upload box instead of «Last opp PDF-kontoutskrift» | Upload the `.pdf` file under «Last opp PDF-kontoutskrift» and press «Forhåndsvis PDF» |
| Scanned or password-protected PDF rejected | Scanned image-only PDFs (no selectable text layer) and encrypted PDFs cannot be parsed reliably | Download a digital PDF directly from online banking, or export CSV / camt.053 instead |
| «filen er en Excel- eller ZIP-fil …» | An `.xlsx`/`.xls` or `.zip` file was selected | Export as CSV (`.csv`), camt.053 (`.xml`), or digital PDF from the bank, or save the Excel sheet as `.csv` first |
| «filen er camt.052, ikke camt.053: …» (or camt.054) | An intraday report or a payment notification, not the statement | Download camt.053 or CSV instead |
| «Kontoutskrift 1 går ikke opp: …» on camt.053 | The XML file does not add up against its own balances | Download the whole period again, untouched |
| «… er i …, som ikke er en støttet kontoutskriftsvaluta» or missing Norges Bank rate | Unsupported currency or missing daily rate | Use a supported ISO 4217 currency or enter a manual rate under «Valutakurs til NOK (valgfritt)» |
| «bankreferansen … er allerede importert med …, men denne filen sier …» | A movement already imported now has another amount or date | Nothing was imported. Ask the bank whether the statement was corrected |
| «filen er større enn 25 MB» | Too large | Export a shorter period |

## Good to know

- Importing the same file twice does nothing: «Denne filen er importert fra
  før. Ingenting nytt ble lagret.» Overlapping statements add only new lines.
- «… som banken ikke har bokført ennå, ble utelatt.» (or reserved rows in CSV)
  means pending reservations were skipped until the bank books them.
- CSV files with a verified running «Saldo» column store opening and closing
  balances for «Avstemming». CSV files without a balance column show «–» in the
  balance columns of «Importerte kontoutskrifter» so «Avstemming» never reports
  a false zero-balance discrepancy.
- On movements synced via PSD2, open «Flere valg» (or directly on reconciled
  lines) and press «Bankdetaljer» to inspect extended bank metadata from ZTL. If
  a movement matches a completed PSD2 payment initiated from Myntos (tagged
  «Betalt via PSD2»), press «Bokfør PSD2-betaling» to post the settlement
  voucher and link the bank line in one click.
- If an AI with a key imports for the person, the import may wait for their
  approval under «Godkjenning» first:
  [Approve what an AI asks](https://myntos.no/llms/help/ai/approve-what-an-ai-asks.md).

## Related

- [Get a camt.053, CSV or PDF file from the bank](https://myntos.no/llms/help/bank/get-a-camt053-file-from-the-bank.md)
- [Connect a webshop, payment provider, POS system, or bank](https://myntos.no/llms/help/company-and-access/connect-webshop-or-pos.md)
- [Connect your bank with Open Banking (PSD2)](https://myntos.no/llms/help/bank/connect-your-bank-with-psd2.md)
- [Pay bills, payroll, VAT and taxes via PSD2](https://myntos.no/llms/help/bank/pay-bills-payroll-and-vat-via-psd2.md)
- [Understand the bank reconciliation](https://myntos.no/llms/help/bank/understand-the-bank-reconciliation.md)
- [Match a bank line to a voucher](https://myntos.no/llms/help/bank/match-a-bank-line-to-a-voucher.md)
- [Download an imported bank statement](https://myntos.no/llms/help/bank/download-an-imported-bank-statement.md)
- An agent with a key can do this through the API:
  [myntos-bank](https://myntos.no/llms/skills/myntos-bank.md)
