---
title: Fix RF-1086 validation errors before filing
description: How a person interprets and resolves red blocking errors and yellow warnings on /aksjonaer/ before submitting Aksjonærregisteroppgaven (RF-1086) to Skatteetaten. Use when someone asks why RF-1086 cannot be sent or how to fix validation errors on /aksjonaer/.
pages: /aksjonaer/ /organisasjon/
skill: myntos-aksjonaer
---

# Fix RF-1086 validation errors before filing

Before Myntos lets you press «Send inn aksjonærregisteroppgaven», it runs
built-in checks against Skatteetaten's RF-1086 rules and compares closing share
capital against account `2000` in your ledger. Red errors block submission;
yellow warnings let you file after verifying the reason.

## They might ask

- «Hvorfor kan jeg ikke sende inn aksjonærregisteroppgaven?»
- «Hvordan retter jeg røde feilmeldinger på /aksjonaer/?»
- «Hva betyr avviket mot konto 2000 i aksjonærregisteroppgaven?»
- «Skatteetaten avviste RF-1086, hva gjør jeg?»
- "How do I fix RF-1086 validation errors in Myntos?"

## Before they start

- Open `https://myntos.no/aksjonaer/` and select the income year with `‹` and
  `›`.
- You need «Medlem», «Regnskapsfører», «Administrator», or «Eier» access to edit share classes,
  shareholders, or events.

## Steps

1. Read every red item under «Må rettes før innsending av RF-1086» at the top
   of `/aksjonaer/`. Work through them one by one:
   - **No shareholders with shares in the class:** If the shareholder is already
     listed under «Aksjeeierbok» with `0` shares (for example before recording
     incorporation or after deleting a «Stiftelse» event), click «Forhåndsutfyll
     stiftelse» or add the event under «Hendelser i året», or edit the
     shareholder to fill in opening shares. If no shareholders are listed yet,
     click «Legg til aksjonær» under «Aksjeeierbok».
   - **Missing personal or company ID:** Open the shareholder under
     «Aksjeeierbok» and fill in the 11-digit fødselsnummer / D-nummer (for
     «Norsk person»), 9-digit «Organisasjonsnummer (9 siffer)» (for «Norsk
     selskap (AS mv.)»), or «Landkode (ISO-2)» and optional «Utenlandsk ID» (for
     «Utenlandsk aksjonær»).
   - **Share count mismatch (01.01 or 31.12):** Compare the sum of shares held
     by all shareholders in «Aksjeeierbok» against «Aksjer 01.01 → 31.12» under
     «Aksjeklasser og inngående kapital». Correct opening holdings or the event
     lines under «Hendelser i året» so both totals match exactly.
   - **Share capital arithmetic mismatch:** Verify that `antall aksjer ×
     pålydende` equals «Aksjekapital 31.12» for every share class.
   - **Missing contact details:** Under «Kontroll og innsending til
     Skatteetaten», expand «Endre kontaktopplysninger» and fill in
     «Kontakt-e-post til Skatteetaten» and «Kontaktperson (navn)».
2. Review any yellow note under «Merknader til kontroll» (most commonly a
   difference between «Aksjekapital 31.12» and «Konto 2000 (31.12)» in the top
   summary bar):
   - If the ledger is missing the founding capital or a capital increase, book
     it on account `2000` (via «Inngående balanse» or «Manuelt bilag»).
   - If the ledger is right and the share class was typed wrong, edit the share
     class or event on `/aksjonaer/`.
3. If Skatteetaten rejected a submission («Feilet under innsending» under
   «Innsendinger for året»), read «Feilmelding» on that row, fix the reported
   field, optionally inspect «Last ned hovedskjema (RF-1086 XML)», and submit
   again.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Rett feilene som står øverst på siden. Deretter kan aksjonærregisteroppgaven sendes inn.» | One or more red blocking findings remain | Fix every red item at the top of `/aksjonaer/`; the submit button unlocks automatically once zero red items remain |
| «For å sende aksjonærregisteroppgaven direkte til Skatteetaten må selskapet ha en godkjent Altinn-systembruker.» | Altinn 3 system user is missing or unapproved | Click «Sett opp Altinn-systembruker →», approve in Altinn, and return to `/aksjonaer/` |
| Foreign shareholder rejected by Skatteetaten | Missing ISO-2 country code or incomplete address/name | Edit the shareholder and fill in «Landkode (ISO-2)», full legal name, and address details |

## Good to know

- You can always expand «Forhåndsvis eller last ned XML (RF-1086)» under
  «Kontroll og innsending til Skatteetaten» to download «Last ned hovedskjema
  (RF-1086 XML)» or any shareholder's underskjema XML before clicking «Send inn
  aksjonærregisteroppgaven».
- If you discover an error after a filing is already marked «Bekreftet mottatt
  av Skatteetaten», correct the register and send a new complete RF-1086 for the
  same year; Skatteetaten replaces the earlier submission.

## Related

- [File the shareholder register statement (RF-1086)](https://myntos.no/llms/help/shareholders/file-the-shareholder-register-statement.md)
- [Keep the shareholder register (aksjeeierbok)](https://myntos.no/llms/help/shareholders/keep-the-shareholder-register.md)
- [Record share transfers and capital changes in the shareholder register](https://myntos.no/llms/help/shareholders/record-share-transfers-and-capital-changes.md)
- An agent with a key can inspect RF-1086 validation checks through the API:
  [myntos-aksjonaer](https://myntos.no/llms/skills/myntos-aksjonaer.md)
