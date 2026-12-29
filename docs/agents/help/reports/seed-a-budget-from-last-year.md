---
title: Seed a budget from last year's accounts
description: How a person copies last year's actual monthly income and expenses into a new budget on /budsjett/ with an optional percentage adjustment (+/- %) and refines individual lines. Use when someone asks how to copy last year's figures into a budget in Myntos.
pages: /budsjett/
skill: myntos-budsjett
---

# Seed a budget from last year's accounts

Instead of typing every account from scratch, you can seed a new budget on
`/budsjett/` directly from last year's booked monthly figures and apply an
optional growth or cost adjustment percentage across all lines.

## They might ask

- «Hvordan kopierer jeg fjorårets tall inn i et nytt budsjett?»
- «Kan jeg øke fjorårets regnskap med 10 prosent som utgangspunkt for budsjettet?»
- «Hvilke kontoer tas med når jeg kopierer fra fjoråret?»
- "How do I seed a budget from last year's actuals in Myntos?"

## Before they start

- Seeding and saving a budget requires «Medlem», «Regnskapsfører», «Administrator», or «Eier».
- The previous financial year must have posted income or expense vouchers on
  accounts `3000`–`8299`.

## Steps

1. Open `https://myntos.no/budsjett/` and select the target «Budsjettår» at the
   top right.
2. Optionally set «Navn på budsjettet» and «Notat (valgfritt)».
3. Enter a percentage in «Justering (%)», for example `0` for an exact copy,
   `10` for +10 %, or `-5` for -5 %.
4. Press «Kopier fra fjoråret (± %)». Myntos fills «Inntekter» and «Kostnader»
   with last year's actual monthly amounts for every active operating and
   financial account (`3000`–`8299`), scaled by your percentage.
5. Adjust any one-off months, new hires, or planned investments directly in the
   «Jan»–«Des» cells (or overwrite «Årsbeløp» to spread a line evenly across 12
   months).
6. Add any new accounts under «Legg til konto» or «Eller kontogruppe», or press
   «Fjern» on discontinued lines.
7. Press «Lagre budsjett» so «Budsjett mot regnskap» starts tracking live
   actuals against the new budget.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Fant ingen bokførte inntekter eller kostnader i …» | There are no booked P&L vouchers in the previous financial year | Build the budget manually using «Legg til konto» or «Legg til gruppe» |
| Tax or year-end closing lines (`8300`–`8999`) are not copied | Opening balances, year-end closing vouchers, and tax/disposition accounts are intentionally excluded | This is expected; budgets focus on operating and financial performance (`3000`–`8299`) |

## Good to know

- Seeding preserves last year's **seasonality** (for example higher summer sales
  or annual insurance renewals in a specific month), unlike typing an «Årsbeløp»
  which divides evenly across all 12 months.
- Seeding or saving a budget never creates bookkeeping vouchers.

## Related

- [Create and compare a budget](https://myntos.no/llms/help/reports/create-and-compare-a-budget.md)
- [Export budget and variance reports](https://myntos.no/llms/help/reports/export-budget-and-variance-reports.md)
- An agent with a key can seed budgets through the API:
  [myntos-budsjett](https://myntos.no/llms/skills/myntos-budsjett.md)
