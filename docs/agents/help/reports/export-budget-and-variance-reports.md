---
title: Export budget and variance reports to PDF or Excel CSV
description: How a person selects the year-to-date cutoff month, reads Avvik per kontogruppe og konto, and downloads printable PDF or Norwegian Excel CSV budget vs. actual reports on /budsjett/. Use when someone asks how to export a budget or variance report from Myntos.
pages: /budsjett/
skill: myntos-budsjett
---

# Export budget and variance reports to PDF or Excel CSV

Once a budget is saved on `/budsjett/`, «Budsjett mot regnskap» compares your
budget against booked actuals month by month and lets you export the full
variance table as a printable landscape PDF or a Norwegian Excel CSV file.

## They might ask

- «Hvordan laster jeg ned budsjett mot regnskap som PDF eller Excel?»
- «Hvordan velger jeg hvilken måned avvikene skal beregnes til og med?»
- «Hva betyr røde og grønne avvik i budsjettrapporten?»
- "How do I export a budget variance report in Myntos?"

## Before they start

- Any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier») can view and export saved
  budgets.
- A budget must already be saved for the chosen «Budsjettår».

## Steps

1. Open `https://myntos.no/budsjett/` and choose «Budsjettår».
2. Under «Budsjett mot regnskap», select the cutoff month in «Hittil i år
   t.o.m.». Both the summary tiles («Inntekter», «Kostnader», «Resultat») and
   the «Budsjett (hittil)» / «Regnskap (hittil)» columns update immediately.
3. Review «Avvik per kontogruppe og konto» to check each group and account's
   «Avvik (kr)», «Avvik (%)», full-year «Budsjett (år)», and «Regnskap (år)».
4. Press «Last ned PDF» to download a formatted landscape report suitable for
   board packs or bank meetings, or press «Last ned CSV» to download a
   semicolon-separated CSV ready for Norwegian Excel.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Budsjett mot regnskap» is not shown | No budget has been saved for the chosen «Budsjettår» yet | Create or seed a budget and press «Lagre budsjett» first |
| «Avvik (%)» shows `-` on a row | The budgeted figure for that account or group is 0 kr while actuals were posted | Expected when actuals occur on an unbudgeted account; add a line for the account if you want a percentage |

## Good to know

- Accounts with booked actuals appear in «Avvik per kontogruppe og konto» and in
  the PDF/CSV export even if they were left out of the budget, so unbudgeted
  costs are never hidden.
- Green variance means better than budget (higher income or lower costs); red
  variance means worse than budget (lower income or higher costs).

## Related

- [Create and compare a budget](https://myntos.no/llms/help/reports/create-and-compare-a-budget.md)
- [Seed a budget from last year's accounts](https://myntos.no/llms/help/reports/seed-a-budget-from-last-year.md)
- An agent with a key can read and export budget variances through the API:
  [myntos-budsjett](https://myntos.no/llms/skills/myntos-budsjett.md)
