---
title: Manage owned securities, brokerage accounts (1960), and tax formue values
description: How to add brokerage and foreign bank sub-accounts under 1960 (e.g. Nordnet), transfer funds between 1920 and 1960, import Nordnet or generic broker trade history CSVs («Importer CSV fra megler» / «Forhåndsvis CSV» / «Importer valgte transaksjoner»), book share/fund purchases (with brokerage fees), FIFO or average-cost sales, dividends, and year-end valuation adjustments directly into journal VERD, reconcile against the general ledger, and enter annual tax-wealth (formue) valuations on Verdipapirer og formue in Myntos.
pages: /verdipapirer/ /skattemelding/ /organisasjon/
skill: myntos-verdipapirer
---

# Manage owned securities, brokerage accounts (1960), and tax formue values

Use **Verdipapirer og formue** (`https://myntos.no/verdipapirer/`) to manage
brokerage and foreign deposit accounts under **1960** (such as Nordnet), post
transfers, buys, sales, dividends, and year-end valuation adjustments directly
into journal `VERD`, reconcile holdings against the general ledger, and enter
annual tax-wealth values (**skattemessige formuesverdier**) for
`https://myntos.no/skattemelding/`.

## They might ask

- «Hvordan fører jeg en konto med saldo hos Nordnet i Myntos?»
- «Støtter Myntos utenlandske bankkontoer eller meglerkontoer som underkontoer av 1960?»
- «Kan jeg importere handelshistorikk (CSV) fra Nordnet inn i Myntos?»
- «Hvordan bokfører jeg kjøp, salg, kurtasje og utbytte på aksjer og fond?»
- «Hvordan får jeg med fritaksmetoden for utbytte i skattemeldingen?»
- «Hvor registrerer jeg skattemessig formuesverdi på eiendom og aksjer?»
- "How do I track a brokerage account (1960) and book securities trades in Myntos?"

## Steps

### Add a brokerage or foreign bank account (sub-account of 1960)

1. Open «Mer» in the top menu → «Verdipapirer og formue»
   (`https://myntos.no/verdipapirer/`, also linked from **Innstillinger for
   selskapet** → **Selskapet** → **Kontonummer**).
2. Under **Megler- og bankkontoer (1960)**, open **Legg til megler- eller
   utenlandsk konto (1960)** (requires role «Administrator» or «Eier»).
3. Choose **Kontotype**:
   - **Aksjemegler / investeringskonto (1960)** (for example Nordnet)
   - **Utenlandsk bankkonto (1960)** (for example Wise, Revolut, or a Swedish/EU bank)
   - **Annen innskuddskonto (1960)** (for example a client or settlement account)
4. Enter **Navn på kontoen**, **Kontonummer / kundenummer / IBAN**, and
   **Valuta**, then press **Opprett konto (1960)**.
5. Myntos automatically creates the next free sub-account under `1960`
   (`1960`, `1961`, `1962`, ...) in the chart of accounts, marked as a bank
   account so it also appears in **Bank** (`/bank/`) for CSV statement import.

### Transfer money between bank (`1920`) and brokerage (`1960`)

1. Under **Megler- og bankkontoer (1960)**, open **Overfør mellom bank- og
   meglerkonto**.
2. Choose **Dato**, **Fra konto** (for example `1920`), **Til konto** (for
   example `1960`), **Beløp (kr)**, optional **Gebyr (valgfritt, konto 7770)**,
   and **Tekst**.
3. Check the live posting preview and press **Bokfør overføring**.
4. To undo a mistaken transfer, open **Bokførte kontooverføringer**, press
   **Reverser**, enter a reason (at least 10 characters), and press **Reverser
   overføring**.

### Register a security and book purchases, sales, dividends, or valuations

1. Under **Eide verdipapirer**, open **Legg til verdipapir**.
2. Fill in **Navn**, **Type**, **Regnskapskonto** (for example `1350` for
   long-term shares or `1810` for market-based current shares/funds), and
   optionally **Standard meglerkonto** (`1960`).
   - For a new purchase you are about to book, leave **Inngående antall** at
     `0` and **Inngående kostpris** at `0,00`.
   - For an existing holding already in your opening balance, enter its opening
     quantity and historical cost basis.
3. Leave **Omfattet av fritaksmetoden (skatteloven § 2-38, gjelder
   aksjeselskap)** unchecked by default (`false`, the safe statutory default),
   and tick it only when the holding qualifies under skatteloven § 2-38 (for
   example EEA shares or equity funds with at least 80 % equity share held by
   an AS; bonds and debt instruments never qualify), then press **Lagre
   verdipapir**.
