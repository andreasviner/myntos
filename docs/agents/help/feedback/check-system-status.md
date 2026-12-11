---
title: Check system status and uptime
description: How a person checks live Myntos service availability, 90-day uptime history, and active or recent service notices on the Driftsstatus page. Use when someone asks if Myntos is down, slow, or has a status page.
pages: /status/
skill: myntos-connect
---

# Check system status and uptime

The public **Driftsstatus** page (`https://myntos.no/status/`) shows live availability for Myntos API, database, encrypted document storage, sign-in, EHF/Peppol, Altinn/Skatteetaten, and built-in AI, together with 90-day uptime history and any active or resolved service notices.

## They might ask

- «Er Myntos nede nå?»
- «Hvor finner jeg driftsstatus for Myntos?»
- "Does Myntos have a status page showing uptime?"

## Steps

1. Open «Driftsstatus» in the footer under «Ressurser», or go directly to `https://myntos.no/status/`.
2. Read the top status banner to see whether all services are operating normally («Alle systemer fungerer normalt»), degraded, under planned maintenance, or experiencing an outage, together with «Oppetid siste 90 dager».
3. Press «Oppdater nå» to run a fresh live check.
4. Inspect «Oppetid siste 90 dager» by hovering over or selecting any daily bar to view that day's status, check count, and average database latency.
5. Check «Tjenester og komponenter» for individual component status and «Tidligere hendelser» for resolved incidents from the last 90 days.

## Good to know

- The `/status/` page is hosted on Cloudflare Workers separately from the API server in Norway, so it remains reachable even if the API server goes down.
- Automated checks run every five minutes without touching any customer data. Days before monitoring started show «Ingen måling» rather than fabricated uptime numbers.
- If you see a bug or outage not listed on `/status/`, click «Meld en feil» (`https://myntos.no/tilbakemelding/`) or email `kontakt@myntos.no`.

## Related

- [Review security and encryption](https://myntos.no/llms/help/feedback/review-security-and-encryption.md)
- [Report a bug or ask for something](https://myntos.no/llms/help/feedback/report-a-bug-or-ask-for-something.md)
- Automated clients can fetch the same JSON feed from `GET /api/v1/status`:
  [myntos-connect](https://myntos.no/llms/skills/myntos-connect.md)
