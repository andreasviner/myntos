---
title: See all clients in one view
description: How an accountant, auditor (revisor) or multi-company owner uses Klientoversikt (/klienter/) in Myntos to see deadlines, unbooked incoming documents, open invoices and period locks across every company they have access to. Use when someone asks how to view all their clients at once or switch quickly between client books.
pages: /klienter/
skill: myntos-selskap
---

# See all clients in one view

«Klientoversikt» shows every open company the signed-in person has access to in
one table, with summary tiles on top and one-click switching into each
company's books. Only companies where the person holds an active membership
appear; books belonging to other users and closed companies are never shown.

## They might ask

- «Hvordan ser jeg alle klientene mine på ett sted?»
- «Hvor finner jeg oversikt over forfalte frister og ubokførte bilag på tvers av selskaper?»
- «Har Myntos en regnskapsfører- eller revisoroversikt?»
- "How do I see all my client companies at once in Myntos?"

## Steps

1. Open the company menu in the top right and select «Klientoversikt»
   (`https://myntos.no/klienter/`).
2. Read the four summary tiles at the top: «Antall selskaper», «Forfalte
   frister», «Ubokførte mottatte bilag» and «Ikke-verifiserte selskaper».
3. Narrow the list using «Søk etter selskap eller organisasjonsnummer», the
   quick filter pills («Alle», «Forfalte frister», «Ubokførte bilag»,
   «Revisor-tilgang») or the «Sortering» dropdown («Haster mest», «Navn (A til
   Å)», «Flest forfalte frister», «Flest ubokførte bilag», «Nyeste bilag»).
4. For each company, inspect the role badge («Eier», «Administrator»,
   «Regnskapsfører», «Medlem», «Leser» or «Revisor»), «Neste frist», «Innboks», «Åpne poster»,
   and «Siste bilag og lås». Companies with an active PSD2 bank connection also
   display compact status indicators right below the company name: connected
   account count, latest sync date, expiring or expired consent warnings, and
   any payments awaiting BankID approval.
5. Click «Åpne» to switch active company and open its main overview, or click
   «Frister» or «Innboks» to jump straight into that client's deadlines or
   incoming documents.

## Good to know

- **Strict company isolation.** Switching from «Klientoversikt» sets the active
  company cleanly before navigating, so figures from two clients never mix in
  the same view.
- **Not open to AI agent keys.** An AI agent key is locked to one company and
  cannot read «Klientoversikt» or list other companies on the account.
- **Altinn clients on the same page.** Below the table, «Hent klienter fra
  Altinn» lists clients delegated to you in Altinn 3 so you can open existing
  ones or create missing ones in Myntos.
- **Multi-client API keys (collapsed by default).** Users with two or more
  companies also have a collapsed «API-nøkler på tvers av klienter» card at the
  bottom of the page to inspect, batch-create or revoke separate company-scoped
  API and OAuth keys without leaving «Klientoversikt».

## Related

- [Import clients from Altinn](https://myntos.no/llms/help/company-and-access/import-clients-from-altinn.md)
- [Manage API keys across multiple clients](https://myntos.no/llms/help/company-and-access/manage-api-keys-across-clients.md)
- [Invite an auditor (revisor)](https://myntos.no/llms/help/company-and-access/invite-an-auditor-revisor.md)
- [Roles and what each may do](https://myntos.no/llms/help/company-and-access/roles-and-permissions.md)
- [Add another company](https://myntos.no/llms/help/company-and-access/add-another-company.md)
