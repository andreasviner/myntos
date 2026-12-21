---
title: Connect OAuth 2.1 clients, Remote MCP Server and developer sandboxes
description: How users and developers connect ChatGPT, Claude, Gemini, Cursor, and custom OAuth 2.1 + PKCE (S256) clients to Myntos via the Streamable HTTP Remote MCP Server (/api/v1/mcp) with inline MCP Apps cards, approve company-scoped access on /oauth-godkjenn/, and manage synthetic developer sandbox companies on /utvikler/.
pages: /oauth-godkjenn/ /utvikler/
skill: myntos-connect
---

# Connect OAuth 2.1 clients, Remote MCP Server and developer sandboxes

Myntos supports **OAuth 2.1 with mandatory PKCE S256**, a **Streamable HTTP
Remote MCP Server** (`POST /api/v1/mcp`) with **MCP Apps / OpenAI Apps SDK
inline cards**, and **isolated developer sandbox companies** with synthetic demo
data. Quick MCP setup is available right under «Inviter en KI»
(`https://myntos.no/organisasjon/#tilgang`) as well as under
«Utviklerinnstillinger» (`https://myntos.no/utvikler/`).

## They might ask

- «Hvordan kobler jeg ChatGPT, Claude, Gemini eller Cursor til Myntos sin MCP-server?»
- «Kan jeg sjekke ubetalte fakturaer, leverandørfakturaer og mva rett i ChatGPT eller Claude?»
- «Støtter Myntos OAuth 2.1 med PKCE for eksterne apper og KI-klienter?»
- «Hvordan oppretter jeg et sandkasseselskap med demodata for å teste API-et?»
- «Hvordan nullstiller eller sletter jeg et sandkasseselskap?»

## Before they start

- Open `https://myntos.no/organisasjon/#tilgang` («Inviter en KI») or
  `https://myntos.no/utvikler/`.
- To authorize an OAuth 2.1 client for a company, API/agent access must be
  switched on for that company under «Innstillinger for selskapet → Tilgang»
  (`https://myntos.no/organisasjon/#tilgang`). Owners and administrators can
  also enable it directly on `/oauth-godkjenn/` after confirming the privacy
  notice. Developer sandbox companies turn API access on automatically.
- Registering OAuth clients, approving OAuth consent, and managing sandboxes are
  **human-only browser actions** (never callable with an API key).

## Steps: Connect ChatGPT, Claude, Gemini, or Cursor automatically (recommended)

1. In ChatGPT (Apps / Connectors), Claude (`Settings → Connectors → Add custom
   connector`), Gemini (MCP server config), Claude Code, Codex CLI, or Cursor,
   enter the Remote MCP Server URL: `https://api.myntos.no/api/v1/mcp`.
2. The client automatically discovers OAuth 2.1 metadata at
   `https://api.myntos.no/.well-known/oauth-protected-resource`,
   `https://api.myntos.no/.well-known/oauth-authorization-server`, and
   `https://api.myntos.no/.well-known/openid-configuration` (advertising
   `authorization_response_iss_parameter_supported: true` per RFC 9207),
   registers itself via RFC 7591 (`POST /api/v1/oauth/register`), and opens
   `https://myntos.no/oauth-godkjenn/` in your browser.
3. Sign in to Myntos if prompted, pick the single company (enabling KI access
   inline if you are an owner or administrator), review the scopes, and press
   «Godkjenn og send tilbake».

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
   «Greit, avbryt», «Fortsett», and «Fortsett og ikke vis igjen». Both approval
   (`code`) and cancellation (`error=access_denied`) redirects include the
   RFC 9207 `iss` parameter matching the authorization server metadata `issuer`
   (`https://api.myntos.no`), so strict OAuth 2.1 clients (such as Codex CLI)
   verify the cross-origin consent callback. Once you continue, your client
   exchanges `code` + `code_verifier` at `POST /api/v1/oauth/token`
   (`application/x-www-form-urlencoded` or `application/json`) for rotating
   `myntos_at_…` / `myntos_rt_…` tokens.

## Steps: Connect to «Ekstern MCP-server (`/api/v1/mcp`)»

