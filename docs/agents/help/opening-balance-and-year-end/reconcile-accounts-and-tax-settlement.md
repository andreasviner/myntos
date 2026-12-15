---
title: Reconcile accounts and book tax settlement
description: How a person runs the 6-area period and year-end reconciliation (avstemming), downloads the auditor documentation ZIP (avstemmingspakke), and books advance tax (forskuddsskatt) or tax settlement (skatteoppgjør) on the «Avstemming» page in Myntos. Use when someone asks how to reconcile accounts before year-end, export auditor documentation, or book forskuddsskatt, restskatt, or skatt til gode.
pages: /avstemming/
skill: myntos-avstemming
---

# Reconcile accounts and book tax settlement

The «Avstemming» page checks six key balance-sheet and compliance areas against
their external documentation or sub-ledgers as of a chosen date, builds a
downloadable auditor ZIP package, and lets you book advance tax
(`forskuddsskatt`) and final tax settlements (`skatteoppgjør`) with a live
Debit/Credit preview before posting.

## They might ask

- «Hvordan avstemmer jeg regnskapet før årsavslutning?»
- «Hvor laster jeg ned avstemmingspakke til revisor?»
- «Hvordan bokfører jeg forskuddsskatt i Myntos?»
- «Hvordan fører jeg skatteoppgjøret med restskatt eller skatt til gode og renter?»
- "How do I reconcile my ledger and book tax settlement in Myntos?"

## Before they start

- Anyone with access to the company (including «Revisor» and «Leser») can run
  reconciliation, download the ZIP package, and preview a «Skatteoppgjør».
- Booking «Forskuddsskatt» or «Skatteoppgjør» creates an immutable voucher in
  journal `BILAG` and requires «Medlem», «Administrator», or «Eier».
- The payment or settlement date must be in an open month (not locked on
  «Periodelås og hendelseslogg» and not in a closed financial year).

## Steps

### 1. Run the 6-area reconciliation

1. Click the company name in the top right corner and choose «Avstemming», or
   click «Avstemming» in the note at the bottom of «Oversikt», or open
   `https://myntos.no/avstemming/`.
2. Choose «Regnskapsår» and «Avstemmingsdato (til og med)».
3. Optionally tick «Hent åpne krav fra Skatteetaten (krever systembruker)» to
   compare open Skatteetaten claims side by side with accounts `2500` and `2540`.
4. Click «Oppdater avstemming».
5. Review the summary tiles («Avstemt», «Avvik», «Mangler grunnlag»,
   «Ikke relevant») and the six reconciliation cards:
   - **Bank (`1920`)** vs. the latest imported camt.053 statement and unmatched
     bank lines (links to `/bank/`).
   - **Kundereskontro (`1500`)** vs. open customer receivables (links to
     `/faktura/`).
   - **Leverandørreskontro (`2400`)** vs. open supplier payables (links to
     `/leverandorfaktura/`).
   - **Merverdiavgift (`2700`, `2710`, `2711`, `2740`)** vs. filed MVA returns
     (links to `/mva/`).
   - **Lønn, skattetrekk, AGA og feriepenger (`5000`, `2600`, `2770`, `2940`)**
     vs. A07 / accepted A-meldinger and accrued holiday pay (marked
     «Ikke relevant» when the company has no employees or payroll postings; links
     to `/amelding/`).
   - **Skatt og Skatteetaten (`2500`, `2540`)** plus optional live Krav og
     betalinger totals (links to `/meldinger/`).

### 2. Download the auditor documentation package (ZIP)

1. Verify that «Regnskapsår» and «Avstemmingsdato (til og med)» match the period
   your auditor needs.
2. Click «Last ned avstemmingspakke (ZIP)».
3. The ZIP archive contains `avstemming-sammendrag-<aar>.pdf`, five Norwegian
   Excel CSV files (`avstemming-oversikt.csv`, `bank-avvik.csv`,
   `kunder-apne.csv`, `leverandorer-apne.csv`, `skatt-og-mva.csv`), an
   additional `psd2-bankstatus.csv` when live PSD2 bank accounts are connected,
   and `manifest.json` with SHA-256 checksums for every file.

### 3. Book advance tax (forskuddsskatt)

1. Scroll to «Forskuddsskatt og skatteoppgjør» and open the card «Bokfør
   forskuddsskatt».
2. Fill in «Inntektsår», «Betalingsdato», «Betalt beløp (kr)», and optionally
   «Termin (valgfritt)» and «Bilagstekst (valgfritt)».
3. Check the Debit/Credit lines under «Forhåndsvisning av bilag» (or click
   «Forhåndsvis bilag» to validate against period locks):
   - **AS**: Debet `2540 Forskuddsskatt` / Kredit `1920 Bankinnskudd`.
   - **ENK**: Debet `2060 Privatuttak` / Kredit `1920 Bankinnskudd` (personal
     advance tax is never a deductible business expense).
4. Click «Bokfør forskuddsskatt».

### 4. Preview and book tax settlement (skatteoppgjør)

1. In the card «Bokfør skatteoppgjør», enter «Inntektsår», «Oppgjørsdato», and
   «Fastsatt skatt (kr)» from Skatteetaten's skatteoppgjør.
2. Leave «Betalt forskuddsskatt, 2540 (valgfritt)» and «Tidligere avsatt skatt,
   2500 (valgfritt)» blank to use the current ledger balances, or override them
   if needed.
3. Enter «Renter (kr, valgfritt)» if the assessment includes interest: a positive
   number is tax-free «rentegodtgjørelse» on `8050` (sktl. § 5-15), while a
   negative number is non-deductible «rentetillegg» on `8150` (sktl. § 6-15).
4. Tick «Før betaling eller utbetaling direkte mot konto 1920 Bank i samme bilag»
   if the bank settlement happens in the same voucher; otherwise the net amount
   stays on `2500` until paid or refunded.
5. Click «Forhåndsvis skatteoppgjør» and inspect every Debit and Credit line and
   the notes.
6. Click «Bokfør skatteoppgjør» to post the immutable voucher in `BILAG`.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang her. …» | Their role is «Leser» or «Revisor» | They can still download the ZIP and preview «Skatteoppgjør»; an «Eier», «Administrator», or «Medlem» must book vouchers |
| «perioden YYYY-MM er låst» | The date falls inside a locked calendar month | Unlock the month with a written reason on «Periodelås og hendelseslogg» (`/perioder/`) or use the actual settlement date |
| «Mangler grunnlag» on Bank (`1920`) | No camt.053 bank statement is imported up to the cutoff date | Import the latest camt.053 file under «Bankavstemming» (`/bank/`) |
| «Avvik» on Kundereskontro (`1500`) or Leverandørreskontro (`2400`) | Manual voucher or unallocated posting on `1500`/`2400` without a party | Open `/regnskap/` («Kunde- og leverandørspesifikasjon») or `/bilag/` to inspect the unallocated entry |

## Related

- [Lock and unlock a month (periodelås)](https://myntos.no/llms/help/opening-balance-and-year-end/lock-and-unlock-a-month.md)
- [Close a financial year](https://myntos.no/llms/help/opening-balance-and-year-end/close-a-financial-year.md)
- [Check claims and payments with Skatteetaten](https://myntos.no/llms/help/overview/check-skatteetaten-claims-and-payments.md)
- An agent with a key can run reconciliation, download the ZIP, and book tax
  settlements through the API:
  [myntos-avstemming](https://myntos.no/llms/skills/myntos-avstemming.md)
