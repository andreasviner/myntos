---
title: Use the Myntos API and developer portal
description: How developers and technical users explore the Myntos REST API on the public API og utviklere page (/api/), copy cURL, TypeScript or Python quickstarts, browse and test endpoints with the interactive OpenAPI 3.1 explorer, look up error codes, and generate typed SDKs. Use when someone asks for API documentation, OpenAPI, code examples, rate limits, idempotency, or how to build an integration with Myntos.
pages: /api/
skill: myntos-connect
---

# Use the Myntos API and developer portal

«API og utviklere» (`https://myntos.no/api/`) is Myntos's public, no-login
developer portal. The API is included at 0 kr with full parity against the web
app, no application process, and no per-request fees. Every endpoint is
documented in the live OpenAPI 3.1 schema
(`https://api.myntos.no/api/v1/openapi.json`).

## They might ask

- «Har Myntos et API, og hvor finner jeg dokumentasjonen?»
- «Hvor finner jeg kodeeksempler for Myntos API i TypeScript, Python eller cURL?»
- «Kan jeg teste API-et i nettleseren eller generere en klient fra OpenAPI?»
- «Hvilke feilkoder og rate-limits har Myntos-API-et?»
- "Where is the Myntos REST API documentation and interactive endpoint explorer?"

## Before they start

- Reading `/api/`, the OpenAPI 3.1 schema, `GET /api/v1/meta/errors`, and
  `GET /api/v1/webhooks/events` requires **no account and no key**.
- To call company endpoints (either from their own program or with «Prøv
  kallet» inside the explorer), they need either:
  - an **agent/program key** (`myntos_ck_...`, exchanged for `myntos_at_...`
    and rotating `myntos_rt_...`), created under «Innstillinger for selskapet»
    → «Tilgang» → «Inviter en KI»
    ([Connect your own program or script](https://myntos.no/llms/help/ai/connect-your-own-program.md)), or
  - an IP-bound **server integration key** (`myntos_ik_...`) for automated
    invoicing without per-request approval, created under «Innstillinger for
    selskapet» → «Integrasjoner»
    ([Make an integration key for a server that invoices on its own](https://myntos.no/llms/help/ai/make-an-integration-key.md)).

## Steps

1. Open «API og utviklere» (`https://myntos.no/api/`), also linked from the
   footer («API og utviklere») and from «Utviklerinnstillinger»
   (`https://myntos.no/utvikler/`).
2. Under «Koble til ChatGPT, Claude, Gemini og Cursor med MCP»
   (`https://myntos.no/api/#mcp`), press «Kopier MCP-lenke» to copy
   `https://api.myntos.no/api/v1/mcp` (or «Kopier JSON» for Cursor / Claude
   Code) and follow the 3-step OAuth 2.1 guide without logging in first, or read
   how manual Bearer keys and non-MCP REST agents work.
3. Under «Hurtigstart på 5 minutter», choose one of the four language tabs
   («cURL», «TypeScript», «Python», or «Integrasjonsnøkkel») and press «Kopier»
   to copy a working quickstart that exchanges a key, checks
   `GET /api/v1/agent/me`, lists invoices, and posts a request with
   `Idempotency-Key`.
4. Under «To nøkkeltyper, tydelige grenser», compare agent/program keys
   (`read`, `write`, `post`, optional `202 approval_pending`) against
   integration keys (`myntos_ik_...`) and see which security actions are
   human-only.
5. Under «Bygget for trygg og forutsigbar utvikling», read how
   `Idempotency-Key`, `X-Request-Id`, `X-RateLimit-Limit` /
   `X-RateLimit-Remaining` / `X-RateLimit-Reset`, and exact decimal-string
   amounts work.
6. Under «Signerte HTTPS-webhooks i sanntid», inspect the live list of all
   supported webhook events (loaded from `GET /api/v1/webhooks/events`) and
   copy the HMAC-SHA256 signature verification example.
7. Under «Interaktiv endepunktutforsker»:
   - Filter endpoints by text search, HTTP method («Alle», «GET», «POST»,
     «PUT», «PATCH», «DELETE»), scope, or domain group.
   - Click any endpoint to inspect its description, path/query parameters,
     request body schema, response codes, and ready-to-copy cURL / TypeScript /
     Python snippets.
   - Optional: paste a short-lived `myntos_at_...` or `myntos_ik_...` token
     into the explorer's test bar (kept strictly in browser memory, never saved
     to storage) and send a live test request against `api.myntos.no`.
8. Under «Feilkodekatalog», search every API error code and HTTP status (loaded
   live from `GET /api/v1/meta/errors`).
9. Under «Generer ferdige klienter på sekunder», copy the `openapi-typescript`
   or `openapi-python-client` command to generate a strongly typed SDK straight
   from `https://api.myntos.no/api/v1/openapi.json`.

## Good to know

- **No hidden private API:** Everything the web app does uses the same public
  `/api/v1` endpoints.
- **No permanent secret storage in the browser:** Any token pasted into «Prøv
  kallet» stays in page memory only and disappears on refresh.
- **Free manual journal entries and atomic batching:** Developers and
  accountants can post balanced manual vouchers via
  `POST /api/v1/companies/{company_id}/manuelt-bilag` or up to 50 vouchers in
  one atomic transaction via `/manuelt-bilag/batch`.

## Related

- [Connect your own program or script](https://myntos.no/llms/help/ai/connect-your-own-program.md)
- [Make an integration key for a server that invoices on its own](https://myntos.no/llms/help/ai/make-an-integration-key.md)
- [Configure outbound webhooks](https://myntos.no/llms/help/ai/configure-outbound-webhooks.md)
- [Configure your own AI backend (Egen KI-backend)](https://myntos.no/llms/help/ai/configure-custom-ai-backend.md)
- Connecting and API rules for agents:
  [myntos-connect](https://myntos.no/llms/skills/myntos-connect.md)
