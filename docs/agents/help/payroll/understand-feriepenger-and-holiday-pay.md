---
title: Understand feriepenger and June holiday pay settlement
description: How Myntos accrues holiday pay (feriepenger, 10.2 % / 12 % / 12.5 % / 14.3 %) on account 2940 each month, computes employer AGA on account 2780, and settles prior-year feriepenger during June payroll on the Lønn page. Use when someone asks how feriepenger works or how to run June payroll in Myntos.
pages: /lonn/
skill: myntos-lonn
---

# Understand feriepenger and June holiday pay settlement

Under the Norwegian Holidays Act (**ferieloven**), employers accrue holiday pay (**feriepenger**) on gross holiday-pay-eligible wages each month (`5020` / `2940`) together with accrued employer social security (`5401` / `2780`). The accrued balance from the previous year is normally paid out in June without withholding tax, while regular monthly salary is adjusted for the holiday weeks.

## They might ask

- «Hvordan beregnes feriepenger i Myntos?»
- «Hvordan kjører jeg feriepenger i juni?»
- «Skal jeg velge 10,2 % eller 12 % feriepenger?»
- "How does holiday pay (feriepenger) work in Myntos payroll?"

## Before they start

- Verify each employee's holiday-pay rate in «Arbeidsforhold» under «Ansatte og skattekort» on «Lønn» (`https://myntos.no/lonn/`):
  - **10,2 %**: statutory 4 weeks + 1 day holiday (ferieloven standard).
  - **12,0 %**: 5 weeks holiday (common tariff/company agreement).
  - **12,5 % / 14,3 %**: employees aged 60+ (extra 2,3 percentage points up to 6G).
- If the previous year was run in another payroll program, enter the opening holiday-pay liability on account `2940` under «Inngående balanse».

## Steps

1. During regular monthly payroll runs, Myntos automatically calculates and posts monthly feriepenger accrual (`5020` debit, `2940` credit) and accrued AGA on feriepenger (`5401` debit, `2780` credit).
2. In June (or the month you settle holiday pay), open «Lønn» (`https://myntos.no/lonn/`) and go to «Ny lønnskjøring».
3. Choose the year, June, and «Utbetalingsdato (bilagsdato)».
4. Tick «Feriepengeoppgjør (juni: utbetaler opptjente feriepenger fra i fjor)».
5. Click «Forhåndsvis lønnskjøring» and verify each employee's prior-year feriepenger payout, holiday deduction (trekk i lønn for ferie), net payout, and the `2940` debit in «Planlagt lønnsbilag (journal LONN)».
6. Click «Opprett utkast», review, and click «Bokfør lønnskjøring».

## Good to know

- Feriepenger earned in the **previous** calendar year is paid out without withholding tax (trekkfritt) in the holiday year. Feriepenger paid out in the **same** calendar year it was earned (for example when an employee resigns mid-year) is subject to ordinary withholding tax.
- Employer social security (AGA) is payable when feriepenger is actually paid out, at which point Myntos reverses the accrued AGA from `2780` and posts payable AGA to `2770`.

## Related

- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- [Set AGA zone and employer contributions](https://myntos.no/llms/help/payroll/set-aga-zone-and-employer-contributions.md)
- [Submit A-melding, check A03 payment info, and reconcile A07](https://myntos.no/llms/help/payroll/submit-a-melding-and-reconcile.md)
