---
title: Understand voucher journals (bilagsserier) and numbering
description: How voucher numbering (YYYY-0001 per journal and year) and each journal series in Myntos (KONTANT, SALG, KJOP, MANUELT, IB, AVSKR, MVA, LONN, REISE, BILAG, etc.) work and why voucher numbers never have gaps under Norwegian bookkeeping law. Use when someone asks what a bilagsserie or bilagsnummer means or why numbers cannot be reused.
pages: /bilag/
skill: myntos-bilag
---

# Understand voucher journals (bilagsserier) and numbering

Norwegian bookkeeping law (bokføringsforskriften § 5-13) requires vouchers to be numbered in unbroken sequences without gaps. Myntos separates each type of bookkeeping event into its own numbered journal (**bilagsserie**) per financial year (numbered `YYYY-0001`, `YYYY-0002`, and so on within each journal, without letter prefixes on the voucher number itself), while the «Ført fra» column on «Bilag» identifies which journal created each voucher.

## They might ask

- «Hvordan fungerer bilagsserier og bilagsnumre i Myntos?»
- «Hvorfor starter ikke alle bilag i samme nummerserie?»
- «Hvorfor har flere bilag samme nummer i forskjellige bilagsserier?»
- «Hvorfor kan jeg ikke slette et bilagsnummer?»
- "What do the voucher journals (bilagsserier) and numbering mean in Myntos?"

## Before they start

- Open «Mer» → «Bilag» (`https://myntos.no/bilag/`) to see the voucher number and «Ført fra» journal on every voucher row.

## Steps

1. Open «Bilag» (`https://myntos.no/bilag/`). Each voucher is numbered `YYYY-0001` within its journal, and «Ført fra» (plus the API/SAF-T journal code) shows where it came from:
   - `KONTANT` («Betaling»): Payments recorded under «Bokfør» (`/kontantstrom/`) or bank lines.
   - `SALG` («Faktura»): Sales invoices and credit notes issued under «Faktura».
   - `KJOP` («Leverandørfakturaer»): Supplier invoices and credit notes on account `2400` under «Leverandørfakturaer» or «Innboks».
   - `MANUELT` («Manuelt bilag»): Manual debit/credit vouchers from «Manuelt bilag».
   - `IB` («Inngående balanse»): Opening balances from «Inngående balanse».
   - `IMPORT` («Tidligere program»): Historical vouchers imported from SAF-T under «Hent regnskapet fra et annet program».
   - `AVSKR` («Avskrivninger»): Depreciation and asset disposals from «Anlegg og avskrivning».
   - `MVA` («Mva-oppgjør») and `MVAJ`: VAT period settlement vouchers from «Mva-melding» and adjustments from «MVA-justeringer».
   - `LONN` («Lønnskjøringer»): Payroll runs and NAV refunds from «Lønn».
   - `REISE` («Reiseregninger og kjørebok»): Travel claims, outlays, and ENK kjørebok from «Reise og kjørebok».
   - `PERIOD` («Periodisering»), `LAAN` («Lån og utbytte»), `KORT` (corporate credit cards), `VERD` («Verdipapirer og meglerkonto»), `LAGER` (inventory), `TELLING` (stock count), `UTTAK` (farm private withdrawals), `BILAG` (settlements/Z-reports, tax settlements, customs/fishing), and `AVS` («Årsavslutning»).
2. Filter by «Ført fra» in the «Bilag» filter bar whenever you want to audit one series on its own.

## Good to know

- Unposted drafts (such as a draft invoice or draft payroll run) do **not** reserve a voucher number until posted, so deleting a draft never leaves a gap.
- Once posted, a voucher number is permanent history; corrections always receive a new linked reversal number.

## Related

- [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md)
- [Correct a posted voucher](https://myntos.no/llms/help/vouchers/correct-a-posted-voucher.md)
- [How invoice numbers work](https://myntos.no/llms/help/invoices/understand-invoice-numbers.md)