1. Open `https://myntos.no/utvikler/#ekstern-mcp`.
2. Press «Kopier MCP-oppsett» to copy the ready-made Streamable HTTP JSON
   snippet pointing at `https://api.myntos.no/api/v1/mcp` with
   `Authorization: Bearer myntos_at_…`.
3. The Remote MCP Server speaks JSON-RPC 2.0 (`initialize`, `ping`,
   `tools/list`, `tools/call`, `resources/list`, `resources/read`), annotates
   every tool with `readOnlyHint`, `destructiveHint`, `idempotentHint`, and
   `openWorldHint`, serves brand-themed inline MCP Apps cards (`ui://widget/*.html`,
   `text/html;profile=mcp-app`), and exposes fourteen strictly company-pinned
   accounting tools (hidden for the zero-books `ansatt` role, which sees only
   eight self-scoped employee/timesheet tools):
   - **Read & inspect:** `get_agent_permissions` (exact scopes, approval gates,
     and non-overridable Rule 5 guardrails), `get_company_overview`,
     `list_vouchers`, `get_resultat_balanse`, `list_invoices` (supports
     `payment_status` such as `unpaid` and `overdue` with live kundereskontro
     balances), `list_purchases` (supplier bills on account 2400 with unpaid and
     overdue totals), `get_vat_summary` (Norwegian MVA per termin with output
     VAT, input VAT, net VAT, deadlines, and filed status), `list_deadlines`,
     `search_kontohjelp`, `list_projects`, `get_project_report` (project
     revenue, exact `total_duration_seconds` / `total_duration_display`,
     unbilled WIP, rebill outlays, GL dimension expenses, and gross margin), and
     `get_dimension_report` (annual income/costs per SAF-T dimension value such
     as `PROSJEKT` or `AVDELING`).
   - **Prepare drafts & queue receipts (never posts to the ledger):**
     `create_invoice_draft` (creates an editable `utkast` in NOK or foreign
     currency such as GBP/EUR/USD; never issues, posts to the ledger, or sends
     invoices) and `upload_to_mottak` (uploads 1 to 10 base64-encoded receipt
     photos or PDF invoices into **Innboks** with `source_kind: "opplasting"`,
     `sender_trust: "egen_opplasting"`, `status: "ny"`, magic-byte validation,
     deterministic matching hints, and duplicate checks so a person can book
     them later on PC or in the app). Both accept an optional `idempotency_key`
     so retries return the original result with `idempotency_replayed: true`
     instead of creating duplicates, or `idempotency_conflict` if the payload
     changed.
   - **Self-scoped employee & timesheet tools (available to `ansatt` and higher):**
     `list_my_projects`, `get_my_week` (includes exact
     `total_worked_duration_seconds` / `total_worked_duration_display` and
     per-entry `duration_seconds`, `duration_minutes`, `duration_display`),
     `log_my_hours` (accepts exact `duration` such as `'1:20'`,
     `duration_minutes` such as `80`, `hours`, or `started_at`/`ended_at`, plus
     an optional `idempotency_key` scoped to `(company_id, user_id, tool_name)`
     for 24 hours so timeout retries replay the original registration cleanly),
     `start_my_clock`, `stop_my_clock` (returns exact `duration_seconds`,
     `duration_minutes`, and `duration_display`), `get_my_shifts`,
     `get_my_vacation_balance`, and `list_my_payslips`.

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
  management), approval gates (`/godkjenning/`, including default approval on
  first-time PSD2 bank reads and Innboks e-mail / Søppelpost content reads
  while `mottak/antall` counts work immediately), 15-minute access token expiry,
  and refresh token reuse detection apply identically to REST and MCP calls.
- **Stop access anytime:** Revoke any OAuth client on `/utvikler/#oauth-klienter`
  («Tilbakekall») or stop individual minted keys on
  `https://myntos.no/organisasjon/#tilgang`.

## Related

- [Invite an AI to the books](https://myntos.no/llms/help/ai/invite-an-ai.md)
- [What an AI's key can never do](https://myntos.no/llms/help/ai/what-a-key-can-never-do.md)
- [Approve what an AI asks to do](https://myntos.no/llms/help/ai/approve-what-an-ai-asks.md)
