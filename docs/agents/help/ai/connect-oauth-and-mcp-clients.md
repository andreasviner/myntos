---
title: Connect OAuth 2.1 clients, Remote MCP Server and developer sandboxes
description: How developers register public OAuth 2.1 + PKCE (S256) clients, approve company-scoped access on /oauth-godkjenn/, connect MCP assistants to the Streamable HTTP Remote MCP Server (/api/v1/mcp), and create or reset synthetic developer sandbox companies on /utvikler/. Use when someone asks how to connect Claude Desktop, Cursor, MCP, OAuth 2.1, or create a sandbox company in Myntos.
pages: /oauth-godkjenn/ /utvikler/
skill: myntos-connect
---

# Connect OAuth 2.1 clients, Remote MCP Server and developer sandboxes

Myntos supports **OAuth 2.1 with mandatory PKCE S256**, a **Streamable HTTP
Remote MCP Server** (`POST /api/v1/mcp`), and **isolated developer sandbox
companies** with synthetic demo data. All three are managed from
«Utviklerinnstillinger» (`https://myntos.no/utvikler/`).

## They might ask

- «Hvordan kobler jeg Claude Desktop eller Cursor til Myntos sin MCP-server?»
- «Støtter Myntos OAuth 2.1 med PKCE for eksterne apper og KI-klienter?»
- «Hvordan oppretter jeg et sandkasseselskap med demodata for å teste API-et?»
- «Hvordan nullstiller eller sletter jeg et sandkasseselskap?»

## Before they start

- Open `https://myntos.no/utvikler/`.
- To authorize an OAuth 2.1 client for a company, API/agent access must be
  switched on for that company under «Innstillinger for selskapet → Tilgang»
  (`https://myntos.no/organisasjon/#tilgang`). Developer sandbox companies turn
  API access on automatically.
- Registering OAuth clients, approving OAuth consent, and managing sandboxes are
  **human-only browser actions** (never callable with an API key).

## Steps: Connect Claude, Claude Code or Cursor automatically (recommended)

1. Make sure API/agent access is switched on for your company under
   «Innstillinger for selskapet → Tilgang»
   (`https://myntos.no/organisasjon/#tilgang`).
2. In Claude (`Settings → Connectors → Add custom connector`), Claude Code, or
   Cursor, enter the Remote MCP Server URL: `https://api.myntos.no/api/v1/mcp`.
3. The client automatically discovers OAuth 2.1 metadata at
   `https://api.myntos.no/.well-known/oauth-protected-resource` and
   `https://api.myntos.no/.well-known/oauth-authorization-server`, registers
   itself via RFC 7591 (`POST /api/v1/oauth/register`), and opens
   `https://myntos.no/oauth-godkjenn/` in your browser.
4. Sign in to Myntos if prompted, pick the single company, review the scopes,
   and press «Godkjenn og send tilbake».

## Steps: Register an OAuth 2.1 + PKCE client manually

1. Open `https://myntos.no/utvikler/#oauth-klienter` («OAuth 2.1 + PKCE-klienter»).
2. Fill in «Navn på OAuth-klient» (for example «Claude Desktop MCP»).
3. Enter one or more exact allowed callback addresses under «Tillatte
   tilbakekoblingsadresser (redirect_uri, en per linje)» (for example
   `https://claude.ai/api/mcp/auth_callback`,
   `https://claude.com/api/mcp/auth_callback`, or loopback
   `http://localhost:8765/callback`). Use `https://` or loopback
   `http://localhost` / `http://127.0.0.1` without `#` fragments.
4. Press «Registrer OAuth-klient» and copy the generated `client_id`
   (`myntos_oc_…`) using «Kopier client_id».
5. Use «Kopier metadata-URL» for standard RFC 8414 discovery
   (`/.well-known/oauth-authorization-server`, also available at
   `/api/v1/oauth/metadata`).

## Steps: Approve access on «Godkjenn OAuth-tilgang» (`/oauth-godkjenn/`)

1. When your client opens `https://myntos.no/oauth-godkjenn/?client_id=…&redirect_uri=…&code_challenge=…&code_challenge_method=S256&scope=…&state=…`,
   verify «Klient-ID» and «Tilbakekoblingsadresse».
2. Choose the single company under «Velg hvilket selskap tilgangen skal gjelde
   for».
3. Review «Tilganger som gis» (`read`, optional `write`, optional `post`) and
   tick «Krev min godkjenning på /godkjenning/ …» if you want writes or postings
   held for manual approval first.
4. Press «Godkjenn og send tilbake» (or «Avbryt» to decline). Unless you
   previously chose «Fortsett og ikke vis igjen», Myntos shows the external-AI
   privacy notice («Viktig om personvern for eksterne KI-modeller») with
   «Greit, avbryt», «Fortsett», and «Fortsett og ikke vis igjen». Once you
   continue, your client exchanges `code` + `code_verifier` at
   `POST /api/v1/oauth/token` (`application/x-www-form-urlencoded` or
   `application/json`) for rotating `myntos_at_…` / `myntos_rt_…` tokens.

## Steps: Connect to «Ekstern MCP-server (`/api/v1/mcp`)»

1. Open `https://myntos.no/utvikler/#ekstern-mcp`.
2. Press «Kopier MCP-oppsett» to copy the ready-made Streamable HTTP JSON
   snippet pointing at `https://api.myntos.no/api/v1/mcp` with
   `Authorization: Bearer myntos_at_…`.
3. The Remote MCP Server speaks JSON-RPC 2.0 (`initialize`, `ping`,
   `tools/list`, `tools/call`) and exposes seven strictly company-pinned tools:
   `get_company_overview`, `list_vouchers`, `get_resultat_balanse`,
   `list_invoices`, `list_deadlines`, `search_kontohjelp`, and
   `create_invoice_draft`.

## Steps: Create, reset or delete a developer sandbox company

1. Open `https://myntos.no/utvikler/#sandkasse` («Sandkasseselskaper for
   utvikling»).
2. Optionally type a name in «Navn på nytt sandkasseselskap (valgfritt)» and
   press «Opprett sandkasseselskap». Myntos creates an isolated synthetic AS
   (with an org.nr. in the `999` test series, starter kontoplan, 3 parties, 2
   products, 5 sample cash-flow vouchers, and 2 invoice drafts) with API access
   enabled.
3. Press «Åpne i Myntos» to switch into the sandbox, «Nullstill demodata» to
   wipe test entries back to the clean starter dataset, or «Slett» to delete the
   sandbox completely. Real bookkeeping companies can never be reset or deleted
   through the sandbox controls.

## Good to know

- **Same security rules as agent keys:** Every OAuth 2.1 access token is backed
  by a real company-pinned Myntos agent key. Rule 5 (no bank changes, no access
  management), approval gates (`/godkjenning/`), 15-minute access token expiry,
  and refresh token reuse detection apply identically to REST and MCP calls.
- **Stop access anytime:** Revoke any OAuth client on `/utvikler/#oauth-klienter`
  («Tilbakekall») or stop individual minted keys on
  `https://myntos.no/organisasjon/#tilgang`.

## Related

- [Invite an AI to the books](https://myntos.no/llms/help/ai/invite-an-ai.md)
- [What an AI's key can never do](https://myntos.no/llms/help/ai/what-a-key-can-never-do.md)
- [Approve what an AI asks to do](https://myntos.no/llms/help/ai/approve-what-an-ai-asks.md)
