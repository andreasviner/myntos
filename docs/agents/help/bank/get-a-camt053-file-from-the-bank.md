---
title: Get a camt.053 or CSV file from the bank
description: How a person gets bank transactions into Myntos, either automatically via Open Banking (PSD2) or by downloading an ISO 20022 camt.053 (XML) or CSV file from their online bank (nettbank). Use when someone asks which file format Myntos accepts, says their bank only gives CSV, PDF or Excel, or asks how to get bank statements into Myntos.
pages: /bank/
skill: myntos-bank
---

# Get a camt.053 or CSV file from the bank

There are three ways to get bank transactions into Myntos:

1. **Automatic Open Banking (PSD2):** If the company has an active paid plan and
   connects its Norwegian bank under «Mer» → «Bankintegrasjon»
   (`/organisasjon/#bankintegrasjon`), Myntos fetches booked statements and live
   balances from the bank automatically (scheduled twice daily in the background
   and when opening «Bankavstemming» if an account has not synced recently). No
   manual file download is needed.
2. **ISO 20022 camt.053 (XML, free on all plans):** The bank's standard
   end-of-day statement format («BankToCustomerStatement»). Includes verified
   opening and closing balances, structured KID references, and bank-assigned
   transaction IDs. Recommended whenever your online bank offers it.
3. **CSV export (`.csv`, free on all plans):** Supported directly on
   «Bankavstemming» (`/bank/`). Works for DNB, SpareBank 1, Nordea, Sbanken,
   Handelsbanken, Folio, Danske Bank, Bulder, Revolut, Wise, and generic bank
   CSVs with automatic column detection and an optional column-mapping view.

A PDF statement or binary Excel workbook (`.xlsx` / `.xls`) cannot be imported
directly: download CSV or camt.053 instead, or save the spreadsheet as CSV
(`.csv`) first.

## They might ask

- «Hvilken fil skal jeg laste ned fra banken til Myntos?»
- «Kan jeg importere banktransaksjoner fra CSV-fil?»
- «Hva er formatet Myntos krever for CSV-fil fra banken?»
- «Banken min gir meg bare CSV, hvordan bruker jeg den?»
- «Hva er camt.053?»
- «Banken gir meg bare PDF eller Excel, hva gjør jeg?»
- «Hvordan importerer jeg transaksjoner fra Folio?»
- "Which file do I download from my bank for Myntos?"
- "Can I import a CSV file from my bank?"
- "What CSV format does Myntos require for bank statements?"
- "How do I import transactions from Folio?"

## Before they start

- Access to the company's online bank (nettbank), or an active paid plan if
  they prefer automatic PSD2 bank integration.

## Steps

### Option A: Automatic fetch via PSD2 (no file downloads)

1. Connect the bank once under «Mer» → «Bankintegrasjon»
   (`https://myntos.no/organisasjon/#bankintegrasjon`):
   [Connect your bank with Open Banking (PSD2)](https://myntos.no/llms/help/bank/connect-your-bank-with-psd2.md).
2. Once active, Myntos fetches booked bank statements automatically (twice daily
   in the background and automatically when opening «Bankavstemming»).

### Option B: Download a camt.053 (XML) or CSV file manually

1. In the online bank, open the account's transaction list or account statement
   (kontoutskrift / transaksjonsoversikt) and choose export or download.
2. Choose the account and period (a whole month is a good unit; overlapping an
   earlier download is safe).
3. Choose **«camt.053» / «ISO 20022 XML»** if available (not camt.052 intraday
   reports and not camt.054 payment notices). If your bank does not offer
   camt.053, choose **«CSV» (`.csv`)** instead. Include the running balance
   column («Saldo») if the bank lets you choose columns.
4. Save the file untouched (do not open and re-save camt.053 in Excel).
5. In Myntos, upload the `.xml` or `.csv` file on «Bankavstemming»:
   [Import a bank statement](https://myntos.no/llms/help/bank/import-a-bank-statement.md).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| The online bank offers only CSV (no camt.053) | Many basic accounts and banks (Folio, Sbanken, Bulder, Revolut, Wise, or standard ENK agreements) do not include camt.053 without a corporate file agreement | Upload the `.csv` file directly on «Bankavstemming» (`/bank/`), or connect via PSD2 if your bank supports Open Banking |
| The online bank offers only Excel (`.xlsx`) | Binary Excel files cannot be uploaded directly | Open the file in Excel/LibreOffice/Numbers and choose «Save as CSV (.csv)», then upload the `.csv` file |
| The online bank offers only PDF | PDF statements are layout pictures rather than structured data | Look for a CSV or camt.053 export under «Transaksjoner» / «Kontobevegelser», or connect the bank with PSD2 |
| Myntos says «filen er camt.052, ikke camt.053 …» (or camt.054) | Another ISO 20022 format was chosen | Download camt.053 (or CSV) instead |
| Myntos says «… går ikke opp …» on camt.053 | The XML file was cut short or edited | Download again and import the file untouched |

## Good to know

- Both NOK and supported foreign-currency (`EUR`, `USD`, `GBP`, `SEK`, `DKK`, …)
  statements can be imported from camt.053, CSV, or PSD2; foreign currencies are
  converted to NOK at Norges Bank's rate (or a manual exchange rate).
- The account must be registered on the company under «Selskapet» →
  «Kontonummer» before importing.
- **Folio and similar business banks:** Folio is a business bank, not an
  accounting system (so it does not export SAF-T). To bring transactions from
  Folio into Myntos, export a **CSV** statement from Folio and upload it on
  «Bankavstemming» (`/bank/`), where Myntos auto-detects the Folio format for
  0 kr. Upload or forward card receipts and invoices via «Innboks»
  (`/innkommende/`).
- **CSV format requirements:** Plain `.csv` text in `UTF-8` (with or without
  BOM), `Windows-1252` (`cp1252`), or `Latin-1`, separated by semicolon `;`,
  comma `,`, or tab (up to 25 000 rows). Each row needs a booking/transaction
  date (`Bokføringsdato` / `Dato` / `Date` in `YYYY-MM-DD`, `DD.MM.YYYY`, or
  `DD/MM/YYYY`) and either one signed amount column (`Beløp` / `Amount`,
  negative for money out) or separate in/out columns (`Inn`/`Ut`,
  `Kredit`/`Debet`, or `Ut fra konto`/`Inn på konto`). Optional columns
  (`Beskrivelse`/`Tekst`, `Motpart`/`Navn`, `KID`, `Arkivreferanse`/`Referanse`,
  `Saldo`, `Valuta`, `Status`) are detected automatically; reserved/pending rows
  are skipped, and unusual exports can be mapped manually under «Tilpass
  kolonner (avansert)» on `/bank/`.
- If a CSV export includes a running «Saldo» column that checks out row by row,
  Myntos stores verified opening and closing balances for «Avstemming». If a
  CSV has no balance column, all transactions still import normally for
  reconciliation, while closing-balance proof on «Avstemming» waits for a
  camt.053 file, a CSV with a balance column, or PSD2.

## Related

- [Connect your bank with Open Banking (PSD2)](https://myntos.no/llms/help/bank/connect-your-bank-with-psd2.md)
- [Import a bank statement](https://myntos.no/llms/help/bank/import-a-bank-statement.md)
- An agent with a key can import camt.053 and CSV files through the API:
  [myntos-bank](https://myntos.no/llms/skills/myntos-bank.md)
