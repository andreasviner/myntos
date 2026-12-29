---
title: Fix annual accounts filing errors
description: How to resolve common blockers and Altinn 3 errors when preparing or submitting årsregnskap (RR-0002) on the Årsregnskap page in Myntos, including open years, missing adoption dates, systembruker permissions, and post-preparation changes. Use when someone gets an error trying to submit årsregnskap.
pages: /aarsregnskap/ /organisasjon/
skill: myntos-aarsregnskap
---

# Fix annual accounts filing errors

Myntos blocks sending RR-0002 when required fields or legal prerequisites are missing, so Regnskapsregisteret does not reject the filing after signing. Each red notice at the top of «Årsregnskap» names the exact item to fix.

## They might ask

- «Hvorfor får jeg ikke sendt årsregnskapet i Myntos?»
- «Årsregnskapet sier at regnskapsåret ikke er avsluttet ennå»
- «Altinn avviser innsendingen av årsregnskap, hva gjør jeg?»
- "Why is my årsregnskap submission blocked in Myntos?"

## Before they start

- Check that you are signed in with a role that can submit («Medlem», «Regnskapsfører», «Administrator», or «Eier») and that the signer holds an eligible role in Brønnøysund (styreleder, styremedlem, daglig leder, or Altinn «Regnskapsmedarbeider» / «Utfyller/Innsender» for årsregnskap).

## Steps

1. Open «Mer» → «Årsregnskap» (`https://myntos.no/aarsregnskap/`) and read every red notice at the top of the page.
2. Match the message to the fix in the table below.
3. Save any updated fields with «Lagre utkast og noter».
4. Retry «Klargjør og lås i Altinn (systembruker)», «Klargjør i Altinn (ID-porten)», or «Send og signer med ID-porten».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Regnskapsåret … er ikke avsluttet ennå» | Year-end closing has not been posted | Open «Årsavslutning» (`/arsavslutning/`), review tax and profit allocation, and close the year |
| «Oppgi dato for fastsettelse av årsregnskapet» | General meeting adoption date is empty | Open the «Selskap og styre» tab, fill in «Fastsettelsesdato (generalforsamling)» under «Fastsettelse, revisjon og protokoller», and click «Lagre utkast og noter» |
| «Oppgi fullt navn på representant» | Confirming representative name is blank | Enter «Bekreftende representant (fullt navn)» and click «Lagre utkast og noter» |
| «Regnskapet er endret siden klargjøring» | Vouchers or notes were modified after preparing the Altinn instance | Click «Klargjør og lås i Altinn (systembruker)» or «Klargjør i Altinn (ID-porten)» again to create a fresh instance |
| Systembruker not authorized / 403 from Altinn | The Altinn system user lacks the «Årsregnskap» access package or is not approved yet | Open «Innstillinger for selskapet» → «Tilkoblinger» (`/organisasjon/#altinn`) and verify «Altinn-tilkobling (systembruker)», or submit directly with «Send og signer med ID-porten» |

## Good to know

- If the company is an **ENK** (enkeltpersonforetak), it normally does **not** file årsregnskap (RR-0002) with Regnskapsregisteret unless it crosses the statutory regnskapsplikt thresholds (assets over 20 MNOK or more than 20 full-time equivalents). Most ENKs only file «Skattemelding».

## Related

- [Prepare and file annual accounts (årsregnskap)](https://myntos.no/llms/help/annual-accounts/prepare-and-file-annual-accounts.md)
- [Set up an Altinn system user](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md)
- [Close a financial year](https://myntos.no/llms/help/opening-balance-and-year-end/close-a-financial-year.md)
