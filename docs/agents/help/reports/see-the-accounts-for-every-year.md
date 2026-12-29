---
title: See the accounts for every year
description: How a person sees the profit and loss account (resultatregnskap) and the balance sheet (balanse) in Myntos, either year by year or for a custom date range, and downloads them as PDF or CSV on the Regnskap page. Use when someone asks where to see last year's result, earlier years, a quarterly result, or how to export resultatregnskap and balanse.
pages: /regnskap/ /
skill: myntos-regnskap
---

# See the accounts for every year

The overview shows one year, the current one. The «Regnskap» page shows
«Resultat og balanse» both year by year (including years brought over from
another program) and for any custom date range, alongside the other statutory
accounting reports (saldobalanse, hovedbok, kunde- og leverandørspesifikasjon,
and MVA-spesifikasjon). Nothing on the page changes the books.

## They might ask

- «Hvor ser jeg regnskapet for i fjor?»
- «Kan jeg se resultatregnskap og balanse for første kvartal?»
- «Hvordan laster jeg ned resultat og balanse som PDF eller Excel?»
- «Jeg hentet 2025 fra Tripletex, men forsiden viser bare null. Hvor er det?»
- "Where do I see previous years or export the income statement in Myntos?"

## Before they start

Any role with access to the books («Leser», «Revisor», «Medlem»,
«Regnskapsfører», «Administrator» or «Eier») can see and download reports.

## Steps

1. On the overview (`https://myntos.no/`), press «Regnskapet år for år» at the
   top right, beside «Registrer inntekt» and «Registrer utgift», or open «Mer»
   in the top menu → «Regnskapet år for år». The page is
   `https://myntos.no/regnskap/`.
2. The first tab, «Resultat og balanse», opens by default in «År for år» mode.
   Each year is a column, newest first, showing «avsluttet», «ikke avsluttet»,
   «ført til …», or «ingen bilag». With more than four years, «Vis alle …
   årene» at the top right shows the rest.
3. To see a custom period (such as a quarter or a half-year), press «Valgt
   periode», choose «Fra dato» and «Til dato», and press «Vis».
   «Resultatregnskap» then shows income and costs for that range, and «Balanse»
   shows the balance sheet per «Til dato». Press «År for år» to return to the
   side-by-side yearly table.
4. «Resultatregnskap» lists «Salgsinntekter», «Andre driftsinntekter», «Sum
   driftsinntekter», «Varekostnad», «Lønnskostnad», «Avskrivninger», «Andre
   driftskostnader», «Sum driftskostnader», «Driftsresultat», the financial
   lines, «Resultat før skattekostnad», «Skattekostnad», and «Årsresultat».
   Lines with nothing on them are left out.
5. «Balanse» lists what the company owns («Sum eiendeler») and its equity and
   liabilities («Sum egenkapital og gjeld»). The two sums are always equal.
6. Press «Last ned PDF» for a printable PDF or «Last ned CSV» for a
   Norwegian Excel CSV (semicolon-delimited, UTF-8). The export follows the
   active view («År for år» or «Valgt periode»).
7. To see what is behind a figure, see
   [Find what is behind a figure](https://myntos.no/llms/help/reports/find-what-is-behind-a-figure.md).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Ingenting er ført ennå» | No voucher is posted in any year | Register payments, or bring the books over: [Bring your books over from SAF-T files](https://myntos.no/llms/help/opening-balance-and-year-end/bring-your-books-over-from-saf-t-files.md) |
| A year reads «ingen bilag» and all zeros | Nothing is posted in that year yet, often the current year after importing only last year | Import that year from the old program as well, or register its payments and import the bank statements |
| «Udisponert resultat» under equity | The year (or an earlier one) is not closed, so its result has not been moved to equity yet | Normal for a year still running; a year that is over is closed under «Årsavslutning»: [Close a financial year](https://myntos.no/llms/help/opening-balance-and-year-end/close-a-financial-year.md) |
| «fra-dato kan ikke være etter til-dato» | «Fra dato» is later than «Til dato» | Set «Fra dato» on or before «Til dato» and press «Vis» |

## Good to know

- The figures are read off what is posted, without VAT. They are not a filed
  årsregnskap or skattemelding.
- A reversed voucher and its reversal cancel out, so a corrected payment counts
  once.
- The overview's «Inn i år» and «Ut i år» are money through the bank this
  year, which is not the same as income and costs: an invoice not yet paid is
  income here but not money in.

## Related

- [Find what is behind a figure in the accounts](https://myntos.no/llms/help/reports/find-what-is-behind-a-figure.md)
- [Export the trial balance and general ledger](https://myntos.no/llms/help/reports/export-trial-balance-and-general-ledger.md)
- [Check customer and supplier open items](https://myntos.no/llms/help/reports/check-customer-and-supplier-open-items.md)
- [Export the VAT specification](https://myntos.no/llms/help/reports/export-vat-specification.md)
- An agent with a key can read and export the same reports:
  [myntos-regnskap](https://myntos.no/llms/skills/myntos-regnskap.md)
