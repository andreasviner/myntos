---
title: Track time, projects and bill unbilled hours
description: How a person creates projects, logs billable hours, records project outlays for re-invoicing with optional markup, monitors time budgets, and turns unbilled hours and expenses into a draft sales invoice on the Timer og prosjekter page in Myntos. Use when someone asks how to track hours, set up a project, re-invoice expenses, or create an invoice from logged time.
pages: /timer/
skill: myntos-timer
---

# Track time, projects and bill unbilled hours

«Timer og prosjekter» lets a company log hours per project and activity (using
either decimal hours like `7,5` or exact `HH:MM` durations like `1:20`), track
progress against an optional time budget, register outlays for re-invoicing
with a markup, and turn selected unbilled hours and expenses into a draft sales
invoice on «Faktura». Once billed into a draft, entries are locked against
double-billing; deleting an unissued draft on «Faktura» unlocks them again.

## They might ask

- «Hvordan fører jeg timer i Myntos?»
- «Kan jeg skrive 1:20 i stedet for desimaltimer når jeg fører timer?»
- «Hvordan lager jeg faktura bare for forrige måned fra timeregistrering?»
- «Hvordan viderefakturerer jeg utlegg med påslag?»
- "How do I track project hours and bill a customer in Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier». A «Leser» sees «Du har
  lesetilgang» and can inspect projects, hours and expenses without editing.
- To create a draft invoice from a project, the customer must exist under
  «Parter» ([Add a customer](https://myntos.no/llms/help/customers-and-suppliers/add-a-customer.md)).

## Steps: create a project

1. Open the company menu at the top right and select «Timer og prosjekter»
   (`https://myntos.no/timer/`).
2. In the «Nytt prosjekt» form, fill in:
   - «Prosjektkode (valgfritt)»: leave empty for automatic codes (`P-001`, …)
     or enter a custom code.
   - «Standard timesats (kr)»: default hourly rate **excluding VAT**.
   - «Prosjektnavn»: name of the project.
   - «Kunde (kreves for fakturering)»: select the customer to bill.
   - «Avdeling / dimensjon (valgfritt)»: optional link to a dimension value
     from «Avdelinger».
   - «Mva-kode»: Norwegian VAT code (defaults to 25 % if VAT-registered, or
     «0» otherwise).
   - «Timebudsjett (valgfritt)»: optional hour budget; when set, the project
     card displays a progress bar and warns if hours exceed the budget.
3. Press «Lagre prosjekt».

## Steps: log hours

1. In the «Registrer timer» form on «Timer og prosjekter»:
   - Select «Prosjekt».
   - Set «Dato» and «Timer» (placeholder «7,5 eller 1:20»): enter either decimal
     hours (such as `7,5` or `1.25`) or `HH:MM` (such as `1:20` or `0:45`).
     `HH:MM` entries are stored with exact minute precision (`1 t 20 min`), so
     three `1:20` entries sum to exactly `4 t 00 min` without 2-decimal drift.
   - Fill in «Aktivitet» (used when grouping invoice lines) and optionally
     override «Timesats eks. mva (valgfritt)» or add a «Beskrivelse
     (valgfritt)».
   - Keep «Fakturerbar tid» ticked for billable work, or untick it for
     internal time.
2. Press «Lagre timer». The project card and «Timeregistreringer» table update
   immediately.

## Steps: add an outlay for re-invoicing

1. Scroll to «Legg til utlegg til viderefakturering».
2. Choose «Prosjekt», fill in «Beskrivelse», «Kostpris eks. mva (kr)», and
   «Påslag (%)» (Myntos previews «Beløp til kunde eks. mva» live).
3. Choose «Mva-kode» and optionally link a posted voucher in «Bilags-ID
   (valgfritt)».
4. Press «Legg til utlegg».

## Steps: create a draft invoice from unbilled hours and outlays

1. Find the project card under «Prosjekter».
2. Optionally pre-select grouping («Grupper per aktivitet» or «En linje per
   registrering») and billing currency (`NOK`, `GBP`, `EUR`, `USD`, `SEK`,
   `DKK`, or `CHF`), then press «Opprett fakturautkast →».
3. The «Opprett fakturautkast» dialog opens with fresh unbilled billable entries
   and outlays:
   - Use the period quick-picks («Forrige måned», «Denne måneden», or «Alle
     ufakturerte») or edit «Fra-dato» and «Til-dato» to choose which time
     entries are selected. Any entries outside the chosen date range are shown
     with a count and can be expanded to override manually.
   - Tick or untick individual entries under «Timeregistreringer» (or press
     «Fjern alle» / «Velg alle»).
   - If the project has unbilled outlays, review them separately under «Utlegg
     til viderefakturering» and untick any outlay that should wait for a later
     invoice.
   - Adjust «Gruppering» («Grupper per aktivitet» combines entries with the same
     activity and hourly rate onto one line; «En linje per registrering» puts
     each entry on its own line) and «Valuta» if needed. When a foreign currency
     is chosen, Myntos converts NOK hourly rates and outlays using Norges Bank's
     published midkurs when the draft is created.
4. Check the live summary («Totalt eks. mva») and press «Opprett fakturautkast».
   As the dialog notes («Poster du ikke velger, blir stående som ufakturerte.»),
   anything unticked stays unbilled on the project for a future invoice.
5. A confirmation banner appears at the top with the draft number and totals.
   Press «Åpne fakturautkast →» to review and issue the invoice on «Faktura».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang» | Their role is «Leser» | Ask an «Administrator» or «Eier» for a role that may write |
| «Velg kunde på prosjektet for å opprette fakturautkast.» | No customer is linked to the project | Press «Rediger» on the project card, select a «Kunde» and press «Oppdater prosjekt» |
| «Opprett fakturautkast →» is disabled | Either no unbilled billable hours/expenses remain, or no customer is chosen | Check «Ufakturerte timer» and «Kunde» on the project card |
| No «Slett» button on a time entry or outlay | The row is already linked to a draft or issued invoice (`Fakturert (#...)`) | If the invoice is still an unissued draft, deleting the draft on «Faktura» unlocks the rows |

## Good to know

- «Opprett fakturautkast →» creates an **unissued draft** (`utkast`). Nothing
  is posted to the general ledger or sent to the customer until the person
  issues it on «Faktura».
- Projects that already have logged hours or outlays cannot be deleted; press
  «Deaktiver» on the project card to close them to new entries while keeping
  history intact.

## Related

- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- [Set up avdelinger and prosjekter](https://myntos.no/llms/help/departments/set-up-departments-and-projects.md)
- An agent with a key can track time and create draft invoices through the API:
  [myntos-timer](https://myntos.no/llms/skills/myntos-timer.md)
