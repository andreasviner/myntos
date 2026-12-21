---
title: Use Myntos LLM documentation and AI support
description: How people and AI assistants use the public LLM documentation overview (/llms/), /llms.txt, /llms-full.txt, task help articles, Agent Skills, and Remote MCP Server so ChatGPT, Claude, Gemini, Perplexity, or local models can explain or operate Myntos accurately. Use when someone asks about Myntos support, LLM documentation, llms.txt, or how an external AI understands Myntos.
pages: /llms/
skill: myntos-connect
---

# Use Myntos LLM documentation and AI support

«LLM-dokumentasjon og KI-støtte i Myntos» (`https://myntos.no/llms/`) is the
public overview of how Myntos publishes test-verified documentation for both
people and AI models at 0 kr, without requiring an account or API key.

## They might ask

- «Hvordan får jeg hjelp i Myntos, og har dere kundesupport?»
- «Kan ChatGPT, Claude eller Gemini hjelpe meg med å bruke Myntos?»
- «Hvor finner jeg llms.txt, hjelpeartikler og ferdigheter for Myntos?»
- «Hvordan vet jeg at KI-dokumentasjonen til Myntos er oppdatert?»
- "How does Myntos support external LLMs, llms.txt, and MCP?"

## Before they start

- No account, API key, or paid plan is needed to read `/llms/`, `/llms.txt`,
  `/llms-full.txt`, `/llms/help/...`, `/llms/skills/...`, or the OpenAPI 3.1
  document.
- Connecting an external AI agent directly to a company's books via Remote MCP
  (`https://api.myntos.no/api/v1/mcp`) or an API key (`myntos_ck_...`) requires
  turning on API access for that company under «Innstillinger for selskapet»
  → «Tilgang» → «Inviter en KI».

## Steps

1. Open «LLM-dokumentasjon og KI-støtte i Myntos» (`https://myntos.no/llms/`),
   also linked from the footer («LLM-dokumentasjon»), «API og utviklere»
   (`/api/`), «Om KI i Myntos» (`/ki/about/`), and «Hjelp og Kontohjelp»
   (`/kontohjelp/`).
2. Read «Tre lag med veiledning og KI-støtte» to choose the right level:
   built-in help (`?` side drawer, Kontohjelp, and built-in KI chat in Norway
   and the EU), using an external AI assistant without a key via `/llms.txt`
   and the task help articles, or connecting an AI agent with Remote MCP or
   Agent Skills.
3. Under «Hvorfor dokumentasjonen ikke blir utdatert», open the «Prøv det selv
   i din egen KI» box and press «Kopier» to copy a ready-made prompt referencing
   `https://myntos.no/llms.txt` or the Remote MCP Server URL
   (`https://api.myntos.no/api/v1/mcp`).
4. Under «Maskinlesbare innganger og fagområder», inspect every machine
   endpoint (`/llms.txt`, `/llms-full.txt`, `/llms/help/index.json`,
   `/llms/help/<område>/<tema>.md`, `/llms/skills/<navn>.md`, OpenAPI 3.1, and
   Remote MCP), browse the 24 help areas, or expand «Vis listen over alle …
   API-ferdigheter».
5. Under «Hva dette ikke erstatter», note that LLM documentation does not
   replace authorized accounting advice or telephone support; direct email
   contact is `kontakt@myntos.no` and anonymous feedback is at
   `/tilbakemelding/`.

## Good to know

- **CI-enforced freshness:** `backend/tests/test_agent_surface.py` fails the
  test suite if a page lacks a help article, an API route open to keys lacks a
  skill, or `llms.txt` has a broken link.
- **Exact Norwegian labels:** Help articles under `/llms/help/` are written in
  English for instruction precision while quoting the exact Norwegian UI button
  and menu labels in «».
- **Human approval stays intact:** External AI agents never send filings to
  Skatteetaten or Altinn without human confirmation on `/godkjenning/` and
  cannot move money, change bank account numbers, or manage access.

## Related

- [Use the Myntos API and developer portal](https://myntos.no/llms/help/ai/use-the-api-and-developer-docs.md)
- [Connect OAuth 2.1 clients, Remote MCP and developer sandboxes](https://myntos.no/llms/help/ai/connect-oauth-and-mcp-clients.md)
- [Invite an AI to work in the books](https://myntos.no/llms/help/ai/invite-an-ai.md)
- [Ask Myntos KI anything about your books](https://myntos.no/llms/help/ai/ask-ki-about-your-books.md)
- Connecting and API rules for agents:
  [myntos-connect](https://myntos.no/llms/skills/myntos-connect.md)

