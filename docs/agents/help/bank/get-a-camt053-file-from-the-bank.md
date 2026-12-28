---
title: Get a camt.053, CSV or PDF file from the bank
description: How a person gets bank transactions into Myntos, automatically via Open Banking (PSD2) or Folio API v2 (/organisasjon/#tilkoblinger), or by downloading an ISO 20022 camt.053 (XML), CSV, or digital PDF bank statement («Last opp PDF-kontoutskrift») from their online bank (nettbank). Use when someone asks which file format Myntos accepts, says their bank only gives CSV, PDF or Excel, asks about Folio, or asks how to get bank statements into Myntos.
pages: /bank/
skill: myntos-bank
---

# Get a camt.053, CSV or PDF file from the bank

There are five ways to get bank transactions into Myntos:

1. **Automatic Open Banking (PSD2):** If the company has an active paid plan and
   connects its Norwegian bank under «Innstillinger for selskapet» →
   «Tilkoblinger» → «Bankintegrasjon» (`/organisasjon/#tilkoblinger`), Myntos
   fetches booked statements and live balances from the bank automatically
   (scheduled twice daily in the background and when opening «Bankavstemming»
   if an account has not synced recently). No manual file download is needed.
2. **Direct Folio API v2 sync (0 kr on all plans):** Folio customers can
   connect Folio directly under «Innstillinger for selskapet» → «Tilkoblinger»
   (`/organisasjon/#tilkoblinger`) → «Bank» → «Folio» with an API key from
   `https://app.folio.no/til/api-tilgang`. Booked Folio movements, KID
   references, and balances sync directly into «Bankavstemming» (`/bank/`),
   with no PSD2 agreement required.
3. **ISO 20022 camt.053 (XML, free on all plans):** The bank's standard
   end-of-day statement format («BankToCustomerStatement»). Includes verified
   opening and closing balances, structured KID references, and bank-assigned
   transaction IDs. Recommended whenever your online bank offers it.
4. **CSV export (`.csv`, free on all plans):** Supported directly on
   «Bankavstemming» (`/bank/`). Works for DNB, SpareBank 1, Nordea, Sbanken,
   Handelsbanken, Folio, Danske Bank, Bulder, Revolut, Wise, and generic bank
   CSVs with automatic column detection and an optional column-mapping view.
5. **Digital PDF bank statement (`.pdf`, free on all plans):** Supported
   directly on «Bankavstemming» (`/bank/`) via «Last opp PDF-kontoutskrift» →
   «Forhåndsvis PDF» → «Importer fra PDF». Works for digital PDF statements
   downloaded from DNB, SpareBank 1, Nordea, Sbanken, Folio, and other
   Norwegian banks.

Scanned image-only PDFs (without selectable text), password-protected PDFs, and
binary Excel workbooks (`.xlsx` / `.xls`) cannot be imported directly: download
a digital PDF, CSV, or camt.053 from online banking, or save the Excel sheet as
CSV (`.csv`) first.

## They might ask

- «Hvilken fil skal jeg laste ned fra banken til Myntos?»
- «Kan jeg importere banktransaksjoner fra CSV-fil eller PDF-kontoutskrift?»
- «Hva er formatet Myntos krever for CSV-fil fra banken?»
- «Banken min gir meg bare PDF eller CSV, hvordan bruker jeg den?»
- «Hva er camt.053?»
- «Hvordan kobler jeg til eller importerer transaksjoner fra Folio?»
- "Which file do I download from my bank for Myntos?"
- "Can I import a CSV or PDF bank statement into Myntos?"
- "How do I connect or import transactions from Folio?"

## Before they start

- Access to the company's online bank (nettbank), or an active paid plan if
  they prefer automatic PSD2 bank integration.

## Steps

### Option A: Automatic fetch via PSD2 or Folio API v2 (no file downloads)

1. **For most Norwegian banks (PSD2, paid plans):** connect the bank once under
   «Innstillinger for selskapet» → «Tilkoblinger» → «Bankintegrasjon»
   (`https://myntos.no/organisasjon/#tilkoblinger`):
   [Connect your bank with Open Banking (PSD2)](https://myntos.no/llms/help/bank/connect-your-bank-with-psd2.md).
2. **For Folio (0 kr on all plans):** open «Innstillinger for selskapet» →
   «Tilkoblinger» (`https://myntos.no/organisasjon/#tilkoblinger`) → «Bank» →
   «Folio», paste your API key from `https://app.folio.no/til/api-tilgang`, and
   sync booked transactions straight into «Bankavstemming» (`/bank/`):
   [Connect a webshop, payment provider, POS system, or bank](https://myntos.no/llms/help/company-and-access/connect-webshop-or-pos.md).

### Option B: Download a camt.053 (XML), CSV, or digital PDF file manually

1. In the online bank, open the account's transaction list or account statement
   (kontoutskrift / transaksjonsoversikt) and choose export or download.
2. Choose the account and period (a whole month is a good unit; overlapping an
   earlier download is safe).
3. Choose **«camt.053» / «ISO 20022 XML»** if available (not camt.052 intraday
   reports and not camt.054 payment notices). If your bank does not offer
   camt.053, choose **«CSV» (`.csv`)** (including the running «Saldo» column
   when offered) or download a **digital PDF kontoutskrift** (`.pdf`).
4. Save the file untouched (do not open and re-save camt.053 in Excel).
5. In Myntos, upload the `.xml` or `.csv` file (or upload the `.pdf` under
   «Last opp PDF-kontoutskrift» → «Forhåndsvis PDF» → «Importer fra PDF») on
   «Bankavstemming»:
   [Import a bank statement](https://myntos.no/llms/help/bank/import-a-bank-statement.md).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| The online bank offers only CSV (no camt.053) | Many basic accounts and banks (Folio, Sbanken, Bulder, Revolut, Wise, or standard ENK agreements) do not include camt.053 without a corporate file agreement | Upload the `.csv` file directly on «Bankavstemming» (`/bank/`), or connect via PSD2 if your bank supports Open Banking |
| The online bank offers only Excel (`.xlsx`) | Binary Excel files cannot be uploaded directly | Open the file in Excel/LibreOffice/Numbers and choose «Save as CSV (.csv)», then upload the `.csv` file |
| The online bank offers only PDF | Digital PDF bank statements work directly on `/bank/` | Upload under «Last opp PDF-kontoutskrift», press «Forhåndsvis PDF» to check every row and balance, then press «Importer fra PDF» (scanned image-only PDFs cannot be parsed; use a digital PDF, CSV, or PSD2 instead) |
| Myntos says «filen er camt.052, ikke camt.053 …» (or camt.054) | Another ISO 20022 format was chosen | Download camt.053 (or CSV) instead |
| Myntos says «… går ikke opp …» on camt.053 | The XML file was cut short or edited | Download again and import the file untouched |

## Good to know

- Both NOK and supported foreign-currency (`EUR`, `USD`, `GBP`, `SEK`, `DKK`, …)
  statements can be imported from camt.053, CSV, or PSD2; foreign currencies are
  converted to NOK at Norges Bank's rate (or a manual exchange rate).
- The account must be registered on the company under «Selskapet» →
  «Kontonummer» before importing.
- **Folio and similar business banks:** Folio is a business bank, not an
  accounting system (so it does not export SAF-T). You can connect **Folio API
  v2** directly at **0 kr** under «Innstillinger for selskapet» →
  «Tilkoblinger» (`/organisasjon/#tilkoblinger`) → «Bank» → «Folio» with an
  API key from `https://app.folio.no/til/api-tilgang` so booked movements sync
  straight into «Bankavstemming» (`/bank/`). Manual Folio **CSV** and **PDF**
  statements also remain supported on `/bank/` for 0 kr, and card receipts and
  invoices can be uploaded or forwarded via «Innboks» (`/innkommende/`).
- **CSV bank format requirements:** Plain `.csv` bank transaction file in
  `UTF-8` (with or without BOM), `Windows-1252` (`cp1252`), or `Latin-1`,
  separated by semicolon `;`, comma `,`, or tab (up to 25 000 rows), with a
  date column (`Bokføringsdato` / `Dato` / `Date` in `YYYY-MM-DD`, `DD.MM.YYYY`,
  or `DD/MM/YYYY`) and either one signed amount column (`Beløp` / `Amount`) or
  separate `Inn`/`Ut` columns.
- **Optional CSV columns & mapping:** `Beskrivelse`/`Tekst`, `Motpart`/`Navn`,
  `KID`, `Arkivreferanse`/`Referanse`, `Saldo`, `Valuta`, and `Status` are
  detected automatically; reserved/pending rows are skipped, and unusual exports
  can be mapped manually under «Tilpass kolonner (avansert)» on `/bank/`.
- If a CSV export includes a running «Saldo» column that checks out row by row,
  Myntos stores verified opening and closing balances for «Avstemming». If a
  CSV has no balance column, all transactions still import normally for
  reconciliation, while closing-balance proof on «Avstemming» waits for a
  camt.053 file, a CSV with a balance column, or PSD2.

## Related

- [Connect your bank with Open Banking (PSD2)](https://myntos.no/llms/help/bank/connect-your-bank-with-psd2.md)
- [Connect a webshop, payment provider, POS system, or bank](https://myntos.no/llms/help/company-and-access/connect-webshop-or-pos.md)
- [Import a bank statement](https://myntos.no/llms/help/bank/import-a-bank-statement.md)
- An agent with a key can import camt.053, CSV, and digital PDF statements through the API:
  [myntos-bank](https://myntos.no/llms/skills/myntos-bank.md)
