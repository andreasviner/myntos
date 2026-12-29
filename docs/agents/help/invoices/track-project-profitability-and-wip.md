---
title: Track project profitability, WIP, and fixed-price a-konto invoicing
description: How a person configures fixed-price (fastpris) projects, NOK cost budgets, and sub-projects, inspects live project profitability (dekningsbidrag, dekningsgrad, WIP, internal labor cost, and GL dimension expenses), exports profitability CSV, and creates draft a-konto milestone invoices on Timer og prosjekter in Myntos.
pages: /timer/
skill: myntos-timer
---

# Track project profitability, WIP, and fixed-price a-konto invoicing

«Timer og prosjekter» (`/timer/`) supports full Norwegian project accounting (**prosjektregnskap**): hourly (`Timepris`) and fixed-price (`Fastpris`) projects, NOK cost budgets, sub-project hierarchies, live work-in-progress (**WIP / opptjent ikke fakturert**), internal labor costing, posted general-ledger expenses via SAF-T dimensions, gross margin (**dekningsbidrag** and **dekningsgrad %**), CSV export, and draft **a-konto** milestone invoicing.

## They might ask

- «Hvordan setter jeg opp et fastprisprosjekt og fakturerer a-konto?»
- «Hvor ser jeg dekningsbidrag, dekningsgrad og opptjent ikke fakturert (WIP) på et prosjekt?»
- «Hvordan får jeg regnskapsførte kostnader fra hovedboken inn i prosjektregnskapet?»
- «Hvordan eksporterer jeg prosjektlønnsomhet til Excel / CSV?»
- "How do I track project profitability, WIP, and fixed-price milestones in Myntos?"

## Before they start

- Creating/editing projects and creating draft a-konto invoices require «Medlem» or higher (`ledger:write`). Inspecting profitability and exporting CSV work for «Leser» too (`ledger:read`).
- For internal labor cost to calculate automatically on employee hours, set each employee's `internal_cost_rate` via the API (`PUT /api/v1/companies/{company_id}/timer/ansatt-innstillinger/{employee_id}`, see [myntos-timer](https://myntos.no/llms/skills/myntos-timer.md)); per-employee internal cost rates are not exposed on `timelister.myntos.no` or `/timer/`.
- To include posted general-ledger income and costs in project profitability, every project you create automatically gets a matching SAF-T **PROSJEKT** accounting dimension (kept in sync if you rename or deactivate the project). Tag sales invoices (`/faktura/`), incoming bills (`/innkommende/`), bank lines (`/bank/`), cashflow entries (`/kontantstrom/`), or travel/mileage drives (`/reise/` and the mobile app) with the project, and they flow into the same project ledger automatically.

## Steps: set up a fixed-price project, NOK budget, or sub-project

1. Open «Timer og prosjekter» (`https://myntos.no/timer/`).
2. In «Nytt prosjekt» (or after pressing «Rediger» on an existing project):
   - Choose «Faktureringstype»: «Timepris» or «Fastpris».
   - For «Fastpris», fill in «Fastpris eks. mva (kr)» and current «Fremdrift (%)».
   - Optionally enter «Kostnadsbudsjett (kr) (valgfritt)» and select «Overordnet prosjekt (valgfritt)» to nest a sub-project under a parent project.
3. Press «Lagre prosjekt» (or «Oppdater prosjekt»).

## Steps: inspect project profitability and WIP

1. Find the project under «Prosjekter» and press «Lønnsomhet».
2. The «Prosjektlønnsomhet og WIP» panel opens with an optional year selector (**«Alle år»** or a specific financial year) and exact NOK figures:
   - «Fakturert inntekt (utstedt)» (issued linked invoices minus credit notes), separate GL `3xxx` project income (such as grants/tilskudd, never double-counting linked invoices), and draft invoices.
   - «Opptjent ikke fakturert (WIP)»: unbilled billable hours and outlays on `Timepris`, or `Fastpris × Fremdrift % − Fakturert inntekt` on `Fastpris` (negative if billed ahead of progress).
   - «Intern lønnskostnad» (all logged hours × each employee's internal cost rate).
   - «Direkte kostnader» (rebill outlay cost + posted GL cost lines tagged with the project's dimension value, without double-counting vouchers already entered as outlays).
   - «Dekningsbidrag» and «Dekningsgrad» (`%`), plus «Gjenstående kostnadsbudsjett» and «Gjenstående kontraktsverdi».
   - **«Resultat per konto (bokført)»**: a grouped per-NS-4102-account breakdown of posted project income and costs with direct links to the voucher journal (`/bilag/`).
3. If the project has sub-projects, tick «Inkluder underprosjekter» to view consolidated totals across the project tree.
4. To download all projects for Norwegian Excel, press «Eksporter lønnsomhet (CSV)» at the top right.

## Steps: create a draft a-konto invoice for a fixed-price project

1. On a «Fastpris» project card (with a customer and fixed price set), press «Fakturer a-konto →».
2. In the «Fakturer a-konto (fastpris)» dialog:
   - Choose «Beregn ut fra»: «Prosentandel av fastpris (%)» or «Eksakt beløp eks. mva (kr)».
   - Fill in «Prosentandel (%)» or «Beløp eks. mva (kr)» and an optional «Beskrivelse (valgfritt)».
   - Keep «Oppdater fremdrift (%) automatisk» ticked to advance project progress alongside cumulative a-konto billing.
   - Leave «Tillat å overstige gjenstående kontraktsverdi» unticked unless intentionally billing beyond the original contract amount.
3. Press «Opprett a-konto fakturautkast →».
4. Review and issue the draft on «Faktura» via «Åpne fakturautkast →». Deleting an unissued draft on «Faktura» automatically restores the remaining contract value.

## Related

- [Track time, projects and bill unbilled hours](https://myntos.no/llms/help/invoices/track-time-and-bill-projects.md)
- [Submit, approve, and transfer employee timesheets to payroll](https://myntos.no/llms/help/payroll/submit-and-approve-timesheets.md)
- [Set up avdelinger and prosjekter](https://myntos.no/llms/help/departments/set-up-departments-and-projects.md)
- An agent with a key can query profitability, export CSV, and draft a-konto invoices via the API: [myntos-timer](https://myntos.no/llms/skills/myntos-timer.md)
