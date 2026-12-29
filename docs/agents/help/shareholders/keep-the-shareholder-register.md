---
title: Keep the shareholder register (aksjeeierbok)
description: How a person sets up share classes, adds shareholders, imports last year's figures from Skatteetaten, and records corporate or share transfer events on the Aksjonærregisteroppgave page in Myntos. Use when someone asks how to maintain an aksjeeierbok, add shareholders, record dividends, share issues, or share sales in Myntos.
pages: /aksjonaer/
skill: myntos-aksjonaer
---

# Keep the shareholder register (aksjeeierbok)

Norwegian law (aksjeloven § 4-5) requires every aksjeselskap (AS or ASA) to
keep an up-to-date aksjeeierbok showing share classes, shareholders, share
counts, and changes. Myntos calculates Aksjonærregisteroppgaven (RF-1086)
directly from this register and cross-checks total share capital against ledger
account `2000` (Aksjekapital).

## They might ask

- «Hvordan fører jeg aksjeeierboken i Myntos?»
- «Hvordan legger jeg til en aksjonær eller registrerer utbytte?»
- «Hvordan registrerer jeg salg av aksjer eller nyemisjon?»
- "How do I update the shareholder register in Myntos?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator» or «Eier» to add or change
  entries («Leser» can view and download XML).
- For Norwegian personal shareholders, have their 11-digit fødselsnummer or
  D-nummer ready; for Norwegian company shareholders, their 9-digit
  organisasjonsnummer; for foreign shareholders, their UTL ID (if issued by
  Skatteetaten) or name and ISO-2 country code.

## Steps

1. Open «Mer» in the top menu → «Aksjonærregisteroppgave», click
   «Til aksjonærregisteroppgaven →» from «Frister», or go directly to
   `https://myntos.no/aksjonaer/`.
2. Pick the income year with the `‹` and `›` arrows at the top right.
3. **Automatic setup from Brønnøysund and Skatteetaten:**
   - When the shareholder register is empty, Myntos automatically fetches public
     share capital, share count, par value, founding date, and board/management
     name suggestions from Brønnøysundregistrene.
   - If the company existed in the prior year and has an approved Altinn system
     user, Myntos automatically imports last year's share classes, shareholders,
     and opening balances from Skatteetaten. Otherwise Myntos automatically
     creates `01 Ordinære aksjer` from Brønnøysund.
   - To manually refresh from Brønnøysund, re-fetch from Skatteetaten, or
     upload prior-year RF-1086 / RF-1086-U XML or ZIP files, expand «Hent eller
     importer opplysninger» at the bottom of the page.
   - To edit opening capital or add additional share classes (such as A/B
     shares), expand «Aksjeklasser og inngående kapital» and click «Ny
     aksjeklasse» or «Endre».
4. **Add shareholders:** under «Aksjeeierbok», click a suggested name from
   Brønnøysund (if an owner is on the board or is daglig leder) or click «Legg
   til aksjonær». Pick «Norsk person», «Norsk selskap (AS mv.)» or «Utenlandsk
   aksjonær», fill in the identifier and name (entering a 9-digit org.nr. for a
   Norwegian company shareholder automatically fills in the company name and
   address from Brønnøysund), review any pre-filled opening shares, expand
   «Adresse, landkode, e-post og egne aksjer (valgfritt)» if needed, and click
   «Lagre aksjonær». Public registries do not expose shareholders or exact
   ownership shares (not even for >25 % owners), so add only actual owners and
   confirm their national ID. Use «Endre» on a row to update details later
   (leave fødselsnummer blank while editing to keep the stored number).
5. **Record events during the year:** when a newly founded AS has owners ready
   (or a resolved dividend from «Lån og utbytte» has not yet been entered),
   click «Forhåndsutfyll stiftelse» or «Forhåndsutfyll utbytte» right above
   «Aksjeeierbok», or expand «Hendelser i året» and click «Registrer hendelse».
   Choose the event type («Stiftelse», «Utbytte / aksjonærlån», «Overdragelse
   (kjøp/salg/arv/gave)», «Nyemisjon», or an event under «Kapitalendringer og
   omorganisering»), date, totals, and one line per affected shareholder (use
   «Fordel likt» or «Fordel etter eierandel» when helpful), then click «Lagre
   hendelse».
6. Check any messages at the top of the page. Red items block RF-1086
   submission; yellow notes (such as a difference against ledger account `2000`)
   are advisory checks to verify.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «fødselsnummeret har feil kontrollsiffer» | Typo in the 11-digit fødselsnummer or D-nummer | Check the digits and save again |
| «Aksjeklassen har registrerte hendelser og kan ikke slettes …» | Events or filings depend on the class | Delete the events under «Hendelser i året» first |
| «Aksjekapitalen i aksjeeierboken … avviker fra konto 2000 i regnskapet …» | Booked share capital on account `2000` does not match the register | Post the missing capital voucher (or opening balance) in the ledger, or fix the capital event in the register |

## Good to know

- Personal fødselsnummer is masked as `DDMMYY *****` in the register table and
  is included only in the RF-1086-U XML sent to Skatteetaten.
- If ownership and share capital did not change during the year, no events are
  needed; opening holdings carry straight through to 31.12.

## Related

- [File the shareholder register statement](https://myntos.no/llms/help/shareholders/file-the-shareholder-register-statement.md)
- [Set up an Altinn system user](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md)
- An agent with a key can maintain the register through the API:
  [myntos-aksjonaer](https://myntos.no/llms/skills/myntos-aksjonaer.md)
