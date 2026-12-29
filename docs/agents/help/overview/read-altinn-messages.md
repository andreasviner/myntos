---
title: Read messages and receipts from Altinn
description: How a person in Myntos reads letters from Skatteetaten, skatteoppgjør notices, and filing receipts for MVA, skattemelding, RF-1086, and årsregnskap via Altinn Dialogporten on the Meldinger og krav page. Use when someone asks where to see Altinn messages, receipts, or skatteoppgjør in Myntos.
pages: /meldinger/
skill: myntos-meldinger
---

# Read messages and receipts from Altinn

«Meldinger og krav» shows the company's digital correspondence from Altinn
Dialogporten directly inside Myntos: letters from Skatteetaten, skatteoppgjør
notices, and receipts for filed MVA-melding, skattemelding,
Aksjonærregisteroppgaven (RF-1086), and årsregnskap (RR-0002).

## They might ask

- «Hvor finner jeg meldinger og kvitteringer fra Altinn i Myntos?»
- «Kan jeg se skatteoppgjøret i Myntos?»
- «Hvor er brevet fra Skatteetaten?»
- "Where do I read Altinn messages and filing receipts in Myntos?"

## Before they start

- Every accounting role in the company («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator», «Eier») can open «Meldinger og krav».
- The company must have an approved Altinn 3 system user (systembruker). If not,
  an «Administrator» or «Eier» sets it up first:
  [Set up an Altinn system user (systembruker)](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md).

## Steps

1. Open «Mer» in the top menu → «Meldinger og krav» (or open
   `https://myntos.no/meldinger/`, or click «Meldinger og krav →» from
   «Frister»).
2. Under «Meldinger fra Altinn (Dialogporten)», narrow the list if needed with
   «Avsender» («Alle avsendere», «Skatteetaten», «Brønnøysundregistrene»),
   «Status» («Alle statuser», «Ny», «Krever handling», «Pågår», «Fullført»),
   or «Søk i meldinger», then press «Filtrer».
3. Unread messages carry an «Ulest» badge. Click «Vis detaljer» on a message to
   load the full thread («Meldinger i saken»), attachments, and links from the
   agency. Click «Skjul detaljer» to close it again.
4. Click «Åpne i Altinn ↗» on any message (or «Åpne innboks i Altinn ↗» at the
   top of the section) to open it directly in Altinn's inbox.
5. Press «Oppdater meldinger» to fetch the latest list, or «Last inn flere
   meldinger» at the bottom when more pages exist.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Selskapet må ha en godkjent Altinn-systembruker for å hente meldinger og kvitteringer fra Altinn.» | No approved Altinn systembruker exists for this company yet | Click «Sett opp Altinn-systembruker →» (or «Altinn-tilkobling» at the top right) as an «Administrator» or «Eier» |
| «Ingen meldinger funnet i Altinn for dette selskapet med gjeldende filter.» | No dialogs match the selected sender, status, or search text, or the systembruker has no dialogs yet | Clear the filters and press «Filtrer», or open Altinn via «Åpne innboks i Altinn ↗» |
| «Klarte ikke å hente meldinger fra Altinn Dialogporten akkurat nå.» | Altinn did not answer or the systembruker is no longer active | Press «Oppdater meldinger» again, or check the connection under «Altinn-tilkobling» |

## Good to know

- Reading a message in Myntos is read-only and does not change anything in the
  books.
- Messages are always scoped strictly to the company currently selected in the
  top-right menu.

## Related

- [Check claims and payments with Skatteetaten](https://myntos.no/llms/help/overview/check-skatteetaten-claims-and-payments.md)
- [See your deadlines](https://myntos.no/llms/help/overview/see-your-deadlines.md)
- [Set up an Altinn system user (systembruker)](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md)
- An agent with a key can read the same dialogs through the API:
  [myntos-meldinger](https://myntos.no/llms/skills/myntos-meldinger.md)
