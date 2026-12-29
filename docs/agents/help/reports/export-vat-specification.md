---
title: Export the VAT specification
description: How a person views and downloads the VAT specification (MVA-spesifikasjon) for any date range, summarised by SAF-T VAT code with all underlying voucher lines, as PDF or CSV on the Regnskap page in Myntos. Use when someone asks for mva-rapport, mva-spesifikasjon, or a VAT report as PDF or Excel.
pages: /regnskap/
skill: myntos-regnskap
---

# Export the VAT specification

«MVA-spesifikasjon» (bokføringsloven § 5 første ledd nr. 5) summarises every
VAT-coded ledger posting for any date range by Norwegian SAF-T VAT code, with
the full list of underlying voucher lines beneath it. Use it to review a VAT
period, answer an auditor's request, or export the VAT breakdown to PDF or
Excel.

## They might ask

- «Hvordan tar jeg ut en mva-rapport eller mva-spesifikasjon?»
- «Kan jeg laste ned mva-spesifikasjonen som PDF eller CSV?»
- «Hvilke bilag ligger bak mva-tallene i termin 2?»
- "How do I export a VAT report in Myntos?"

## Before they start

Any role with access to the books («Leser», «Revisor», «Medlem»,
«Regnskapsfører», «Administrator» or «Eier») can view and download this report.

## Steps

1. Open «Regnskap» (`https://myntos.no/regnskap/`) and select the
   «MVA-spesifikasjon» tab.
2. Choose «Fra dato» and «Til dato» (for example `2026-01-01` to `2026-02-28`
   for 1. termin, or the whole year).
3. Press «Vis». At the top you see «Sum utgående mva», «Sum inngående mva
   (fradrag)», «Netto mva å betale» (or «Netto mva til gode»), and
   «Bilagslinjer».
4. «Sammendrag per SAF-T mva-kode» shows each code's description, direction
   («Utgående mva», «Inngående mva (fradrag)», or «Ikke rapporterbar»), rate
   («Sats»), basis («Grunnlag»), «Mva-beløp», and number of lines.
5. «Underliggende bilagslinjer» lists every posted line behind those totals in
   posting-date order.
6. Press «Last ned PDF» or «Last ned CSV» to save the report.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Ingen mva-kodede posteringer i valgt periode.» | No vouchers with VAT codes have a posting date inside the selected dates | Check «Fra dato» and «Til dato» and press «Vis» |
| «fra-dato kan ikke være etter til-dato» | «Fra dato» is later than «Til dato» | Choose a valid date range and press «Vis» |

## Good to know

- The report groups lines by posting date (`gl_posting_date`), matching how
  Myntos builds the MVA-melding.
- Figures here are exact booked øre from the ledger. When filing the formal
  MVA-melding under «MVA» (`https://myntos.no/mva/`), Skatteetaten requires
  each code to be rounded to whole kroner.
- Reverse-charge codes (such as `81`) appear on both the output and deductible
  input rows in the summary, just as on the MVA-melding.

## Related

- [See what is owed for a VAT period](https://myntos.no/llms/help/vat/see-what-is-owed-for-a-termin.md)
- [Send the MVA-melding](https://myntos.no/llms/help/vat/send-the-vat-return.md)
- [See the accounts for every year](https://myntos.no/llms/help/reports/see-the-accounts-for-every-year.md)
- An agent with a key can fetch the same report:
  [myntos-regnskap](https://myntos.no/llms/skills/myntos-regnskap.md)
