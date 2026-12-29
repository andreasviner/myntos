---
title: Create and compare a budget
description: How a person creates an annual or monthly budget by account or NS 4102 group on the Budsjett page in Myntos, seeds a budget from last year's accounts (+/- %), compares budget vs. actual with charts and variance tables, and downloads PDF or Excel CSV. Use when someone asks how to make a budget, copy last year's figures, or follow up budget against regnskap.
pages: /budsjett/
skill: myntos-budsjett
---

# Create and compare a budget

The «Budsjett» page lets a company set up an annual or monthly budget for its
operating and financial P&L accounts (`3000`-`8299`), seed a new budget from
last year's actual ledger figures with an optional percentage adjustment, and
follow up live against booked figures («Budsjett mot regnskap») with monthly
charts, variance tables, and PDF/CSV exports.

## They might ask

- «Hvordan lager jeg et budsjett i Myntos?»
- «Kan jeg kopiere fjorårets tall inn i budsjettet med pluss 10 prosent?»
- «Hvor ser jeg budsjett mot regnskap og avvik?»
- «Kan jeg laste ned budsjettet som PDF eller Excel?»
- "How do I create a budget and compare it with actuals in Myntos?"

## Before they start

- Any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier») can view budgets, compare
  against actuals, and download PDF and CSV.
- Creating, editing, seeding from prior year, or deleting a budget needs the
  role «Medlem» or higher (`ledger:write`).

## Steps

1. Open «Mer» in the top menu → «Budsjett» (`https://myntos.no/budsjett/`).
2. Choose «Budsjettår» at the top right, and optionally edit «Navn på
   budsjettet» and «Notat (valgfritt)».
3. To start from last year's actuals, enter a percentage in «Justering (%)»
   (for example `5` for +5 % or `-10` for -10 %, or leave `0`) and press
   «Kopier fra fjoråret (± %)». Myntos copies last year's booked monthly
   income and costs (excluding opening balances, year-end closing vouchers, and
   tax/disposition accounts `8300`-`8999`).
4. To build or adjust lines manually under «Budsjettlinjer»:
   - Pick an account under «Legg til konto» and press «Legg til konto», or pick
     an NS 4102 group under «Eller kontogruppe» and press «Legg til gruppe».
   - Type an annual figure in «Årsbeløp» to split it evenly across all 12 months
     (any exact øre remainder is placed in December), or type individual months
     directly under «Jan» to «Des». Both income («Inntekter») and costs
     («Kostnader») are entered as positive numbers.
   - Use «Fjern» to remove an account row.
5. Press «Lagre budsjett».
6. Once saved, «Budsjett mot regnskap» appears above the editor:
   - Choose the year-to-date cutoff month in «Hittil i år t.o.m.».
   - Read the summary tiles for «Inntekter», «Kostnader» and «Resultat», the two
     monthly column charts (actual vs. budget), and «Avvik per kontogruppe og
     konto».
   - Press «Last ned PDF» for a printable landscape report or «Last ned CSV» for
     a Norwegian Excel CSV file.
7. To remove a saved budget for the selected year, press «Slett budsjett» and
   confirm.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Lagre budsjett» or «Kopier fra fjoråret (± %)» button | Their role is «Leser» | Ask an owner or «Medlem» to edit the budget, or update their role under «Innstillinger for selskapet» |
| «Fant ingen bokførte inntekter eller kostnader i …» when copying from last year | No P&L vouchers were booked in the prior financial year | Add accounts manually under «Legg til konto» and fill in «Årsbeløp» or monthly amounts |
| A row shows `-` under «Avvik (%)» | The budgeted amount for that account or group is 0 kr while actuals were booked | Normal for unbudgeted actuals; add a budget line for the account if you want a percentage variance |

## Good to know

- Saving or deleting a budget never posts a bookkeeping voucher.
- Positive variance on income and result is favourable (green); positive
  variance on costs means actual costs exceeded the budget (red).
- Accounts with actual postings in the year appear in «Avvik per kontogruppe og
  konto» even if they had no budgeted line, so unexpected costs are never hidden.

## Related

- [See the accounts for every year](https://myntos.no/llms/help/reports/see-the-accounts-for-every-year.md)
- [See income and costs, and ask what you spent](https://myntos.no/llms/help/analysis/see-income-and-costs.md)
- An agent with a key can manage budgets and read variances through the API:
  [myntos-budsjett](https://myntos.no/llms/skills/myntos-budsjett.md)
