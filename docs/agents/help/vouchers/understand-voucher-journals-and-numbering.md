---
title: Understand voucher journals (bilagsserier) and numbering
description: What each journal prefix in Myntos (KB, F, LF, M, IB, AVSKR, MVA, LONN, REISE, OPPGJ, etc.) means and why voucher numbers never have gaps under Norwegian bookkeeping law. Use when someone asks what a bilagsnummer prefix means or why numbers cannot be reused.
pages: /bilag/
skill: myntos-bilag
---

# Understand voucher journals (bilagsserier) and numbering

Norwegian bookkeeping law (bokføringsforskriften § 5-13) requires vouchers to be numbered in unbroken sequences without gaps. Myntos separates each type of bookkeeping event into its own numbered journal (**bilagsserie**) per financial year so every voucher's origin is immediately clear.

## They might ask

- «Hva betyr bokstavene foran bilagsnummeret (KB, F, LF, M, LONN, MVA)?»
- «Hvorfor starter ikke alle bilag i samme nummerserie?»
- «Hvorfor kan jeg ikke slette et bilagsnummer?»
- "What do the journal prefixes on vouchers mean in Myntos?"

## Before they start

- Open «Mer» → «Bilag» (`https://myntos.no/bilag/`) to see the journal prefix on every voucher row.

## Steps

1. Open «Bilag» (`https://myntos.no/bilag/`) and read the prefix on each voucher number:
   - `KB` — Payments recorded under «Betaling» (kontantstrøm) or bank lines.
   - `F` — Sales invoices and credit notes issued under «Faktura».
   - `LF` — Supplier invoices and credit notes on account `2400` under «Leverandørfakturaer» or «Mottatt».
   - `M` — Manual debit/credit vouchers from «Manuelt bilag», accruals, loans, or year-end adjustments.
   - `IB` — Opening balances from «Inngående balanse».
   - `AVSKR` — Depreciation and asset disposals from «Anlegg og avskrivning».
   - `MVA` — VAT period settlement vouchers and adjustments from «Mva-melding» / «Mva-justeringer».
   - `LONN` — Payroll runs and NAV refunds from «Lønn».
   - `REISE` — Travel claims, outlays, and ENK kjørebok from «Reise og kjørebok».
   - `OPPGJ` — Payment settlements (Vipps, Stripe, Klarna) and daily Z-reports from «Oppgjør og Z-rapport».
2. Filter by journal in the «Bilag» filter bar whenever you want to audit one series on its own.

## Good to know

- Unposted drafts (such as a draft invoice or draft payroll run) do **not** reserve a voucher number until posted, so deleting a draft never leaves a gap.
- Once posted, a voucher number is permanent history; corrections always receive a new linked reversal number.

## Related

- [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md)
- [Correct a posted voucher](https://myntos.no/llms/help/vouchers/correct-a-posted-voucher.md)
- [How invoice numbers work](https://myntos.no/llms/help/invoices/understand-invoice-numbers.md)
