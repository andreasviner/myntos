---
title: Manage API keys across multiple clients
description: How an accounting firm, bookkeeper or multi-company owner uses the collapsed «API-nøkler på tvers av klienter» section on Klientoversikt (/klienter/#api-nokler) to inspect OAuth 2.1 and manual API keys, create independent company-scoped connection keys for multiple clients in one step with JSON export, or revoke keys across clients. Use when an accounting firm asks how to manage API keys for 10+ clients without breaking per-company isolation.
pages: /klienter/
skill: myntos-connect
---

# Manage API keys across multiple clients

Every API key in Myntos is strictly locked to **one** company for security
reasons: a key for Client A can never read or modify Client B, even when the
same accountant has access to both. For accounting firms and developers working
across many companies, «Klientoversikt» (`/klienter/`) includes a quiet,
collapsed-by-default section («API-nøkler på tvers av klienter») for viewing,
creating and stopping those separate company-scoped keys in one place.

## They might ask

- «Hvordan oppretter og administrerer jeg API-nøkler for flere klienter samtidig?»
- «Må jeg opprette en nøkkel i hvert enkelt selskap når vi er et regnskapskontor med 15 klienter?»
- «Hvor ser jeg hvilke API- og OAuth-nøkler som utløper snart på tvers av klientene mine?»
- "How do I manage API keys for multiple clients in Myntos?"

## Steps

1. Open «Klientoversikt» (`https://myntos.no/klienter/`, or jump straight to
   `https://myntos.no/klienter/#api-nokler`).
2. Scroll to the bottom card «API-nøkler på tvers av klienter» (shown for
   accounts with two or more companies) and click «Administrer API-nøkler».
3. Filter by «Alle», «Aktive nøkler», «Utløper snart» or «Nøkler av», or search
   by company name, organisation number or key name. Both OAuth 2.1 keys and
   manual connection keys appear in the same table, together with pending
   «Godkjenning» counts and quick links to each company's «Tilgang» page.
4. **Create keys for multiple clients in one step:**
   - Tick the checkboxes for the clients you want to include (or tick the
     header checkbox to select all eligible visible clients).
   - Click «Opprett nøkler for valgte».
   - If any selected client currently has API keys switched off and you hold
     owner or administrator access there, read the privacy notice and tick «Jeg
     har lest dette og vil slå på API-nøkler for de valgte selskapene.».
   - Enter a shared name under «Navn på nøklene», choose what the keys may do
     under «Hva skal nøklene få gjøre?» («Selv», «Spør meg først» or «Nei» for
     «Forberede» and «Bokføre»), and click «Opprett nøkler».
   - Use «Kopier JSON» or «Last ned JSON» to grab the one-time bundle of
     independent `myntos_ck_…` connection keys (one per `company_id`), exchange
     each key once at `POST /api/v1/agent/token`, and delete the downloaded
     file afterwards.
5. **Stop keys:** click «Stopp» beside an individual live key, or use the
   «Stopp samlet etter navn:» buttons above the table to revoke every live key
   sharing the same name across multiple clients in one confirmation.

## Good to know

- **OAuth 2.1 is still preferred for custom web apps.** If you are building an
  app with a redirect callback, register one OAuth 2.1 + PKCE client under
  «Utviklerinnstillinger» (`/utvikler/#oauth-klienter`), authorize each client
  once on `/oauth-godkjenn/`, and store a `company_id → refresh_token` table.
  Those OAuth keys also show up here for expiry monitoring and revocation.
- **No silent scope downgrades.** If you select both an admin/member client and
  a read-only (`viewer`) client while requesting «Forberede» or «Bokføre», the
  form tells you which client only allows read access so you can either choose
  read-only or uncheck that client.
- **Strict security rules unchanged.** Every minted key remains locked to its
  single company, expires after 30 days unused or 1 year maximum, cannot move
  money or change bank account numbers, and waits on `/godkjenning/` for any
  external send (`key_send`). Accounts signed in only with BankID and the
  read-only `revisor` role cannot create keys.

## Related

- [See all clients in one view](https://myntos.no/llms/help/company-and-access/see-all-clients-in-one-view.md)
- [Connect OAuth 2.1 clients, Remote MCP and developer sandboxes](https://myntos.no/llms/help/ai/connect-oauth-and-mcp-clients.md)
- [Connect your own program or script](https://myntos.no/llms/help/ai/connect-your-own-program.md)
- [See and stop an AI's key](https://myntos.no/llms/help/ai/see-and-stop-keys.md)
