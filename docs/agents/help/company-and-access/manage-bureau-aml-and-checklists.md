---
title: Manage bureau AML/KYC, engagement letters, quality checklists and 2FA policy
description: How accountants and company administrators use Byrå, hvitvasking og kvalitetskontroll (/byraa/) in Myntos to record AML/KYC checks, create GRFS oppdragsavtaler with A4 PDF download, run period/year-end quality checklists, add voucher review comments, and configure mandatory 2FA policy. Use when someone asks about hvitvaskingskontroll, oppdragsavtale, kvalitetskontroll-sjekklister, bilagskommentarer, or mandatory 2FA for a company.
pages: /byraa/
skill: myntos-byraa
---

# Manage bureau AML/KYC, engagement letters, quality checklists and 2FA policy

«Byrå, hvitvasking og kvalitetskontroll» (`https://myntos.no/byraa/`) collects
the Norwegian accounting-firm compliance workspace for the active company in one
place:

1. **Hvitvaskingskontroll (AML / KYC)** under hvitvaskingsloven §§ 9–18.
2. **Oppdragsavtale (GRFS)** with instant A4 PDF download.
3. **Kvalitetskontroll og sjekklister** with 1-click Norwegian starter templates.
4. **Bilagskommentarer** attached to posted ledger vouchers without altering the
   immutable general ledger.
5. **Pålagt tofaktorautentisering (2FA-policy)** for the company's members.

## They might ask

- «Hvordan registrerer jeg hvitvaskingskontroll (AML/KYC) og reelle rettighetshavere i Myntos?»
- «Hvordan lager jeg en GRFS-oppdragsavtale og laster den ned som PDF?»
- «Hvor finner jeg kvalitetskontroll-sjekklister for mva, lønn, månedsavslutning og årsoppgjør?»
- «Hvordan legger jeg inn en kommentar på et bokført bilag og markerer den som avklart?»
- «Kan jeg kreve at regnskapsfører, revisor eller alle medlemmer bruker tofaktorautentisering (2FA)?»

## Before they start

- Open `https://myntos.no/byraa/` for the active client company.
- Reading all sections requires at least «Leser» or «Revisor» (`ledger:read`).
- Creating or updating AML/KYC checks, engagement letters, checklists, and
  voucher comments requires «Medlem», «Regnskapsfører», «Administrator», or «Eier» (`ledger:write`).
- Changing «Pålagt tofaktorautentisering (2FA-policy)» requires «Administrator»
  or «Eier» (`organization:manage`) in a browser session.

## Steps: Hvitvaskingskontroll (AML / KYC)

1. Under «Hvitvaskingskontroll (AML / KYC)», select «Risikonivå» («Lav risiko»,
   «Middels risiko», or «Høy risiko») and optionally set «Neste planlagte
   gjennomgang». Leaving the date blank applies the default review cycle (3, 2,
   or 1 year).
2. Tick each completed due-diligence check: «Identitetskontroll og legitimasjon
   er bekreftet», «Reelle rettighetshavere er identifisert og bekreftet»,
   «PEP-kontroll (politisk eksponert person) er gjennomført», optional
   «PEP-treff registrert», and «Sanksjonslistekontroll er gjennomført».
3. Fill in «Formål med kundeforholdet», «Reelle rettighetshavere (eierandel og
   kontroll)», and «Risikovurdering og begrunnelse».
4. Press «Lagre hvitvaskingskontroll». The status badge updates automatically
   («Ikke gjennomført», «Ufullstendig», «Utløpt – krever ny kontroll»,
   «Forhøyet risiko / PEP», or «Godkjent og oppdatert»).

## Steps: Oppdragsavtale (GRFS) and PDF

1. Scroll to «Oppdragsavtale (GRFS)» and fill in «Regnskapsforetak», «Org.nr.
   regnskapsforetak (9 siffer)», «Oppdragsansvarlig regnskapsfører», and
   «Signatar hos klient».
2. Under «Oppdragets omfang», tick the included services (bokføring, mva, lønn,
   årsoppgjør, rådgivning), enter optional «Fast månedspris eks. mva. (kr)» and
   «Timepris tilleggsarbeid eks. mva. (kr)», set «Gjelder fra» and «Status».
3. Press «Opprett oppdragsavtale».
4. Under «Lagrede oppdragsavtaler», press «Last ned PDF (A4)» to download the
   GRFS-compliant engagement letter, or «Marker som signert» once signed.

## Steps: Kvalitetskontroll og sjekklister

1. Scroll to «Kvalitetskontroll og sjekklister».
2. Use the «Hurtigstart fra mal» buttons («+ Mva-kontroll», «+ Lønnskontroll»,
   «+ Månedsavslutning», «+ Årsoppgjør (GRFS)») or fill in «Type sjekkliste»,
   «Periode», optional «Frist» and «Tittel», and press «Opprett sjekkliste».
3. Tick off each control step as it is verified. When every step is ticked, the
   checklist badge automatically switches from «Åpen» to «Ferdig».
4. Add custom steps using «Legg til nytt kontrollpunkt …» and «Legg til».

## Steps: Bilagskommentarer

1. Scroll to «Bilagskommentarer».
2. Pick a posted voucher under «Velg bokført bilag», type the note or client
   question in «Kommentar eller spørsmål til klient», and press «Legg til
   bilagskommentar».
3. Tick «Vis bare uavklarte» to focus on open questions, and press «Marker som
   avklart» (or «Gjenåpne») once the issue is resolved.

## Steps: Pålagt tofaktorautentisering (2FA-policy)

1. Scroll to «Pålagt tofaktorautentisering (2FA-policy)».
2. Inspect the compliance summary showing how many required members currently
   have 2FA (TOTP app, WebAuthn passkey, or BankID).
3. As Administrator or Owner, tick «Krev 2FA for regnskapsfører, revisor,
   administrator og eier» and/or «Krev 2FA for alle medlemmer i selskapet», then
   press «Lagre 2FA-policy».

## Good to know

- **Strict company isolation:** Every AML record, engagement letter, checklist,
  voucher comment, and 2FA policy belongs strictly to one company.
- **Passkeys satisfy 2FA:** Members can satisfy a company's 2FA policy with a
  TOTP authenticator app, a WebAuthn passkey (`/konto/#passnokler`), or BankID.

## Related

- [See all clients in one view](https://myntos.no/llms/help/company-and-access/see-all-clients-in-one-view.md)
- [Manage passkeys (WebAuthn / Face ID / Touch ID)](https://myntos.no/llms/help/your-account/manage-passkeys.md)
- [Turn on two-factor authentication](https://myntos.no/llms/help/your-account/turn-on-two-factor-authentication.md)
