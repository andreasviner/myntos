---
title: Fetch or enter an employee tax card (skattekort) and voluntary extra withholding
description: How a person fetches electronic tax cards (elektronisk skattekort) from Skatteetaten, registers a manual tax card (tabellkort, prosentkort, frikort, or kildeskatt), or configures voluntary extra tax withholding (frivillig ekstra skattetrekk) on the Lønn page in Myntos. Use when someone asks how to get or update skattekort or withhold extra tax for an employee.
pages: /lonn/
skill: myntos-lonn
---

# Fetch or enter an employee tax card (skattekort)

Before running payroll, every employee needs a valid **skattekort** for the income year so Myntos deducts the right withholding tax (forskuddstrekk). You can fetch all employees' tax cards electronically from Skatteetaten via Maskinporten/Altinn, or enter a tax card manually under «Ansatte og skattekort».

## They might ask

- «Hvordan henter jeg skattekort fra Skatteetaten i Myntos?»
- «Hvordan legger jeg inn tabellkort, prosentkort eller frikort manuelt?»
- «Hvordan trekker jeg ekstra skatt for en ansatt (frivillig ekstra skattetrekk)?»
- «Hva gjør jeg hvis en ansatt mangler skattekort?»
- "How do I fetch or update an employee's skattekort or set voluntary extra tax withholding in Myntos?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- The employee must already exist under «Ansatte og skattekort» on «Lønn» (`https://myntos.no/lonn/`).
- Electronic fetching from Skatteetaten uses the company's approved Altinn system user (see [Set up an Altinn system user](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md)).

## Steps

1. Open «Mer» → «Lønn» (`https://myntos.no/lonn/`) and select the «Ansatte og skattekort» tab.
2. To fetch electronic tax cards for all active employees at once, click «Hent skattekort fra Skatteetaten». Myntos updates each employee's card type, table number, percentage, or frikort allowance for the year without overwriting any standing voluntary extra tax withholding.
3. To enter or adjust a tax card manually, click «Skattekort» on the employee's row to open «Registrer skattekort manuelt».
4. Choose «Skattekorttype» (tabellkort, prosentkort, frikort, kildeskatt / PAYE, or mangler skattekort), enter the table number (e.g. `8000` or `8050`) or percentage, and click «Lagre skattekort».
5. To set standing **voluntary extra tax withholding** (frivillig ekstra skattetrekk, skattebetalingsloven § 5-5 andre ledd) for an employee, click «Endre» on the employee's row (or «Legg til ansatt» for a new employee), expand «Frivillig ekstra skattetrekk», enter «Ekstra beløp per måned (kr)» and/or «Minimum skatteprosent (%)», and click «Lagre ansatt».

## Good to know

- Under Norwegian tax law, if an employer pays salary without a valid skattekort, withholding defaults to **50 %** (skattebetalingsloven § 5-5). Fetch updated tax cards every January and whenever an employee notifies you they changed their skattekort.
- Voluntary extra withholding («Frivillig ekstra skattetrekk») is strictly one-way: Myntos always withholds at least the statutory skattekort amount, never less. To withhold less tax, the employee must change their skattekort with Skatteetaten.
- Standing voluntary extra tax is stored separately from the official skattekort, so clicking «Hent skattekort fra Skatteetaten» never wipes it out. During half-tax months («Halvt skattetrekk» in November/December) or on tax-free holiday-pay-only runs, standing extra tax is skipped automatically unless you explicitly enter a per-run override under «Avansert: ekstra skattetrekk» in the payroll run.
- Employees on **kildeskatt (25 % PAYE)** do not receive half tax in November/December and do not use tabelltrekk.

## Related

- [Set up payroll, employees, tax cards and employments](https://myntos.no/llms/help/payroll/set-up-payroll-and-employees.md)
- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- An agent with a key can read payroll setup and preview runs: [myntos-lonn](https://myntos.no/llms/skills/myntos-lonn.md)
