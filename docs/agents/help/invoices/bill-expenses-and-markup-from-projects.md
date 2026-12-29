---
title: Bill project expenses and markup to a customer
description: How a person logs reimbursable project expenses (utlegg til viderefakturering) with an optional percentage markup (påslag %) on /timer/ and turns them into a customer invoice draft. Use when someone asks how to viderefakturere utlegg or add markup on project costs in Myntos.
pages: /timer/ /faktura/
skill: myntos-timer
---

# Bill project expenses and markup to a customer

When you buy materials, travel, or third-party services on behalf of a client
project, you can log them under «Legg til utlegg til viderefakturering» on
`/timer/` with an optional percentage markup («Påslag (%)») and pull them
straight into a customer invoice draft alongside your unbilled hours.

## They might ask

- «Hvordan viderefakturerer jeg utlegg og kostnader på et prosjekt?»
- «Kan jeg legge på påslag i prosent når jeg viderefakturerer til kunde?»
- «Hvilken mva-sats skal jeg bruke ved viderefakturering av utlegg?»
- "How do I bill project expenses and markup to a customer in Myntos?"

## Before they start

- You need «Medlem», «Regnskapsfører», «Administrator», or «Eier» access.
- The project must already exist under «Prosjekter» on `/timer/` and have a
  «Kunde (kreves for fakturering)» selected.
- Remember to book the original supplier receipt or supplier invoice in the
  ledger as usual (via «Bokfør» or «Leverandørfakturaer»); logging an expense
  on `/timer/` prepares it for customer billing and does not book the purchase.

## Steps

1. Open `https://myntos.no/timer/` from the «Mer» menu.
2. Scroll to «Legg til utlegg til viderefakturering».
3. Choose «Prosjekt» and enter a clear «Beskrivelse» (this text appears on the
   customer invoice line).
4. Enter «Kostpris eks. mva (kr)» and an optional «Påslag (%)» (for example `0`
   for pass-through at cost, or `15` for a 15 % handling markup).
5. Pick «Mva-kode» for the outgoing customer invoice line. Under Norwegian VAT
   rules, rebilled expenses normally carry the same VAT rate as the main service
   you sell (typically 25 % for standard taxable services), even if the original
   receipt had a lower VAT rate.
6. Optionally enter «Bilags-ID (valgfritt)» to link the expense back to the
   purchase voucher in `/bilag/`.
7. Press «Legg til utlegg». The item appears under «Utlegg til
   viderefakturering» ready to be invoiced.
8. When you are ready to bill the client, press «Opprett fakturautkast →» on the
   project card under «Prosjekter». The «Opprett fakturautkast» dialog lists
   unbilled outlays under «Utlegg til viderefakturering» with individual
   checkboxes (checked by default, independent of the time-entry date filter, so
   an outlay waiting for clarification can be unticked and left unbilled). Press
   «Opprett fakturautkast» to create the draft on `/faktura/` and lock the
   chosen items against double-billing.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Cannot create an invoice draft for the project | The project has no customer assigned | Edit the project and select a «Kunde (kreves for fakturering)» |
| Original receipt had 12 % or 15 % VAT, unsure which VAT code to pick | Rebilled costs (viderefakturering) follow the VAT rate of your sale, not the original purchase (unlike pure disbursements / rene utlegg) | Pick the VAT rate for your service (usually 25 %), and enter the purchase cost **eks. mva** as «Kostpris eks. mva (kr)» |

## Good to know

- If you paid a genuine disbursement (`rent utlegg`) invoiced directly in the
  customer's name and want to pass it through without VAT, check the VAT rules
  first and select VAT code `0` / exempt only when the statutory conditions are
  met.
- You can inspect and edit every generated invoice line on «Faktura»
  (`/faktura/`) before pressing «Utsted fakturaen».

## Related

- [Track time and bill projects](https://myntos.no/llms/help/invoices/track-time-and-bill-projects.md)
- [Choose the VAT rate on a line](https://myntos.no/llms/help/invoices/choose-the-vat-rate-on-a-line.md)
- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- An agent with a key can log and bill project expenses through the API:
  [myntos-timer](https://myntos.no/llms/skills/myntos-timer.md)
