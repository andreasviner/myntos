---
title: See your cash flow forecast
description: How a person checks their expected bank balance for the next 30, 60, 90 or 180 days on the Likviditetsprognose page in Myntos, toggles recurring invoices, payroll and VAT, inspects overdue items and downloads Norwegian Excel CSV. Use when someone asks about likviditetsprognose, cash flow forecast, or future bank balance.
pages: /likviditet/
skill: myntos-likviditet
---

# See your cash flow forecast

The «Likviditetsprognose» page calculates the company's expected bank balance
for the coming 30, 60, 90, or 180 days directly from live accounting data:
current bank and cash balances (`1920`, `1900`, other `19xx` cash accounts, and
accounts marked as bank accounts), open customer invoices (`1500`), open
supplier invoices and credit notes (`2400`), active recurring invoice
templates, open or unpaid VAT (`2700`/`2710`/`2740`), and payroll obligations
(`2930`/`2600`/`2770` plus projected monthly runs). Nothing is stored
separately, so the forecast always reflects the current books.

## They might ask

- «Hvordan ser jeg likviditetsprognosen i Myntos?»
- «Hvor ser jeg forventet banksaldo de neste 90 dagene?»
- «Hvordan vet jeg om kontoen går i minus snart?»
- «Kan jeg ta ut likviditetsprognosen til Excel?»
- "How do I view the cash flow forecast in Myntos?"

## Before they start

- Anyone with access to the company («Leser», «Revisor», «Medlem»,
  «Administrator», or «Eier») can view the cash flow forecast and download the
  CSV file.
- The forecast is read-only and never posts vouchers.

## Steps

1. Open the company menu at the top right and choose «Likviditetsprognose»
   (`https://myntos.no/likviditet/`), or press «Se hele prognosen →» inside the
   «Likviditetsprognose (90 dager)» card on the overview (`https://myntos.no/`).
2. Choose a horizon under «Horisont»: «30 dager», «60 dager», «90 dager», or
   «180 dager».
3. Under «Inkluder i prognosen», tick or untick:
   - «Faste fakturaer» (active recurring invoice templates projected across the
     horizon using each template's payment terms),
   - «Lønn, skattetrekk og AGA» (unpaid payroll accounts plus monthly net pay,
     forskuddstrekk on the next Norwegian business day after payday under the
     2026 rules, and bimonthly AGA on the 15th of odd months),
   - «Merverdiavgift (MVA)» (unfiled VAT periods and unpaid balance on `2740`,
     placed on statutory holiday-adjusted MVA deadlines).
4. If the company has a connected bank, over PSD2 or through a direct bank
   connection under «Tilkoblinger», a «Saldo fra banken» panel appears showing
   «Bokført i banken», «Disponibelt i banken», «Avvik mot hovedbok», and, with
   PSD2, «Ventende PSD2-betalinger». Tick «Start fra saldoen i banken» to
   recalculate the forecast and CSV export starting from the bank's balance
   instead of the general ledger balance.
5. Under «Diagramvisning», switch between «Per uke» and «Per måned» to update
   the two interactive charts («Forventet banksaldo per uke» / «per måned» and
   «Inn- og utbetalinger per uke» / «per måned»). Each chart also has a
   «Vis tallene» table underneath it.
5. Read the four key tiles: «Nåværende banksaldo», «Forventet sluttsaldo»,
   «Laveste saldo», and «Inn / ut i perioden». If expected cash drops below
   0 kr, a red alert banner («Varsel: forventet banksaldo går i minus») appears
   above the tiles with the exact lowest balance and date.
6. If any open items are already past their due date, open «Forfalte poster»
   to inspect them. Overdue items are kept outside the opening balance and
   projected timeline so the forecast does not assume they will automatically
   be paid today.
7. Under «Forventede bevegelser», inspect every expected inflow and outflow in
   chronological order, narrow the list with «Filtrer kategori», or follow the
   link under «Kilde» straight to «Faktura», «Leverandørfakturaer»,
   «Mva-melding», or «Lønn».
8. Press «Last ned CSV» at the top right to export the summary, bank accounts,
   weekly and monthly timelines, events, and overdue items as a Norwegian Excel
   CSV file.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Ingen forventede inn- eller utbetalinger i denne perioden.» | No open invoices, recurring templates, unfiled/unpaid VAT, or active salaried employees fall within the chosen horizon | Extend the horizon to «180 dager», or check that invoices are issued under «Faktura», bills registered under «Leverandørfakturaer», and bank balances booked |
| «Varsel: forventet banksaldo går i minus» | Projected outflows push the running balance below 0 kr on the stated date | Follow up overdue receivables under «Faktura», check «Forfalte poster», or plan liquidity cover ahead of the listed date |
| Overdue invoices are missing from the chart | Overdue open items (due before today) are deliberately excluded from the opening balance and future timeline | Expand «Forfalte poster» above «Forventede bevegelser» to review and follow them up |

## Good to know

- Foreign-currency customer invoices are converted to NOK at their locked
  issue-date rate (remaining NOK receivable on `1500`), with the original
  currency shown in the description note.
- Already-posted payroll runs are never double-counted against projected
  monthly payroll, and settled MVA terms (`2740`) are never double-counted
  against open VAT accounts (`2700`/`2710`).

## Related

- [Create and compare a budget](https://myntos.no/llms/help/reports/create-and-compare-a-budget.md)
- [Check customer and supplier open items](https://myntos.no/llms/help/reports/check-customer-and-supplier-open-items.md)
- [See the accounts for every year](https://myntos.no/llms/help/reports/see-the-accounts-for-every-year.md)
- An agent with a key can read the forecast and download CSV through the API:
  [myntos-likviditet](https://myntos.no/llms/skills/myntos-likviditet.md)
