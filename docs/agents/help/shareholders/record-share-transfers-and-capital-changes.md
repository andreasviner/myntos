---
title: Record share transfers and capital changes in the shareholder register
description: How a person records share transfers (kjøp/salg/arv/gave), new share issues (nyemisjon), splits, consolidations, and capital increases or reductions in Aksjeeierbok on /aksjonaer/ in Myntos. Use when someone asks how to register a share sale, transfer, emisjon, or aksjesplitt for RF-1086.
pages: /aksjonaer/
skill: myntos-aksjonaer
---

# Record share transfers and capital changes in the shareholder register

Every change in ownership or share capital during the income year, including
share sales, inheritance, gifts, new share issues (`nyemisjon`), bonus issues
(`fondsemisjon`), splits (`aksjesplitt`), and capital changes, must be recorded
under «Hendelser i året» on `/aksjonaer/` so that closing balances on 31.12 and
Aksjonærregisteroppgaven (RF-1086) are accurate.

## They might ask

- «Hvordan registrerer jeg salg eller overdragelse av aksjer i aksjeeierboken?»
- «Hvordan fører jeg nyemisjon eller kapitalforhøyelse for RF-1086?»
- «Hvordan legger jeg inn aksjesplitt eller fondsemisjon i Myntos?»
- "How do I record a share transfer or capital change in Myntos?"

## Before they start

- Creating or deleting shareholder events requires the role «Medlem», «Regnskapsfører»,
  «Administrator», or «Eier».
- The relevant share class must already exist under «Aksjeklasser og inngående
  kapital», and every shareholder involved (both seller and buyer for a
  transfer) must already be added under «Aksjeeierbok» via «Legg til aksjonær».

## Steps

1. Open `https://myntos.no/aksjonaer/` and choose the income year with `‹` and
   `›`.
2. Expand «Hendelser i året» and click «Registrer hendelse» (or click
   «Forhåndsutfyll stiftelse» if shown for a newly founded AS).
3. Choose «Hendelsestype» (and «Aksjeklasse» if the company has more than one
   class):
   - «Overdragelse (kjøp/salg/arv/gave)» for transfers between existing or new
     shareholders.
   - «Stiftelse» for the founding share subscription in a new AS.
   - «Nyemisjon» for newly issued shares with paid-in capital and optional share
     premium (`overkurs`).
   - «Aksjesplitt», «Fondsemisjon», «Kapitalforhøyelse – økt pålydende», or
     «Kapitalnedsettelse / tilbakebetaling overkurs» under «Kapitalendringer og
     omorganisering» for structural capital events.
   - «Likvidasjon / partiell likvidasjon / sletting» with subtype «Likvidasjon
     (oppløsning og sletting av hele selskapet)» (code `L`) when the AS is being
     dissolved and deleted, reducing closing shares and share capital to zero.
4. Pick the matching Skatteetaten «Undertype» (for example kjøp/salg, arv, or
   gave on an «Overdragelse») and enter the event «Dato». Expand «Valgfrie
   felter (beskrivelse, overkurs, klokkeslett)» if you need to add a description,
   share premium, per-share amount, or time of day.
5. Fill in the capital fields shown for the event type («Antall aksjer
   (samlet)», «Pålydende etter hendelsen (kr)», or «Samlet beløp / aksjekapital
   (kr)»).
6. Under «Fordeling på aksjonærer», click «Legg til linje» for each shareholder
   affected (or click «Fordel likt» on a «Stiftelse» or «Nyemisjon» to split
   shares and amounts evenly):
   - On an «Overdragelse», record the seller's reduction («Selger / avgiver»)
     and the buyer's addition («Kjøper / mottaker») so the total shares across
     the class stays balanced.
   - On a «Nyemisjon» or «Stiftelse», list each subscribing shareholder and
     their share count (each line's amount calculates automatically from shares
     multiplied by par value).
7. Click «Lagre hendelse». Myntos recalculates the top summary figures and
   «Aksjeeierbok» immediately.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| A shareholder is missing from the dropdown under «Fordeling på aksjonærer» | The buyer or subscriber has not been added to «Aksjeeierbok» yet | Click «Legg til aksjonær» first, save the shareholder, then return to «Registrer hendelse» |
| Red validation error at the top after saving an «Overdragelse» | The shares deducted from the seller do not equal the shares added to the buyer | Delete or correct the event so the net share change across all shareholders equals zero |
| Yellow difference against account `2000` after a «Nyemisjon» | The capital event was added to `/aksjonaer/`, but the paid-in capital has not been booked in the ledger | Book the capital increase on account `2000` (and `2020` for share premium) via «Manuelt bilag» (`/manuelt-bilag/`) |

## Good to know

- Events recorded in `/aksjonaer/` update the shareholder register and RF-1086
  XML only; they do not post vouchers to the accounting ledger. Book capital
  increases or reductions in the ledger separately so account `2000` matches
  «Aksjekapital 31.12» (shown with the chosen year, for example
  «Aksjekapital 31.12.2026»).
- If ownership and share capital did not change at all during the year, leave
  «Hendelser i året» empty and file RF-1086 directly with unchanged balances.

## Related

- [Keep the shareholder register (aksjeeierbok)](https://myntos.no/llms/help/shareholders/keep-the-shareholder-register.md)
- [File the shareholder register statement (RF-1086)](https://myntos.no/llms/help/shareholders/file-the-shareholder-register-statement.md)
- [End the books when the company is dissolved](https://myntos.no/llms/help/opening-balance-and-year-end/end-the-books-when-the-company-is-dissolved.md)
- [Post a manual voucher](https://myntos.no/llms/help/opening-balance-and-year-end/post-a-manual-voucher.md)
- An agent with a key can register shareholder events through the API:
  [myntos-aksjonaer](https://myntos.no/llms/skills/myntos-aksjonaer.md)
