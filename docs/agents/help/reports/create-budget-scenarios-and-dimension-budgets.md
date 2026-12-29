---
title: Create budget scenarios, department budgets, and balance or liquidity budgets
description: How a person creates multiple budget scenarios (for example Hovedbudsjett, Optimistisk, Konservativt), compares scenarios side by side against actuals, scopes a budget to a department or project dimension, and sets up balance sheet (1000-2999) or liquidity (1000-8299) budgets on the Budsjett page in Myntos. Use when someone asks about budsjettscenarier, avdelingsbudsjett, prosjektbudsjett, balansebudsjett, or likviditetsbudsjett.
pages: /budsjett/
skill: myntos-budsjett
---

# Create budget scenarios, department budgets, and balance or liquidity budgets

Beyond a single annual P&L budget, the «Budsjett» page lets a company maintain multiple **scenarios** in the same year (such as «Hovedbudsjett», «Optimistisk», and «Konservativt»), scope budgets to an **avdeling** or **prosjekt** dimension with dimension-filtered actual variance, and create **balance sheet** (`1000`–`2999`) or **liquidity** (`1000`–`8299`) budgets.

## They might ask

- «Hvordan lager jeg flere budsjettscenarier (optimistisk og konservativt) for samme år?»
- «Kan jeg sette opp et eget avdelingsbudsjett eller prosjektbudsjett i Myntos?»
- «Hvordan lager jeg et balansebudsjett eller likviditetsbudsjett for 2026?»
- «Hvor sammenligner jeg budsjettscenariene mine mot regnskapet?»
- "How do I create budget scenarios, department budgets, or balance sheet and liquidity budgets in Myntos?"

## Before they start

- Any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier») can view scenarios, variance
  tables, and PDF/CSV exports.
- Creating, editing, seeding from last year, or deleting scenarios requires role «Medlem», «Regnskapsfører», «Administrator», or «Eier».
- To budget by department or project, define at least one value under «Avdelinger og prosjekter» first. Once dimensions exist, the «Avdeling / prosjekt» selector appears automatically at the top of «Budsjett».

## Steps

1. Open «Budsjett» (`https://myntos.no/budsjett/`) and pick «Budsjettår».
2. Choose «Budsjettype»:
   - **Resultat (3000–8299)** for operating and financial P&L accounts (monthly inflows and costs).
   - **Balanse (1000–2999)** for balance sheet assets («Eiendeler») and equity/liabilities («Gjeld og egenkapital»), tracked against cumulative month-end balances including opening balances (`IB`).
   - **Likviditet (1000–8299)** for combined cash-flow inflows («Innbetalinger og finansieringstilgang») and outflows («Utbetalinger og kapitalbinding») across classes 1–8.
3. Choose an existing scenario under «Scenario», or press «+ Nytt scenario» and enter a name (for example `Optimistisk` or `Konservativt`).
4. Optional: under «Avdeling / prosjekt», keep «Hele selskapet» or select a specific department/project value. Actuals and «Kopier fra fjoråret (± %)» then filter strictly to ledger lines tagged with that dimension.
5. Seed lines from last year using «Kopier fra fjoråret (± %)» (for example `+15` % for an optimistic scenario or `-10` % for a conservative scenario), or add accounts/groups manually under «Budsjettlinjer».
6. Press «Lagre budsjett».
7. When two or more scenarios exist for the selected year, «Scenariosammenligning» appears automatically showing every saved scenario side by side with budgeted totals and live YTD actual variance («Avvik hittil (netto)»). Click «Åpne» on any row to switch straight into that scenario.
8. Use «Last ned PDF» or «Last ned CSV» to export the active scenario, budget type, and dimension scope.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Avdeling / prosjekt» selector is not visible | The company has no dimensions configured yet | Add departments or projects under «Avdelinger og prosjekter» first |
| «Fant ingen bokførte …» when copying from last year | Prior year has no postings matching the chosen «Budsjettype» and «Avdeling / prosjekt» | Enter budget lines manually under «Legg til konto» or switch to «Hele selskapet» |
| «Scenariosammenligning» card is hidden | Only one budget scope is saved for the selected year so far | Click «+ Nytt scenario» and save a second scenario to unlock side-by-side comparison |

## Good to know

- For «Balanse (1000–2999)», typing a number in «Utgående 31.12» sets that month-end target across all 12 months (instead of dividing by 12), and actuals include opening balances (`IB`) so December shows the true projected year-end balance.
- Every combination of `(Budsjettår, Scenario, Budsjettype, Avdeling / prosjekt)` is stored independently, so creating an optimistic or department budget never overwrites «Hovedbudsjett».

## Related

- [Create and compare a budget](https://myntos.no/llms/help/reports/create-and-compare-a-budget.md)
- [Seed a budget from last year](https://myntos.no/llms/help/reports/seed-a-budget-from-last-year.md)
- [Export budget and variance reports](https://myntos.no/llms/help/reports/export-budget-and-variance-reports.md)
- An agent with a key can manage scenarios, dimension budgets, and balance/liquidity budgets through the API: [myntos-budsjett](https://myntos.no/llms/skills/myntos-budsjett.md)
