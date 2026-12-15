---
title: Set up recurring invoices
description: How a person creates and manages recurring invoice templates (faste fakturaer / abonnement) on the Faktura page in Myntos and generates invoice drafts when due. Use when someone asks how to set up subscriptions, monthly invoicing, or recurring invoice templates.
pages: /faktura/
skill: myntos-faktura
---

# Set up recurring invoices

«Faste fakturaer» lets the company save templates for subscriptions, retainers
or rent billed monthly, quarterly, half-yearly or yearly. Generating from a
template **always creates a normal draft (`utkast`)** rather than silently
issuing or sending over Peppol, so the person reviews every invoice before it
is numbered and posted.

## They might ask

- «Hvordan lager jeg faste fakturaer eller abonnement?»
- «Kan Myntos fakturere samme kunde hver måned?»
- «Hvordan oppretter jeg forfalte abonnementsfakturaer?»
- "How do I set up recurring invoices in Myntos?"

## Before they start

- The role «Medlem», «Administrator» or «Eier».
- The customer must be registered under «Kunder og leverandører»:
  [Add a customer](https://myntos.no/llms/help/customers-and-suppliers/add-a-customer.md).

## Steps: create a recurring invoice template

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`).
2. Click the tab «Faste fakturaer» at the top of the page.
3. In the «Ny fast faktura» card below the list, fill in:
   - «Tittel»: an internal name for the agreement (for example «Månedlig
     driftsavtale»).
   - «Kunde»: pick the registered customer.
   - «Intervall»: «Månedlig», «Kvartalsvis», «Halvårlig» or «Årlig».
   - «Neste fakturadato»: the next date a draft should be generated for.
   - «Sluttdato (valgfritt)»: optional end date; once «Neste fakturadato»
     passes it, the template pauses automatically.
   - «Betalingsfrist (dager)»: number of days from issue date to due date
     (default 14).
   - «Språk på faktura-PDF»: «Norsk (bokmål)» or «Engelsk (English)».
   - Optional «Leveringssted», «Deres referanse / kontaktperson»,
     «Bestillingsnummer (PO)» and «Fritekst».
4. Under «Linjer i malen», add one or more lines (or pick items from the
   product dropdown next to «Legg til linje»).
5. Press «Lagre fast faktura».

## Steps: generate invoice drafts

- **One template now:** press «Opprett utkast» on the template's row. Myntos
  creates a draft invoice and advances «Neste fakturadato» by one interval.
- **All templates due on or before today:** press «Opprett forfalte utkast» at
  the top of the «Faste fakturaer og abonnement» card. When templates are due,
  a count badge appears on the «Faste fakturaer» tab.
- Switch back to the «Fakturaer» tab to open, review and issue each new draft:
  [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md).

## Steps: pause, edit or delete a template

- Press «Pause» or «Aktiver» on a row to toggle whether it is included in
  «Opprett forfalte utkast».
- Press «Endre» to adjust lines, interval, price or dates.
- Press «Slett» to delete the template permanently (drafts and issued invoices
  already created from it stay untouched).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Ingen kunder» in «Kunde» | No customer has been registered yet | Add the customer first under «Kunder og leverandører» |
| «Du har lesetilgang» and no form | Their role is «Leser» | Ask an «Administrator» or «Eier» for a higher role |
| «Ingen faste fakturaer har forfalt ennå.» | No active template has «Neste fakturadato» on or before today | Use «Opprett utkast» on a single row to generate ahead of schedule |

## Good to know

- Myntos never issues or sends a Peppol e-invoice in the background without
  review. Generating from a recurring template always stops at a normal draft.
- Month-end dates clamp safely (for example, 31 January advances to 28 or 29
  February).

## Related

- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- [Manage products and services](https://myntos.no/llms/help/invoices/manage-products.md)
- An agent with a key can manage templates and generate drafts through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
