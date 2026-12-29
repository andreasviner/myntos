---
title: Download the auditor documentation package (avstemmingspakke ZIP)
description: How a person runs the 6-area reconciliation as of year-end or a period cutoff date and downloads Last ned avstemmingspakke (ZIP) containing the PDF summary, five Excel CSVs, and SHA-256 manifest on /avstemming/. Use when someone asks how to export reconciliation docs for an auditor (revisor).
pages: /avstemming/ /saft/
skill: myntos-avstemming
---

# Download the auditor documentation package (avstemmingspakke ZIP)

When preparing for an audit (`revisjon`), board review, or year-end sign-off,
you can export a single ZIP archive from `/avstemming/` containing a formatted
PDF reconciliation summary, five Norwegian Excel CSV working papers, and a
cryptographic `manifest.json` with SHA-256 checksums for every file.

## They might ask

- «Hvor laster jeg ned avstemmingspakke til revisor?»
- «Hvilke filer ligger i avstemmingspakken (ZIP) fra Myntos?»
- «Kan revisor laste ned avstemmingspakken selv?»
- «Hva bør jeg sende sammen med avstemmingspakken ved revisjon?»
- "How do I download the auditor reconciliation ZIP package in Myntos?"

## Before they start

- Any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier») can run reconciliation and
  download the ZIP package.
- Make sure bank statements (`camt.053` on `/bank/`), open invoices, VAT
  returns, and A-meldinger are up to date through your cutoff date before
  exporting.

## Steps

1. Open «Mer» in the top menu → «Avstemming»
   (`https://myntos.no/avstemming/`).
2. Choose «Regnskapsår» and set «Avstemmingsdato (til og med)» (typically
   `31.12` for year-end audits).
3. Optionally tick «Hent åpne krav fra Skatteetaten (krever systembruker)» if
   you want live Skatteetaten tax/VAT balances included in the tax check.
4. Click «Oppdater avstemming» and review the summary counts («Avstemt»,
   «Avvik», «Mangler grunnlag», «Ikke relevant») across all six areas (Bank
   `1920`, Kundereskontro `1500`, Leverandørreskontro `2400`, Merverdiavgift,
   Lønn/skattetrekk/AGA/feriepenger, and Skatt).
5. Click «Last ned avstemmingspakke (ZIP)».
6. The downloaded ZIP contains:
   - `avstemming-sammendrag-<aar>.pdf`: executive summary of all 6 areas as of
     the chosen cutoff date.
   - `avstemming-oversikt.csv`: status and amounts per reconciliation area.
   - `bank-avvik.csv`: unmatched bank lines and ledger vs. bank statement
     differences.
   - `kunder-apne.csv`: open customer receivables (`1500`).
   - `leverandorer-apne.csv`: open supplier payables (`2400`).
   - `skatt-og-mva.csv`: tax (`2500`/`2540`) and VAT balances.
   - `psd2-bankstatus.csv` (included automatically when live PSD2 bank accounts
     are connected): per-account live balances, sync timestamps, and consent
     status.
   - `manifest.json`: timestamps and SHA-256 checksums proving file integrity.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Mangler grunnlag» on Bank (`1920`) inside the ZIP | No camt.053 statement covers the chosen «Avstemmingsdato» | Import the year-end camt.053 bank file on `/bank/`, press «Oppdater avstemming», and download the ZIP again |
| Auditor also asks for the full general ledger and SAF-T file | The ZIP holds reconciliation working papers, while the full ledger lives on `/saft/` and `/regnskap/` | Also export SAF-T XML from `/saft/` and «Saldobalanse» / «Hovedbok» from `/regnskap/` (or invite the auditor with role «Revisor» under `/organisasjon/`) |

## Good to know

- Inviting your auditor directly with the «Revisor» role under «Innstillinger
  for selskapet» (`/organisasjon/`) gives them read-only access to `/avstemming/`,
  `/bilag/`, `/regnskap/`, and `/saft/` so they can pull files themselves at any
  time.

## Related

- [Reconcile accounts and book tax settlement](https://myntos.no/llms/help/opening-balance-and-year-end/reconcile-accounts-and-tax-settlement.md)
- [Export trial balance and general ledger](https://myntos.no/llms/help/reports/export-trial-balance-and-general-ledger.md)
- [Check annual accounts before filing](https://myntos.no/llms/help/annual-accounts/check-annual-accounts-before-filing.md)
- An agent with a key can fetch the reconciliation ZIP through the API:
  [myntos-avstemming](https://myntos.no/llms/skills/myntos-avstemming.md)
