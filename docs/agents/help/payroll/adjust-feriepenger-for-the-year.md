---
title: Adjust feriepenger accruals for the year
description: How a person recalculates and adjusts year-to-date holiday pay (feriepenger) and accrued employer social security (AGA) across all posted payroll runs in an open year on the Lønn page in Myntos without reversing individual months. Use when someone asks how to fix a wrong feriepenger rate (for example 10.2 % to 0 % or 12 %) for payroll runs already posted this year.
pages: /lonn/
skill: myntos-lonn
---

# Adjust feriepenger accruals for the year

If earlier payroll runs this year were posted with the wrong holiday-pay rate
(for example 10,2 % instead of 0 % for an owner who is the only employee, or
10,2 % instead of 12,0 % after switching to 5 weeks' holiday), you do not need
to reverse every monthly payroll run. Under «Lønnsinnstillinger» on the Lønn
page, «Etterberegn feriepenger for året» compares already-booked accruals
against the chosen rate and posts one balanced adjustment voucher in the `LONN`
journal (`5020`/`2940` and `5401`/`2780`).

## They might ask

- «Hvordan endrer jeg feriepenger for alle lønnskjøringer jeg allerede har kjørt i år?»
- «Alle lønningene mine i år har 10,2 % feriepenger, kan jeg sette dem til 0 %?»
- «Vi byttet til 12 % feriepenger midt i året, hvordan etterberegner jeg?»
- "How do I adjust feriepenger for all payroll runs this year in Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier». A «Leser» can preview but not post.
- At least one posted payroll run (`Bokført`) in the income year to adjust.
- The posting date («Bokføringsdato») must fall in an open month in that income
  year (not locked under «Periodelås» and not in a closed financial year).

## Steps

1. Open «Mer» in the top menu → «Lønn» (`https://myntos.no/lonn/`) and click
   the tab «Lønnsinnstillinger».
2. Scroll to «Etterberegn feriepenger for året».
3. Choose «Inntektsår», «Ny feriepengesats» (either «Gjeldende satser (ansatte
   og innstillinger)» if you already updated rates on the company or employee
   profiles, or pick a specific rate such as «0 % (ingen feriepenger)» or
   «12,0 % (5 uker ferie)»), and «Bokføringsdato».
4. If you chose a specific rate, decide whether to keep «Oppdater også standard
   feriepengesats for fremtidige lønnskjøringer» ticked.
5. Click «Forhåndsvis justering» and check the per-employee table («Avsatt nå»,
   «Ny sats», «Ny avsetning», «Justering») and optionally expand «Bilagslinjer
   (regnskapseffekt)» to inspect the exact `5020`/`2940` and `5401`/`2780` lines.
6. Click «Bokfør feriepengejustering». Myntos posts one balanced `LONN` voucher
   and immediately updates account `2940` reconciliation («Avstemming»), annual
   Sammenstillingsoppgave, and next year's June holiday-pay settlement.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Feriepengeavsetningen stemmer allerede med valgt sats» | Booked accruals already match the selected rate | Nothing to post, or select a different rate |
| «Perioden … er låst» | The posting date's month is locked under «Periodelås» | Choose an open posting date in the same year, or unlock the month first |
| «Regnskapsåret … er avsluttet» | The income year is closed | Reopen the year under «Årsavslutning» before posting an adjustment |
| Mistake after posting | Wrong rate or year was posted | Under «Tidligere feriepengejusteringer i året», click «Reverser», enter a written reason (min 5 characters), and confirm |

## Good to know

- Posted monthly payroll runs and their payslips remain immutable in line with
  Norwegian bookkeeping law (bokføringsloven); the adjustment is recorded as
  its own traceable `LONN` voucher.
- Reversing an adjustment voucher undoes both the ledger entry (`5020`/`2940`
  and `5401`/`2780`) and the employee-level accrual totals automatically.

## Related

- [Understand feriepenger and June holiday pay settlement](https://myntos.no/llms/help/payroll/understand-feriepenger-and-holiday-pay.md)
- [Reverse or correct a posted payroll run](https://myntos.no/llms/help/payroll/reverse-or-correct-a-payroll-run.md)
- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- An agent with a key can preview, post, and reverse adjustments through the API:
  [myntos-lonn](https://myntos.no/llms/skills/myntos-lonn.md)
