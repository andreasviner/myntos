---
title: Submit, approve, and transfer employee timesheets to payroll
description: How employees clock in and out with the live stopwatch (stempling), log normal hours, overtime, and avspasering in the weekly Min uke grid, monitor flexitime balance, submit timesheet periods for manager approval, and transfer approved hours into a draft payroll run on the Timelister og stempling page in Myntos.
pages: /timelister/
skill: myntos-timer
---

# Submit, approve, and transfer employee timesheets to payroll

Employee time tracking now lives on its own standalone domain **`https://timelister.myntos.no/`** (visiting `https://myntos.no/timelister/` redirects there automatically), completely separated from the company's accounting books. Project billing, WIP, and profitability stay on «Timer og prosjekter» (`https://myntos.no/timer/`).

On `timelister.myntos.no`, employees and invited external contractors (role **«Ansatt»**) get:
- A persistent live stopwatch (**«Live stempling»**) with **Start**, **Pause**, **Gjenoppta**, and **Stopp og lagre** (subtracting break minutes).
- An inline-editable Monday–Sunday **«Ukesskjema»** grid with Norwegian public holidays, clickable activity preset chips, **«Kopier forrige uke»**, aml. § 10-4 warnings (>9 h/day or >40 h/week), **«Detaljregistrering (timer, TT:MM eller fra–til)»** (accepting decimal hours like `7,5`, exact `HH:MM` durations like `1:20`, or `Fra–Til`), flexitime balance, and non-financial CSV export. Both the weekly grid cells and «Detaljregistrering» accept `7,5` or `1:20`, and daily, weekly, and entry totals show exact durations (for example `1 t 20 min`, with three `1:20` entries totaling `4 t 00 min`).
- A private **«KI-assistent»** (`/ki/`) sharing the company's KI quota and models, strictly limited to the employee's own hours and assigned projects (zero access to books, billing rates, or colleagues).
- A manager-only **«Godkjenning & team»** tab (`/godkjenning/`) for admins and owners to inspect the team's weekly overview, bulk-approve or reject submitted periods, transfer approved payroll-linked periods to `/lonn/`, invite people with the zero-books **«Ansatt»** role, restrict project membership, and configure reusable activity presets.

## They might ask

- «Hvordan stempler jeg inn og ut i Myntos?»
- «Hvordan fører jeg overtid og avspasering i timelisten?»
- «Hvor ser jeg fleksitidssaldoen min?»
- «Hvordan godkjenner jeg en timeliste og overfører den til lønnskjøring?»
- "How do I clock in, submit weekly timesheets, and transfer overtime to payroll in Myntos?"

## Before they start

- Create at least one active project under «Timer og prosjekter» (`/timer/`).
- To submit, approve, and transfer timesheets to payroll, register the employee under «Lønn» (`/lonn/`).
- Submitting timesheets and clocking in/out require «Medlem» or higher (`ledger:write`). Approving, rejecting, and transferring to payroll require «Administrator» or «Eier» (`ledger:close`).

## Steps: clock in and out (stempling)

1. Open «Timelister» (`https://timelister.myntos.no/`, or `https://myntos.no/timelister/` which redirects there) and choose the person under «Ansatt».
2. Under «Stempling (stoppeklokke)», choose «Prosjekt», fill in «Aktivitet», pick «Timetype» (`Normaltid`, `Overtid 50 %`, `Overtid 100 %`, or `Kveld/helg`), optionally add «Beskrivelse (valgfritt)», and tick or untick «Fakturerbar tid».
3. Press «Start stempling». A live `HH:MM:SS` counter runs until stopped.
4. When done, enter any unpaid break in «Pause (min)» and press «Stopp og lagre timer». Myntos deducts the break and saves exact rounded hours to «Min uke».

## Steps: log hours, overtime, and flexitime in «Min uke»

1. Use «← Forrige uke», «Denne uken», and «Neste uke →» to open the desired ISO week.
2. Enter hours directly in any cell of «Ukesskjema (Man–Søn)» (for example `7,5` or `1:20`) and press Enter or Tab to save, or expand «Detaljregistrering (timer, TT:MM eller fra–til)» to choose «Prosjekt», «Dato», «Aktivitet», «Timetype» (including «Avspasering» when taking time off from flexitime), «Timer (eller bruk fra–til)» (placeholder «7,5 eller 1:20») or «Fra (kl.)» / «Til (kl.)» and «Pause (min)», plus an optional description, then press «Lagre timeregistrering».
3. Check the four summary cards at the top: «Timer denne uken», «Normaltid», «Overtid og tillegg», and «Fleksitidssaldo» (cumulative balance including «Inngående fleksitidssaldo (timer)»).
4. To configure weekly normal hours, internal cost rate (for project profitability), hourly wage, overtime rates, or opening flexitime balance, expand «Ansattinnstillinger (satser og fleksitid)», edit the rates, and press «Lagre innstillinger».

## Steps: submit, approve, reject, and transfer to payroll

1. Once all entries for the week are logged, press «Send inn uke til godkjenning». The week badge changes to «Innsendt».
2. Under «Innsendte timelister og overføring til lønn», an administrator or owner reviews the row:
   - Press «Godkjenn» to approve and lock the period against edits.
   - Or press «Avvis», enter «Begrunnelse for avvisning», and press «Bekreft avvisning» to unlock the period for correction and re-submission.
3. For an approved («Godkjent») period, choose «Mål for lønnsoverføring» (either «Opprett nytt utkast for periodens måned» or an existing draft (`utkast`) payroll run) and press «Overfør til lønnskjøring».
4. A confirmation banner appears with the transferred variable lines (`timelonn`, `overtid`, `tillegg`) and total amount. Press «Åpne lønnskjøring →» to inspect tax withholding, feriepenger, and AGA and post the run on «Lønn».

## Good to know

- For fixed-salary employees without an explicit «Timelønnssats (kr/t)», only overtime and evening/weekend supplements are transferred as variable lines so monthly base salary is never double-paid.
- Hours in an approved or transferred period cannot be edited or deleted. If a period has been approved but not yet transferred to payroll, a manager can press «Avvis» with a reason to reopen it.

## Related

- [Track time, projects and bill unbilled hours](https://myntos.no/llms/help/invoices/track-time-and-bill-projects.md)
- [Add overtime, bonuses, and variable lines to payroll](https://myntos.no/llms/help/payroll/handle-variable-pay-overtime-and-bonuses.md)
- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- An agent with a key can manage clock-ins, timesheets, approvals, and payroll transfers via the API: [myntos-timer](https://myntos.no/llms/skills/myntos-timer.md)
