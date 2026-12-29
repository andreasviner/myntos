---
title: Record NAV sick-pay and parental-leave refunds
description: How a person registers, books, and settles NAV refunds (sykepenger, foreldrepenger, or pleiepenger) including automatic AGA reduction on the Lønn page in Myntos. Use when someone asks how to book refusjon fra NAV or sykepenger in Myntos.
pages: /lonn/
skill: myntos-lonn
---

# Record NAV sick-pay and parental-leave refunds

When an employer continues paying full salary while an employee is on sick leave (beyond the 16-day employer period, arbeidsgiverperioden), parental leave (**foreldrepenger**), or care leave (**pleiepenger**), NAV reimburses the company. Recording the refund under «NAV-refusjon (sykepenger og foreldrepenger)» posts the receivable (`1579`), credits the refund account (`5800` or `5820`), and automatically reduces payable employer social security (`2770` / `5400`).

## They might ask

- «Hvordan bokfører jeg refusjon av sykepenger fra NAV i Myntos?»
- «Hvor fører jeg foreldrepenger som refunderes fra NAV?»
- «Hvordan reduseres arbeidsgiveravgiften ved NAV-refusjon?»
- "How do I record a NAV sick-pay refund in Myntos?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- Have the NAV refund decision (vedtak / utbetalingsmelding) showing the employee, period, refund type, and gross amount.

## Steps

1. Open «Mer» → «Lønn» (`https://myntos.no/lonn/`) and scroll to «NAV-refusjon (sykepenger og foreldrepenger)».
2. Fill in the employee, refund type (sykepenger, foreldrepenger, or pleiepenger), period, and amount.
3. Save and book the refund claim so Myntos posts the double-entry voucher (debit `1579`, credit `5800`/`5820`, plus the AGA adjustment on `2770`/`5400`).
4. When NAV transfers the money to the company's bank account, click «Registrer utbetalt» on the refund row and enter the payout date so `1920 Bankinnskudd` is debited and `1579` is cleared.

## Good to know

- Employer social security (AGA) is refunded in the **same termin** in which NAV pays out the reimbursement (or as reported via A-melding). Reconcile `5800`/`5820` and `2770` against the A07 report under «A-melding».
- If NAV pays the employee directly instead of reimbursing the employer, do not register a NAV refund claim; instead reduce the employee's gross salary in the monthly payroll run for the NAV-covered days.

## Related

- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- [Submit A-melding, check A03 payment info, and reconcile A07](https://myntos.no/llms/help/payroll/submit-a-melding-and-reconcile.md)
- [Set AGA zone and employer contributions](https://myntos.no/llms/help/payroll/set-aga-zone-and-employer-contributions.md)
