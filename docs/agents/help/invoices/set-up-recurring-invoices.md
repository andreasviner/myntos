---
title: Set up recurring invoices
description: How a person creates customizable recurring invoice templates (faste fakturaer / abonnement) on the Faktura page in Myntos, previews the invoice PDF, email, EHF standing, and schedule, and optionally enables automatic drafts or automatic issuing and sending via EHF and EEA email. Use when someone asks how to set up subscriptions, monthly invoicing, or automatic recurring invoice sending.
pages: /faktura/
skill: myntos-faktura
---

# Set up recurring invoices

«Faste fakturaer» lets the company save templates for subscriptions, retainers,
or rent billed monthly, quarterly, half-yearly, or yearly. Each setup runs in
one of two modes:

- **«Godkjenn først» (default):** Myntos creates a ready draft automatically on
  «Neste fakturadato» (from 07:00 Norwegian time) for you to review and approve
  before issuing.
- **«Send automatisk»:** Myntos issues, numbers, posts to the ledger, and
  delivers the invoice automatically on «Neste fakturadato» via EHF over
  Peppol, EEA email (with PDF attachment and optional share link), or both.

Before saving or turning on automatic sending, press «Se over og forhåndsvis»
to inspect the exact A4 invoice PDF, rendered email, Peppol EHF check,
§ 5-1 compliance findings, and the next four billing dates with zero side
effects.

## They might ask

- «Hvordan lager jeg faste fakturaer eller abonnement?»
- «Kan Myntos sende faste fakturaer automatisk hver måned?»
- «Hvordan forhåndsviser jeg en fast faktura før den sendes?»
- «Hvordan legger jeg inn måned eller periode automatisk på faste fakturaer?»
- "How do I set up automatic recurring invoices in Myntos?"

## Before they start

- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator», or «Eier» (`invoices:write`).
- **One-time setup under «Faktura» → «Innstillinger» (`https://myntos.no/faktura/#innstillinger-faste`)** (requires «Administrator» or «Eier»): before creating the company's first recurring invoice, three prerequisites must be in place:
  1. **«Bankkonto for selskapet»** registered under «Innstillinger for selskapet» (`/organisasjon/#selskap`).
  2. **«Svaradresse (Svar til)»** (the company's reply-to email address).
  3. **«Oppsett for faste fakturaer»** confirmed with default delivery channel («Standard leveringsmåte»: «Automatisk (EHF hvis kunden kan ta imot, ellers e-post)», «Kun e-faktura (EHF over Peppol)», «Kun e-post (PDF-vedlegg fra EØS-posttjener)», «Både EHF og e-post (sende kopi på e-post)», or «Kun utsted og bokfør (sendes ikke ut)») and optional default blind copy («Standard blindkopi (BCC)»).
  Until this setup is saved, «Faste fakturaer» shows «Fullfør oppsettet før du bruker faste fakturaer» with a direct button «Gå til oppsett under Innstillinger →».
- The customer must be registered under «Kunder og leverandører»:
  [Add a customer](https://myntos.no/llms/help/customers-and-suppliers/add-a-customer.md).
- For automatic EHF sending: the company must have e-invoicing (EHF) activated
  under «Innstillinger for selskapet» → «Tilkoblinger» → «E-faktura».
- For automatic email sending: enter «Mottakerens e-post» on the template (or
  pick one of the customer's CRM contacts with one click).

## Steps: set up with AI (or from front-page AI and KI chat)

1. Open «Faktura» → «Faste fakturaer» (`https://myntos.no/faktura/#faste`) and
   press «+ Ny fast faktura» (or describe the recurring invoice directly in the
   front-page AI bar or in «KI»).
2. At the top of the «Ny fast faktura» setup form, enter a plain-language
   description (or drop a contract PDF/image) into «Sett opp med KI» and press
   «Fyll ut oppsettet».
3. Myntos AI fills in all three collapsible parts (plan and delivery, matched
   customers and CRM emails, and invoice lines/settings) without saving or
   sending anything yet.
4. Any field that was not stated in the description or contract (such as an
   unregistered customer, missing customer email for automatic sending, missing
   start date, or missing line price) is listed in the top summary banner with
   jump links and highlighted specifically on the exact input and section header.
   If you started from the front-page AI or «KI» chat, Myntos forwards you
   straight to `/faktura/#faste` with everything prefilled and marked.
5. Complete any marked fields, press «Se over og forhåndsvis», and save.

## Steps: create and preview a recurring invoice template manually

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`).
2. Click the tab «Faste fakturaer» at the top of the page.
3. Press «+ Ny fast faktura» at the top of the «Faste fakturaer og abonnement»
   card to open the 3 collapsible parts above the list:
   - **1. «Plan og utsending»:** enter «Navn på oppsettet», «Intervall»
     («Månedlig», «Kvartalsvis», «Halvårlig», or «Årlig»), «Neste fakturadato»,
     optional «Sluttdato (valgfritt)», and choose «Godkjenn først» or «Send
     automatisk» (if automatic, pick «Leveringsmåte» and optionally customize
     the email subject, message, and share link under «Tilpass e-postmelding»).
   - **2. «Kunder»:** add one or more customers from your register
     («Legg til kunde») or create new customers inline with «+ Ny kunde
     manuelt». When automatic email delivery is enabled, enter or pick
     «Mottakerens e-post» on each customer card.
   - **3. «Fakturaoppsett»:** optionally expand «Fritekst på fakturaen»
     or «Avansert» (which holds «Betalingsfrist (dager)», «Betales til»,
     «Leveringssted», «Deres referanse / kontaktperson», «Bestillingsnummer
     (PO)», «Prosjektreferanse», «Språk på faktura-PDF», «Valuta»,
     «Fakturarabatt», «Omvendt avgiftsplikt», «Bruk KID på fakturaen», and
     «Utseende på faktura-PDF»). Add lines under «Linjer i malen» (with
     optional `{periode}`, `{måned}`, `{år}`, `{kvartal}`, `{forfall}` chips).
4. Press «Se over og forhåndsvis» to inspect both the «Faktura-PDF» tab and
   the «E-post og utsendelse» tab (plus a customer selector if you added
   multiple customers), along with «Vis detaljer» (compliance checks and
   «Kommende utsendelser»).
5. Press «Lagre og aktiver automatisk utsending» (or «Lagre fast faktura»).

## Steps: run manually, check history, pause, edit, or delete

- **Preview a saved template:** press «Forhåndsvis» on any row.
- **Run a single template now:** press «Opprett utkast nå» (for draft modes) or
  «Kjør nå» (for automatic sending, after confirmation). When «Neste fakturadato»
  is today or earlier, Myntos creates or issues/sends the invoice and advances
  «Neste fakturadato» by one interval. If you press «Kjør nå» while «Neste
  fakturadato» is still in the future, Myntos creates an editable draft dated
  today instead of posting or sending a future-dated invoice, leaving «Neste
  fakturadato» unchanged so you can review and choose when to issue it.
- **Create all due drafts:** press «Opprett forfalte utkast» at the top of the
  «Faste fakturaer og abonnement» card.
- **Audit past runs:** press «Historikk» on any row to see scheduled dates,
  execution times, triggers, delivery summaries, error messages, and direct
  links to every generated invoice.
- **Pause, edit, or delete:** press «Pause»/«Aktiver», «Rediger», or «Slett» on
  the row. Deleting a template never affects drafts or issued invoices already
  created from it.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Fullfør oppsettet før du bruker faste fakturaer» | Company bank account, reply-to email («Svaradresse (Svar til)»), or recurring delivery defaults are not confirmed yet | Click «Gå til oppsett under Innstillinger →» (requires «Administrator» or «Eier»), enter reply-to email, default delivery channel, and optional blind copy, and press «Lagre og aktiver faste fakturaer» |
| «Ingen registrerte kunder ennå» in «Kunde» | No customer has been registered yet | Add the customer first under «Kunder og leverandører» |
| «Du har lesetilgang» and no form | Their role is «Leser» | Ask an «Administrator» or «Eier» for a higher role |
| «Feilet» with an error message on a row | Automatic execution hit a compliance or delivery blocker (for example missing customer email or Peppol activation) | Open «Forhåndsvis» or «Rediger» to fix the blocker; Myntos backs off failed runs until the next day and never consumes an invoice number if pre-checks fail |
| «Ingen aktive faste fakturaer er forfalt per i dag.» | No active template has «Neste fakturadato» on or before today | Use «Opprett utkast nå» or «Kjør nå» on a single row to run ahead of schedule |

## Good to know

- Automatic schedules run from 07:00 Norwegian time (`Europe/Oslo`) on
  «Neste fakturadato». Pre-checks (including § 5-1 compliance, Peppol SMP
  lookup, and email readiness) run before any invoice number is assigned, so a
  misconfigured template never wastes an invoice number.
- Outgoing recurring invoice emails follow the company's «Utseende på e-post»
  theme and header logo placement (`/faktura/#epost-utseende`, or the PDF style
  override when no separate email style is set), and embed the uploaded company
  logo directly in the email header.
- Month-end dates clamp safely and return to their anchor day in longer months
  (for example, a monthly schedule anchored on 31 January advances to 28 or 29
  February and then back to 31 March).
- If an automated schedule was paused or failed across multiple overdue
  periods, any skipped overdue period dates are recorded explicitly on the run
  entry under «Historikk» rather than dropped silently.
- AI agents with an API key can create and edit draft templates and preview
  them, while enabling automatic sending or triggering an immediate send always
  waits for human approval under «Godkjenning».

## Related

- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- [Send an invoice to the customer](https://myntos.no/llms/help/invoices/send-an-invoice-to-the-customer.md)
- [Manage products and services](https://myntos.no/llms/help/invoices/manage-products.md)
- API reference for agents: [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
