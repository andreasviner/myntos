---
title: Configure your own AI backend (Egen KI-backend)
description: How an owner or administrator connects a company's own AI model (their own Løynd API key, Løynd on-prem, Ollama, vLLM or another OpenAI-compatible HTTPS endpoint) for «Medium» and «Smart» on the Utviklerinnstillinger page in Myntos, tests the connection, uses optional Advanced JSON settings, or resets back to built-in Løynd. Use when someone asks how to bring their own AI backend or API key to Myntos.
pages: /utvikler/
skill: myntos-ki
---

# Configure your own AI backend (Egen KI-backend)

On «Utviklerinnstillinger» (`https://myntos.no/utvikler/#ki-backend`), an owner
or administrator can connect the company's own OpenAI-compatible AI endpoint for
«Medium» and «Smart» (and optionally «Lite» under Advanced settings) without
needing a Myntos KI plan. Digital PDFs extract locally; images are sent to the
company's custom endpoint first if it supports vision, and fall back
automatically to Myntos's built-in Løynd OCR in Norway only when the custom
model is text-only (and built-in fallback is allowed).

For security, managing «Egen KI-backend» is **human-only** (closed to all AI
agent keys and server integration keys). API keys and custom HTTP headers are
encrypted at rest with Fernet and never shown again after saving.

## They might ask

- «Hvordan legger jeg inn min egen KI-modell i Myntos?»
- «Kan jeg bruke min egen Løynd-nøkkel eller lokal Ollama/vLLM som KI-backend?»
- «Hvor finner jeg utviklerinnstillinger i Myntos?»
- "How do I connect my own OpenAI-compatible AI backend for Medium and Smart in Myntos?"

## Before they start

