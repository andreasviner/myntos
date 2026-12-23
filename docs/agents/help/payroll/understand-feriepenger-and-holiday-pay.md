---
title: Understand feriepenger and June holiday pay settlement
description: How Myntos accrues holiday pay (feriepenger, 10.2 % / 12 % / 12.5 % / 14.3 %, or 0 % for someone ferieloven does not cover) on account 2940 each month, computes employer AGA on account 2780, and settles prior-year feriepenger during June payroll on the Lønn page. Use when someone asks how feriepenger works, how to run June payroll, or whether an owner who is the only employee needs holiday pay in Myntos.
pages: /lonn/
skill: myntos-lonn
---

# Understand feriepenger and June holiday pay settlement

Under the Norwegian Holidays Act (**ferieloven**), employers accrue holiday pay (**feriepenger**) on gross holiday-pay-eligible wages each month (`5020` / `2940`) together with accrued employer social security (`5401` / `2780`). The accrued balance from the previous year is normally paid out in June without withholding tax, while regular monthly salary is adjusted for the holiday weeks.

## They might ask

- «Hvordan beregnes feriepenger i Myntos?»
- «Hvordan kjører jeg feriepenger i juni?»
- «Skal jeg velge 10,2 % eller 12 % feriepenger?»
- «Må jeg ha feriepenger når jeg er eneste ansatt i eget AS?»
- «Hvorfor står feriepenger i resultatregnskapet?»
- "How does holiday pay (feriepenger) work in Myntos payroll?"
- "Can I turn off holiday pay for myself as the only employee of my company?"

## Before they start

- Verify the holiday-pay rate on «Lønn» (`https://myntos.no/lonn/`). The company-wide rate is «Standard feriepengesats» under «Lønnsinnstillinger»; one employee's own rate is «Feriepengesats (valgfritt overstyringsvalg)», reached with «Endre» on the employee's row under «Ansatte og skattekort» («Bruk selskapets standard» follows the company-wide rate):
  - **10,2 %**: statutory 4 weeks + 1 day holiday (ferieloven standard).
  - **12,0 %**: 5 weeks holiday (common tariff/company agreement).
  - **12,5 % / 14,3 %**: employees aged 60+ (extra 2,3 percentage points up to 6G).
  - **0 % (ingen feriepenger, utenfor ferieloven)**: no holiday pay and no accrual at all. Only for someone ferieloven does not cover; see «No holiday pay for an owner» below.
- If the previous year was run in another payroll program, enter the opening holiday-pay liability on account `2940` under «Inngående balanse».

## Steps

1. During regular monthly payroll runs, Myntos automatically calculates and posts monthly feriepenger accrual (`5020` debit, `2940` credit) and accrued AGA on feriepenger (`5401` debit, `2780` credit).
2. In June (or the month you settle holiday pay), open «Lønn» (`https://myntos.no/lonn/`) and go to «Ny lønnskjøring».
3. Choose the year, June, and «Utbetalingsdato (bilagsdato)».
4. Tick «Feriepengeoppgjør (juni: utbetaler opptjente feriepenger fra i fjor)».
5. Click «Forhåndsvis lønnskjøring» and verify each employee's prior-year feriepenger payout, holiday deduction (trekk i lønn for ferie), net payout, and the `2940` debit in «Planlagt lønnsbilag (journal LONN)».
6. Click «Opprett utkast», review, and click «Bokfør lønnskjøring».

## No holiday pay for an owner

Ferieloven § 2 (1) covers anyone who works «for og underordnet en annen». An
owner who is the company's only employee and answers to no one is commonly
treated as outside the Act, and then the company owes no holiday pay. Choosing
0 % is the company's own decision: Myntos does not decide who the Act covers,
and an AI helping the person should not either. Everyone else is entitled to
at least 10,2 %, and a contract cannot take that away (ferieloven § 3). If the
person is unsure, the accountant is the right one to ask.

1. On «Lønn», under «Ansatte og skattekort», click «Endre» on the owner's
   row, set «Feriepengesats (valgfritt overstyringsvalg)» to «0 % (ingen
   feriepenger, utenfor ferieloven)» and click «Lagre ansatt». Leave
   «Standard feriepengesats» at 10,2 % or more: anyone hired later starts on
   the company-wide rate, and they are owed holiday pay.
2. Payroll runs from then on post no `5020` / `2940` and no `5401` / `2780`,
   and an employment contract made from then on states the premise instead of
   a rate.

Runs already posted keep what they accrued: a posted voucher is never changed.
To adjust this year's holiday-pay accrual across all already-posted runs (for
example from 10,2 % down to 0 %, or up to 12,0 %), open «Lønnsinnstillinger» on
«Lønn» and use «Etterberegn feriepenger for året»
([Adjust feriepenger accruals for the year](https://myntos.no/llms/help/payroll/adjust-feriepenger-for-the-year.md)).
Myntos computes the exact year-to-date difference per employee, posts one
balanced adjustment voucher on `5020`/`2940` and `5401`/`2780`, and
automatically keeps account `2940` reconciliation, Sammenstillingsoppgave, and
next year's June settlement in sync.

## Good to know

- Feriepenger earned in the **previous** calendar year is paid out without withholding tax (trekkfritt) in the holiday year. Feriepenger paid out in the **same** calendar year it was earned (for example when an employee resigns mid-year, including during a June run) is subject to ordinary withholding tax and reported as taxable (`trekkpliktig`) in A-melding.
- If your company moved to Myntos without prior-year payroll runs in Myntos and you pay out holiday pay outside June (or in June for an employee leaving the same year), Myntos asks you to confirm whether the payout was earned last year (tax-free) or this year (taxable) before posting so withholding tax and next year's holiday-pay balance are never guessed wrong.
- Employer social security (AGA) is payable when feriepenger is actually paid out (both in June and on offboarding payouts in other months), at which point Myntos reverses the accrued AGA from `2780` and posts payable AGA to `2770`.

## Related

- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- [Set AGA zone and employer contributions](https://myntos.no/llms/help/payroll/set-aga-zone-and-employer-contributions.md)
- [Submit A-melding, check A03 payment info, and reconcile A07](https://myntos.no/llms/help/payroll/submit-a-melding-and-reconcile.md)