4. Use the action buttons on the security row to post vouchers directly in
   journal `VERD`:
   - **Kjøp**: enter **Handelsdato**, **Antall andeler / aksjer**, **Kjøpesum
     uten kurtasje (kr)**, **Kurtasje / gebyr (kr)** (automatically capitalised
     into cost basis), and **Betalt fra konto** (`1960` or `1920`), then press
     **Bokfør kjøp**.
   - **Salg**: enter **Handelsdato**, **Antall som selges** (or press **Selg
     alt**), **Brutto salgssum (kr)**, **Kurtasje / gebyr (kr)**, **Utbetalt
     til konto**, and **Kostprismetode** (**FIFO (først inn, først ut)** or
     **Gjennomsnittskostpris**), then press **Bokfør salg**. Realised gain
     (`8074`) or loss (`8174`) is booked automatically.
   - **Utbytte**: enter **Utbetalingsdato**, **Brutto utbytte (kr)**, optional
     **Utenlandsk kildeskatt (kr)** (debited to `8179`), **Utbetalt til konto**,
     and **Inntektskonto** (`8090`, `8050`, or `8079`), then press **Bokfør
     utbytte**.
   - **Verdi**: enter **Dato (vanligvis 31.12.)** and **Ny bokført verdi (kr)**,
     then press **Bokfør verdiendring**. Write-downs post to `8115` (`13xx`) or
     `8100` (`18xx`), and write-ups to `8080` (respecting the historical cost
     ceiling for `13xx` fixed assets).
   - **Historikk**: inspect every posted `VERD` voucher (with links to
     `/bilag/`) and reverse an entry with **Reverser bilag** and a written
     reason (at least 10 characters) if something was booked in error.

### Import trade history from broker CSV (Nordnet / generic CSV)

1. Export your trade history (`Transaksjoner og sluttsedler` /
   `handelshistorikk`) from Nordnet (UTF-16 or UTF-8 CSV/TSV) or another
   Norwegian broker.
2. Under **Eide verdipapirer** on `https://myntos.no/verdipapirer/`, open
   **«Importer CSV fra megler»**, select the CSV/TSV file, and press
   **«Forhåndsvis CSV»**. Nothing is saved or posted yet.
3. Review the preview table:
   - Buys (`kjop`), sales (`salg`), and dividends (`utbytte`) are parsed with
     exact decimals. Separate `UTBYTTE` and `UTENLANDSK KILDESKATT` rows on the
     same date and security are automatically paired into one dividend row.
   - Bank deposits and withdrawals (`INNSKUDD` / `UTTAK`) are skipped so you
     post `1920 <-> 1960` transfers separately under «Overfør mellom bank- og
     meglerkonto» without double-booking.
   - Already-imported rows are flagged as duplicates and skipped safely.
   - Any securities not yet in your register are listed for explicit review
     with safe statutory defaults (missing securities are never created
     silently without your opt-in).
4. Choose the cash/broker account (`1960`), cost method (`FIFO` or
   `Gjennomsnittskostpris`), tick the CSV rows to include (and confirm whether
   to create any missing securities), and press **«Importer valgte transaksjoner»**
   to post all selected Nordnet/broker CSV trades (buys, sales, and dividends
   with withholding tax) atomically into journal `VERD` in chronological order.

### Check general ledger reconciliation

- The **Avstemming mot hovedboken** card compares the securities register's book
  value against the general ledger balance on each securities account (`1350`,
  `1810`, etc.) for the selected income year and flags any difference (`Avvik`)
  with a direct link to the vouchers on that account.

### Register a tax-wealth value (formuesverdi) for an income year

1. Use the year arrows (`‹` / `›`) at the top right to pick the income year.
2. Under **Skattemessige formuesverdier for …**, open **Registrer formuesverdi**.
3. Choose **Type eiendel** («Fast eiendom», «Verdipapir / aksje», or «Annen
   eiendel»).
   - For «Fast eiendom», fill in **Kommunenummer** (4 digits) and **Gnr/bnr**.
   - For «Verdipapir / aksje», link it to an owned security from **Knytt til
     verdipapir** (Myntos prefills **Beskrivelse** and **Bokført verdi i
     balansen** automatically).
4. Enter **Skattemessig formuesverdi** and press **Lagre formuesverdi**.

## Good to know

- For an AS, dividends and realised gains/losses booked in journal `VERD`
  automatically feed into **Fritaksmetoden (eide verdipapirer)** on
  `https://myntos.no/skattemelding/` for the exact income year of each event
  (100 % dividend reversal + 3 % taxable share).
- Brokerage accounts (`1960`) are excluded from outgoing sales invoices and
  `pain.001` payment files so customers are never accidentally told to pay an
  invoice into a Nordnet investment account.
- Once a security has posted `VERD` vouchers, it cannot be deleted
  (bokføringsloven § 13); use **Historikk** → **Reverser bilag** instead.

## Related

- [Add a bank, brokerage (1960), or foreign account](https://myntos.no/llms/help/company-and-access/add-a-bank-account.md)
- [See what the tax return will say](https://myntos.no/llms/help/tax-return/see-the-tax-return.md)
- [Send the tax return](https://myntos.no/llms/help/tax-return/send-the-tax-return.md)
