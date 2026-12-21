---
title: See and stop an AI's key
description: How a person sees the keys made for AI assistants and programs in Myntos, what they may do, when they were last used, how to disable ongoing PSD2 bank access («Slå av banktilgang») or Innboks email reading («Slå av e-postlesing»), and how to stop a key at once. Use when someone wants to disconnect ChatGPT or Claude from Myntos, turn off email reading or PSD2 access on a key, or check which AIs have access.
pages: /organisasjon/
skill: myntos-connect
---

# See and stop an AI's key

## They might ask

- «Hvordan fjerner jeg ChatGPT sin tilgang til regnskapet?»
- «Hvordan slår jeg av e-postlesing eller banktilgang på en KI-nøkkel?»
- «Hvilke KI-er har tilgang til Myntos?»
- «Jeg tror nøkkelen har lekket. Hva gjør jeg?»

## Steps

1. Open «Innstillinger for selskapet» (gear icon at the top right) and go to
   «Tilgang».
2. The card «KI-agenter og API-nøkler» lists the keys, with «Får gjøre»
   (for example «Forbereder selv, bokfører etter godkjenning», plus a
   «Direkte PSD2-banktilgang» badge on keys allowed to fetch PSD2 bank details
   automatically and a «Leser e-post i Innboks» badge on keys allowed to read
   received Innboks e-mails and Søppelpost automatically), «Sist brukt» (and
   which software used it) and «Status» («Venter på agenten», «I bruk»,
   «Utløpt», or why it was stopped). The card only appears once keys are
   switched on for the company.
3. To turn off ongoing PSD2 bank access or Innboks e-mail reading without
   stopping the whole key, press «Slå av banktilgang» or «Slå av e-postlesing»
   on its row. Future PSD2 bank-data or Innboks e-mail requests from that key
   will immediately wait on «Godkjenning» again (total inbox counts via
   `mottak/antall` continue to work without approval).
4. To stop a key completely, press «Stopp» on its row. It stops at once; the
   AI's next request is refused, and anything it was waiting to have approved
   can no longer be approved.

## Good to know

- Everybody sees their own keys. An owner or administrator sees everybody's
  and can stop any of them.
- A stopped key cannot be started again. Make a new one with «Inviter en KI».
- If a line above the list says something like «2 forespørsler venter på
  godkjenning», it links to «Godkjenning».
- The line under the list, «Les mer om KI i Myntos», is about Myntos's own KI,
  the one that reads the bilag, not about keys
  (https://myntos.no/llms/help/ai/what-myntos-ki-does.md).
- Myntos stops a key by itself if a refresh token is used twice (a sign it
  was copied) or if it keeps trying things it may not do, and e-mails the
  person.

## Related

- [Turn off keys for the company](https://myntos.no/llms/help/ai/turn-off-keys-for-the-company.md)
- [Invite an AI](https://myntos.no/llms/help/ai/invite-an-ai.md)