- They must have the role «Administrator» or «Eier» in the company
  ([Roles and what each may do](https://myntos.no/llms/help/company-and-access/roles-and-permissions.md)).
  Members and viewers see «Krever administrator- eller eierrolle».
- KI must be turned on for the company under «Innstillinger for selskapet» →
  «Tilpasning» → «KI i Myntos» (`https://myntos.no/organisasjon/#ki`) for the configured models
  to be used
  ([Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)).
- They need either a Løynd API key (`loynd.no/developers` or Løynd on-prem) or a
  public **HTTPS** OpenAI-compatible `/v1/chat/completions` URL. Private, local
  and link-local addresses (`localhost`, `127.0.0.1`, `10.x.x.x`, `192.168.x.x`)
  are rejected on `myntos.no` to prevent SSRF.

## Steps: quick setup with Løynd

1. Open the company menu at the top right and select «Utviklerinnstillinger»
   (`https://myntos.no/utvikler/`).
2. Under «Egen KI-backend», select the preset «Løynd». This fills in
   `https://api.loynd.no` and the default models `medium` and `high` (or enter
   your own Løynd on-prem HTTPS address).
3. Paste your own Løynd API key into «API-nøkkel».
4. Press «Test tilkobling» to verify that both «Medium» and «Smart» answer.
5. Tick «Bruk denne KI-backenden for selskapet» and the privacy acknowledgement
   box «Jeg forstår at regnskapsopplysninger og bilagstekster sendes til
   endepunktet jeg legger inn, og at selskapet selv har ansvaret for personvern
   og hvor serveren kjører (innenfor eller utenfor EØS).».
6. Press «Lagre oppsett».

## Steps: custom or self-hosted model

1. Open «Utviklerinnstillinger» (`https://myntos.no/utvikler/#ki-backend`).
2. Select «Egendefinert (OpenAI-kompatibel)».
3. Fill in «Adresse (URL)» (for example `https://ki.mittselskap.no`; Myntos
   shows the exact `/chat/completions` URL underneath) and «API-nøkkel».
4. Fill in «Medium-modell» and/or «Smart-modell» with the model names your
   server serves.
5. Optional: tick «Bruk egne adresser eller nøkler for Medium og Smart» if the
   two levels run on different servers or keys.
6. Optional: expand «Avanserte innstillinger (JSON, Lite-modell og
   tidsgrense)» to:
   - override «Lite-modellnavn» (leave blank to keep built-in Løynd in Norway),
   - pass extra JSON parameters in «Ekstra JSON i forespørselen (`extra_body`)»
     (set a key to `null`, e.g. `{"temperature": null}`, to strip a default),
   - add encrypted custom headers in «Ekstra HTTP-headere som JSON (krypteres)»,
   - set «Tidsgrense i sekunder (valgfritt, 10–600)», or
   - paste a JSON snippet under «Hurtigoppsett med JSON» and press «Bruk JSON i
     skjemaet».
7. Press «Test tilkobling», tick «Bruk denne KI-backenden for selskapet» and
   the privacy box, then press «Lagre oppsett».

## Steps: reset back to built-in Løynd

1. Open «Utviklerinnstillinger» (`https://myntos.no/utvikler/#ki-backend`).
2. Press «Tilbakestill til innebygd Løynd» and confirm. This deletes the saved
   custom configuration and all encrypted API keys/headers immediately.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Krever administrator- eller eierrolle» | Their role is «Medlem», «Leser» or «Revisor» | Ask an «Administrator» or «Eier» to configure it |
| «Trenger du hjelp?» | They are unsure how to self-host a model | Open «Hjelp til selvhosting» (`https://myntos.no/ki/selvhosting/`) |
| «Avvist med HTTP 401: sjekk API-nøkkelen.» | Wrong or missing Bearer token | Re-paste the API key and press «Test tilkobling» |
| «Fant ikke endepunktet eller modellen (HTTP 404)» | Wrong model name or base path | Check the model id on your server (e.g. `ollama list`) and the preview URL |
| «Blokkert av sikkerhetssjekk (privat eller lokal nettverksadresse).» | URL points to localhost or private LAN IP | Put a public HTTPS domain or tunnel (Caddy, Cloudflare Tunnel) in front |
| «Serveren avviste forespørselen (HTTP 400)» | Model rejects `temperature: 0` or `max_tokens` | Add `{"temperature": null}` or `{"max_completion_tokens": 4096}` in «Ekstra JSON i forespørselen (`extra_body`)» |

## Good to know

- **No Myntos KI plan needed:** Any level configured on an active custom AI
  backend unlocks «Medium» / «Smart» everywhere in Myntos (KI-chat, «Bokfør»,
  «Faktura», «Analyse») and never counts against Myntos's weekly KI quota.
- **Privacy and EEA:** When enabled, the company itself is responsible for data
  residency and processor terms for the endpoint it configures, including any
  images sent to a vision-capable custom model. Digital PDFs extract locally;
  text-only custom models fall back automatically to Myntos's built-in Løynd
  OCR in Norway (unless «Lite» is also overridden).
- **Other developer tools on the same page:** «Utviklerinnstillinger» also links
  to «API-portal og utforsker» (`/api/`), «Utgående webhooks» (`/webhooks/`),
  «Integrasjonsnøkler» (`/organisasjon/#integrasjoner`), «KI-agenter og
  API-nøkler» (`/organisasjon/#tilgang`), «Guide til selvhosting»
  (`/ki/selvhosting/`), `llms.txt`, and the OpenAPI specification.
- Closing a company turns off its custom AI backend automatically.

## Related

- [Self-host an AI model for Myntos](https://myntos.no/llms/help/ai/self-host-an-ai-model.md)
- [Choose the KI level, and add a picture to a KI box](https://myntos.no/llms/help/ai/choose-a-ki-level.md)
- [Configure outbound webhooks](https://myntos.no/llms/help/ai/configure-outbound-webhooks.md)
- [Where the books go when an AI reads them](https://myntos.no/llms/help/ai/where-the-data-goes.md)
