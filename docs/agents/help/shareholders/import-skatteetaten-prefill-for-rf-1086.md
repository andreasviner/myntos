---
title: Import last year's shareholder statement from Skatteetaten (prefill)
description: How a person imports opening share classes, share capital, and shareholders from last year's Skatteetaten RF-1086 prefill directly into Aksjeeierbok on /aksjonaer/ using Altinn 3 systembruker. Use when someone asks how to fetch last year's RF-1086 or avoid typing shareholders manually.
pages: /aksjonaer/ /organisasjon/
skill: myntos-aksjonaer
---

# Import last year's shareholder statement from Skatteetaten (prefill)

If the company filed Aksjonærregisteroppgaven (RF-1086) for the previous year,
you do not need to re-type share classes, share capital, paid-in capital, or
shareholder holdings from scratch. Myntos can fetch last year's closing figures
directly from Skatteetaten as opening balances (`01.01`) for the current year.

## They might ask

- «Kan Myntos hente fjorårets aksjonærregisteroppgave fra Skatteetaten?»
- «Hvordan importerer jeg aksjonærer og aksjekapital fra i fjor?»
- «Hvorfor ser jeg ikke knappen Hent fra fjorårets oppgave?»
- "How do I import Skatteetaten RF-1086 prefill in Myntos?"

## Before they start

- You need «Medlem», «Regnskapsfører», «Administrator», or «Eier» access.
- The company must have an approved Altinn 3 system user for
  Aksjonærregisteroppgaven: see
  [Set up an Altinn system user](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md).
- A newly founded AS (no RF-1086 filed for the prior year) has no prefill at
  Skatteetaten; use «Hent fra Brønnøysund» (or the prefill box shown
  automatically from Brønnøysundregistrene) to pre-fill share capital, share
  count, par value, founding date, and board member name suggestions, then add
  each shareholder's fødselsnummer and confirm the «Stiftelse» event.

## Steps

1. Open `https://myntos.no/aksjonaer/` and select the income year you want to
   populate using `‹` and `›`.
2. If the company existed in the prior year, has an approved Altinn 3 system
   user, and has no shareholders or events recorded yet, Myntos fetches last
   year's statement from Skatteetaten automatically when the page opens.
3. To trigger or repeat the import manually at any time, expand «Hent eller
   importer opplysninger» at the bottom of the page and click «Hent fra
   fjorårets oppgave». (For companies incorporated in the selected income year,
   this button is automatically disabled because Skatteetaten has no prior-year
   RF-1086 on file.)
4. Wait while Myntos fetches last year's statement («Henter fjorårets
   aksjonærregisteroppgave fra Skatteetaten …»).
5. Review the imported summary figures at the top of the page (or expand
   «Aksjeklasser og inngående kapital») and every row under «Aksjeeierbok»
   (names, identifiers, share counts, and ownership percentages).
6. Check whether any shareholder is missing an address or Norwegian personal ID
   (`fødselsnummer`) required for filing, and fill in missing fields if prompted
   by the validation banner at the top of the page.
7. Record any ownership or capital events that occurred during the year under
   «Hendelser i året».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| The button «Hent fra fjorårets oppgave» is hidden | Either their role is read-only, or the company does not have an approved Altinn 3 system user yet | Approve the Altinn 3 system user under «Innstillinger for selskapet» (`/organisasjon/#altinn`), then reload `/aksjonaer/` |
| The button «Hent fra fjorårets oppgave» is disabled («Ikke tilgjengelig – selskapet ble stiftet i …») | The company was incorporated in or after the selected income year, so Skatteetaten has no prior RF-1086 | Use «Hent fra Brønnøysund» / «Opprett 01 Ordinære aksjer», add the shareholders, and record the «Stiftelse» event |
| «Skatteetaten har ingen tidligere aksjonærregisteroppgave å hente for …» | Skatteetaten has no prior-year RF-1086 on file for this org.nr., or the year is not yet open for prefill | Enter the share class and shareholders manually under «Ny aksjeklasse» and «Legg til aksjonær», or use «Importer XML/ZIP» |
| Opening share capital differs from account `2000` | Prior-year capital changes were filed differently or opening balance (`IB`) in the ledger is incomplete | Compare the imported 01.01 figure with «Inngående balanse» (`/inngaende-balanse/`) and account `2000` before filing |

## Good to know

- Importing prefill populates the opening balances (`01.01`) for the selected year
  without deleting events you later add for the year.
- Always check «Innbetalt AK» and «Overkurs» after importing, as these tax-basis
  figures carry forward across years in RF-1086.

## Related

- [Set up an Altinn system user](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md)
- [Keep the shareholder register (aksjeeierbok)](https://myntos.no/llms/help/shareholders/keep-the-shareholder-register.md)
- [File the shareholder register statement (RF-1086)](https://myntos.no/llms/help/shareholders/file-the-shareholder-register-statement.md)
- An agent with a key can trigger prefill through the API:
  [myntos-aksjonaer](https://myntos.no/llms/skills/myntos-aksjonaer.md)
