---
title: Fetch or enter an employee tax card (skattekort)
description: How a person fetches electronic tax cards (elektronisk skattekort) from Skatteetaten or registers a manual tax card (tabellkort, prosentkort, frikort, or kildeskatt) on the Lønn page in Myntos. Use when someone asks how to get or update skattekort for an employee.
pages: /lonn/
skill: myntos-lonn
---

# Fetch or enter an employee tax card (skattekort)

Before running payroll, every employee needs a valid **skattekort** for the income year so Myntos deducts the right withholding tax (forskuddstrekk). You can fetch all employees' tax cards electronically from Skatteetaten via Maskinporten/Altinn, or enter a tax card manually under «Ansatte og skattekort».

## They might ask

- «Hvordan henter jeg skattekort fra Skatteetaten i Myntos?»
- «Hvordan legger jeg inn tabellkort, prosentkort eller frikort manuelt?»
- «Hva gjør jeg hvis en ansatt mangler skattekort?»
- "How do I fetch or update an employee's skattekort in Myntos?"

## Before they start

- They need the role «Medlem», «Administrator» or «Eier».
- The employee must already exist under «Ansatte og skattekort» on «Lønn» (`https://myntos.no/lonn/`).
- Electronic fetching from Skatteetaten uses the company's approved Altinn system user (see [Set up an Altinn system user](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md)).

## Steps

1. Open «Mer» → «Lønn» (`https://myntos.no/lonn/`) and scroll to «Ansatte og skattekort».
2. To fetch electronic tax cards for all active employees at once, click «Hent skattekort fra Skatteetaten». Myntos updates each employee's card type, table number, percentage, or frikort allowance for the year.
3. To enter or adjust a tax card manually, click the tax card action on the employee's row to open «Registrer skattekort manuelt».
4. Choose the card type (tabellkort, prosentkort, frikort, or kildeskatt / PAYE), enter the table number (e.g. `8050`) or percentage, and fill in any additional voluntary withholding if requested by the employee.
5. Click «Lagre skattekort».

## Good to know

- Under Norwegian tax law, if an employer pays salary without a valid skattekort, withholding defaults to **50 %** (skattebetalingsloven § 5-5). Fetch updated tax cards every January and whenever an employee notifies you they changed their skattekort.
- Employees on **kildeskatt (25 % PAYE)** do not receive half tax in November/December and do not use tabelltrekk.

## Related

- [Set up payroll, employees, tax cards and employments](https://myntos.no/llms/help/payroll/set-up-payroll-and-employees.md)
- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- An agent with a key can read payroll setup and preview runs: [myntos-lonn](https://myntos.no/llms/skills/myntos-lonn.md)
