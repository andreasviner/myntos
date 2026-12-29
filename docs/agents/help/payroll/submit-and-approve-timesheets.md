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
- A manager-only **«Godkjenning & team»** tab (`/godkjenning/`) for «Regnskapsfører», «Administrator», and «Eier» (`ledger:close`) to inspect the team's weekly overview, bulk-approve or reject submitted periods, transfer approved payroll-linked periods to `/lonn/`, restrict project membership, and configure reusable activity presets (plus invite people with the zero-books **«Ansatt»** role for «Administrator» and «Eier», `member:manage`).

## They might ask

- «Hvordan stempler jeg inn og ut i Myntos?»
- «Hvordan fører jeg overtid og avspasering i timelisten?»
- «Hvor ser jeg fleksitidssaldoen min?»
- «Hvordan godkjenner jeg en timeliste og overfører den til lønnskjøring?»
- "How do I clock in, submit weekly timesheets, and transfer overtime to payroll in Myntos?"

## Before they start

- Create at least one active project under «Timer og prosjekter» (`/timer/`).
- To transfer approved timesheets to payroll, link the person to an employee card under «Lønn» (`/lonn/`). External contractors can still log and submit hours on `timelister.myntos.no` without a payroll employee card.
- Clocking in/out, logging hours, and submitting own timesheets on `timelister.myntos.no` work for any company member, including the zero-books «Ansatt» role (`time:self:write`), as well as «Medlem», «Regnskapsfører», «Administrator», and «Eier». Approving, rejecting, and transferring to payroll under «Godkjenning & team» require «Regnskapsfører», «Administrator», or «Eier» (`ledger:close`).

## Steps: clock in and out (stempling)

1. Open «Min uke» on Myntos Timelister (`https://timelister.myntos.no/`, or `https://myntos.no/timelister/` which redirects there).
2. In the «Live stempling» card, choose a project («Prosjekt for stempling»), optionally type «Aktivitet (f.eks. Utvikling)» or click an activity preset chip, and pick «Timetype» (`Normaltid`, `Overtid 50 %`, `Overtid 100 %`, `Kveld / helg`, or `Avspasering`).
3. Press «▶ Start». A live `HH:MM:SS` counter runs across page reloads; use «⏸ Pause» and «▶ Gjenoppta» during breaks.
4. When done, enter any extra unpaid break in «Pause (min)» and press «⏹ Stopp og lagre». Myntos deducts the break and saves the entry to «Min uke».

## Steps: log hours, overtime, and flexitime in «Min uke»

1. Use «← Forrige uke», «I dag», and «Neste uke →» to open the desired ISO week (or press «Kopier forrige uke» to reuse last week's entries).
2. Enter hours directly in any cell of «Ukesskjema (Man–Søn)» (for example `7,5` or `1:20`) and press Enter or Tab to save, or expand «Detaljregistrering (timer, TT:MM eller fra–til)» to choose «Prosjekt», «Dato», «Aktivitet», «Timetype» (including «Avspasering» when taking time off from flexitime), «Timer (eller bruk fra–til)» (placeholder «7,5 eller 1:20») or «Fra (kl.)» / «Til (kl.)» and «Pause (min)», plus an optional description and «Fakturerbar tid», then press «Lagre timeregistrering».
3. Check the four summary cards at the top: «Ført denne uken», «Normal arbeidstid», «Overtid / kveld-helg», and «Fleksitidssaldo».
4. Financial rates (weekly normal hours, internal cost rate, hourly wage, overtime rates, and opening flexitime balance) are never exposed on `timelister.myntos.no`; they are configured via the API (`PUT /api/v1/companies/{company_id}/timer/ansatt-innstillinger/{employee_id}`, see [myntos-timer](https://myntos.no/llms/skills/myntos-timer.md)), while default normal weekly hours fall back to the employee's active employment under «Lønn» (`/lonn/`) or 37.50 hours.

## Steps: submit, approve, reject, and transfer to payroll

1. Once all entries for the week are logged, press «Send inn uke til godkjenning». The week badge changes to «Til godkjenning».
2. Under «Godkjenning & team» (`https://timelister.myntos.no/godkjenning/`) → «Godkjenningskø», a «Regnskapsfører», «Administrator», or «Eier» (`ledger:close`) reviews submitted rows (or ticks multiple rows and presses «Godkjenn valgte»):
   - Press «Godkjenn» to approve and lock the period against edits.
   - Or press «Avvis», enter «Begrunnelse til den ansatte (minst 3 tegn)», and press «Avvis timeliste» to unlock the period for correction and re-submission.
3. For an approved («Godkjent») payroll-linked period, press «Overfør til lønn» and confirm in the «Bekreft overføring til lønn» dialog to transfer the hours into the draft payroll run for that period's month (to target a specific existing draft `payroll_run_id`, use `POST /api/v1/companies/{company_id}/timer/timelister/perioder/{period_id}/overfor-lonn` via [myntos-timer](https://myntos.no/llms/skills/myntos-timer.md)).
4. A confirmation banner confirms the transferred payroll run period so the «Regnskapsfører», «Administrator», or «Eier» can inspect tax withholding, feriepenger, and AGA and post the run on «Lønn» (`https://myntos.no/lonn/`).

## Good to know

- For fixed-salary employees without an explicit «Timelønnssats (kr/t)», only overtime and evening/weekend supplements are transferred as variable lines so monthly base salary is never double-paid.
- Hours in an approved or transferred period cannot be edited or deleted. If a period has been approved but not yet transferred to payroll, a manager can press «Avvis» with a reason to reopen it.

## Related

- [Track time, projects and bill unbilled hours](https://myntos.no/llms/help/invoices/track-time-and-bill-projects.md)
- [Add overtime, bonuses, and variable lines to payroll](https://myntos.no/llms/help/payroll/handle-variable-pay-overtime-and-bonuses.md)
- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- An agent with a key can manage clock-ins, timesheets, approvals, and payroll transfers via the API: [myntos-timer](https://myntos.no/llms/skills/myntos-timer.md)
