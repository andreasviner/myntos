---
title: Self-host an AI model for Myntos
description: Overview of the public self-hosting guide on /ki/selvhosting/ in Myntos, covering Løynd on-prem (loynd.no/on-prem/), using your own Løynd API key, and easy step-by-step self-hosting with Ollama + Caddy, vLLM (Docker), and Cloudflare Tunnel. Use when someone asks how to host their own AI model for Myntos or where to get Løynd self-hosting.
pages: /ki/selvhosting/
skill: myntos-ki
---

# Self-host an AI model for Myntos

The public guide «Selvhosting av KI» (`https://myntos.no/ki/selvhosting/`)
explains everything a person needs to run their own AI model and connect it to
Myntos under «Utviklerinnstillinger» (`https://myntos.no/utvikler/#ki-backend`),
without reading low-level API documentation.

## They might ask

- «Hvordan selvhoster jeg en KI-modell til Myntos?»
- «Har Løynd en ferdig løsning for selvhosting / on-prem?»
- «Hvordan setter jeg opp Ollama eller vLLM med HTTPS for Myntos?»
- "How can I self-host my own LLM backend for Myntos?"

## What the guide covers

1. **Easiest path (Løynd on-prem or your own Løynd key):** Links directly to
   Løynd on-prem (`https://loynd.no/on-prem/`) for turnkey private hosting in
   Norway, and explains pasting a personal Løynd API key (`loynd.no/developers`)
   using the «Løynd» preset on «Utviklerinnstillinger».
2. **Requirements and model sizing:** What Myntos calls
   (`POST /v1/chat/completions`, public HTTPS, Bearer API key, 16k–32k context)
   and practical model/VRAM recommendations for «Medium» and «Smart».
3. **Option 1 (Ollama + Caddy):** Installing Ollama, pulling Medium and Smart
   models, and putting a 5-line `Caddyfile` in front for automatic HTTPS and
   Bearer token protection.
4. **Option 2 (vLLM, Docker):** Running vLLM with `--api-key` and
   `--enable-prefix-caching` for higher concurrency and fast follow-up answers.
5. **Option 3 (Behind a firewall):** Using Cloudflare Tunnel or Tailscale Funnel
   (including encrypted `CF-Access-Client-Id` / `CF-Access-Client-Secret`
   headers in Advanced settings).
6. **Copy-paste JSON template:** Ready-to-use JSON block with «Kopier
   eksempel-JSON» for pasting straight into «Hurtigoppsett med JSON» on
   «Utviklerinnstillinger».
7. **Privacy, image OCR and troubleshooting:** Clarifies that digital PDFs
   extract locally, while images and scanned PDFs go to the company's custom
   model first if it supports vision and fall back automatically to built-in
   Løynd OCR in Norway when the custom model is text-only (so self-hosters do
   not need a vision model), and explains common HTTP 400/401/404, timeout and
   SSRF errors.

## Related

- [Configure your own AI backend (Egen KI-backend)](https://myntos.no/llms/help/ai/configure-custom-ai-backend.md)
- [What Myntos's own KI does](https://myntos.no/llms/help/ai/what-myntos-ki-does.md)
- [Choose the KI level, and add a picture to a KI box](https://myntos.no/llms/help/ai/choose-a-ki-level.md)
