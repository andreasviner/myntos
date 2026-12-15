---
title: See and stop an AI's key
description: How a person sees the keys made for AI assistants and programs in Myntos, what they may do, when they were last used, and how to stop one at once. Use when someone wants to disconnect ChatGPT or Claude from Myntos, or check which AIs have access.
pages: /organisasjon/
skill: myntos-connect
---

# See and stop an AI's key

## They might ask

- «Hvordan fjerner jeg ChatGPT sin tilgang til regnskapet?»
- «Hvilke KI-er har tilgang til Myntos?»
- «Jeg tror nøkkelen har lekket. Hva gjør jeg?»

## Steps

1. Open «Innstillinger for selskapet» (gear icon at the top right) and go to
   «Tilgang».
2. The card «KI-agenter og API-nøkler» lists the keys, with «Får gjøre»
   (for example «Forbereder selv, bokfører etter godkjenning», plus a
   «Direkte PSD2-banktilgang» badge on keys allowed to fetch PSD2 bank details
   automatically), «Sist brukt» (and which software used it) and «Status»
   («Venter på agenten», «I bruk», «Utløpt», or why it was stopped). The card
   only appears once keys are switched on for the company.
3. To turn off ongoing PSD2 bank access without stopping the whole key, press
   «Slå av banktilgang» on its row. Future PSD2 bank-data requests from that
   key will immediately wait on «Godkjenning» again.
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
