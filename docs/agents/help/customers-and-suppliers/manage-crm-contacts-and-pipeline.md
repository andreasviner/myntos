---
title: Manage CRM contacts and sales pipeline
description: How a person maintains contact persons per customer or supplier, tracks deals across pipeline stages with weighted NOK forecasts, links quotes, and manages follow-up activities on the CRM og salgspipeline page in Myntos.
pages: /crm/
skill: myntos-crm
---

# Manage CRM contacts and sales pipeline

«CRM og salgspipeline» keeps your commercial contacts, open sales
opportunities, weighted NOK forecast, and follow-up tasks alongside your
Myntos customers, suppliers, and quotes. Nothing entered on this page posts to
the general ledger.

## They might ask

- «Hvordan legger jeg inn kontaktpersoner på en kunde eller leverandør?»
- «Hvordan bruker jeg salgspipelinen og ser vektet prognose i kroner?»
- «Hvordan knytter jeg en salgsmulighet til et tilbud i Myntos?»
- «Hvordan legger jeg inn oppgaver og ser forfalte oppfølginger?»

## Before they start

- Role «Medlem», «Regnskapsfører», «Administrator» or «Eier». A «Leser» sees «Du har lesetilgang»
  and can browse the pipeline, contacts, and activities read-only.
- Optional: add customers and suppliers under «Kunder og leverandører»
  (`/parter/`) and quotes under «Tilbud og ordre» (`/tilbud/`).

## Steps: work the sales pipeline

1. Open «CRM og salgspipeline» (`https://myntos.no/crm/`).
2. Check the KPI cards at the top for «Åpen pipeline», «Vektet prognose»,
   «Vunnet salg», and «Forfalte oppfølginger».
3. Under «Salgspipeline», fill in «Ny salgsmulighet» («Tittel», «Kunde eller
   leverandør», «Kontaktperson», «Fase», «Verdi (kr)», «Sannsynlighet (%)»,
   «Forventet avklaring», and optional «Knytt til tilbud (valgfritt)») and press
   «Lagre salgsmulighet».
4. Move any deal between columns («Ny», «Kontaktet», «Tilbud sendt»,
   «Forhandling», «Vunnet», «Tapt») using the stage dropdown on the card.
   Moving a deal to «Vunnet» or «Tapt» automatically sets probability to 100 %
   or 0 % and updates the weighted forecast.

## Steps: manage contact persons and activities

1. Under «Kontaktpersoner», fill in «Ny kontaktperson» («Kunde eller
   leverandør», «Fullt navn», «Stilling / rolle», «E-post», «Telefon», and
   optional «Hovedkontakt») and press «Lagre kontaktperson». Filter the table
   by party or search box.
2. Under «Aktiviteter og oppfølginger», fill in «Ny aktivitet eller oppgave»
   («Type»: Oppgave, Samtale, Møte, E-post, Notat; «Emne»; optional «Frist (valgfritt)»)
   and press «Lagre aktivitet».
3. Tick «Vis kun åpne med frist» to focus on upcoming and overdue follow-ups,
   and tick the checkbox on each row once completed.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang» | Their role is «Leser» | Ask an «Administrator» or «Eier» for «Medlem» or higher |
| «Kontaktpersonen tilhører ikke valgt kunde eller leverandør» | Selected contact belongs to a different party | Pick a contact for the same party or clear «Kontaktperson» |

## Related

- [Add a customer](https://myntos.no/llms/help/customers-and-suppliers/add-a-customer.md)
- [Create and send a quote or order confirmation](https://myntos.no/llms/help/invoices/create-and-send-a-quote.md)
- An agent with a key can manage CRM data via
  [myntos-crm](https://myntos.no/llms/skills/myntos-crm.md)
