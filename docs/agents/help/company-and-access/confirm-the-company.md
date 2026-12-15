---
title: Confirm the company (ID-porten or Altinn system user)
description: How an administrator confirms through a narrowly scoped ID-porten login or by approving an Altinn 3 systembruker that a company in Myntos really is theirs, which removes the «Ubekreftet» mark and the yellow warning. Use when someone asks what «Ubekreftet» or «Selskapet ditt er ikke bekreftet hos oss» means, how to confirm a company, what scopes ID-porten asks for, or how to confirm via Altinn systembruker without an ID-porten token.
pages: /organisasjon/
skill: myntos-selskap
---

# Confirm the company (ID-porten or Altinn system user)

Anyone can type nine digits into Myntos, so a new set of books starts out
unconfirmed («Ubekreftet»). Confirming proves through Altinn that the person
may act for that organisasjonsnummer, and can be done in **two ways**:

1. **Via ID-porten (narrow scope):** Myntos starts a purpose-scoped ID-porten
   login that asks only for your identity and Altinn's list of companies you
   may act for (`authorizedparties`). It does **not** ask for access to your
   Altinn inbox, archive, signing, or tax filing.
2. **Via Altinn 3 systembruker (no ID-porten token in Myntos):** Approve a
   systembruker directly in Altinn (`am.ui.altinn.no`) scoped to that single
   company and only the services you choose (for example, RF-1086 alone). When
   Myntos verifies Altinn's approval for that organisasjonsnummer, the company
   is confirmed automatically with zero ID-porten token held by Myntos.

The books work the same either way before confirmation: payments, invoices and
everything else can be done first. What confirmation settles is whose company
this is (and it is required before things like Peppol e-invoicing
registration).

## They might ask

- «Hva betyr "Ubekreftet" ved selskapet mitt i Myntos?»
- «Hvordan bekrefter jeg selskapet?»
- «Hvordan blir jeg kvitt det gule varselet om at selskapet ikke er bekreftet?»
- «Hvilke tilganger ber Myntos om i ID-porten når jeg bekrefter selskapet?»
- «Kan jeg bekrefte selskapet med Altinn-systembruker uten ID-porten-token i Myntos?»
- "What does 'Ubekreftet' mean in Myntos?"

## Before they start

- The role «Administrator» or «Eier» in this company. Others are told «Be en
  administrator for dette regnskapet om å gjøre det.»
- The person must have rights for the company in Altinn: typically the daglig
  leder, the chair of the board, the owner of a sole proprietorship, or
  someone they have given rights / tilgangsstyring to in Altinn.
- BankID, Buypass or Commfides. MinID is not enough.

## Steps

### Option 1: Confirm with ID-porten

1. Open the company page: click the company's name at the top right and
   choose «Innstillinger for selskapet» (`https://myntos.no/organisasjon/`).
   The small dot next to the company's name at the top, and the word
   «ubekreftet» next to the name on the overview, lead there too.
2. At the top of the page, in the yellow box «Selskapet ditt er ikke bekreftet
   hos oss», press «Bekreft selskapet».
3. If they do not already have an active confirmation login in ID-porten,
   Myntos sends them to ID-porten. They log in with BankID (or Buypass or
   Commfides). This login asks only for identity and Altinn's authorized
   parties list (`authorizedparties`), never inbox, archive, or filing scopes.
4. Back in Myntos, the confirmation continues by itself: the box says «Spør
   Altinn om rollen din …».
5. If somebody else has already confirmed the same company in their own
   Myntos, a window opens first: «Selskapet er allerede registrert», «… er
   allerede registrert og bekreftet i et annet regnskap i Myntos. Er du sikker
   på at du vil fortsette?». «Ja» confirms these books too; «Avbryt» leaves
   them unconfirmed, and nothing else changes. See Good to know before
   pressing «Ja».
6. When it works, the yellow box disappears, the card says «Eierskapet for …
   er bekreftet i Altinn.», and the mark beside the heading «Selskapet» says
   «Bekreftet».

The same can be done further down, in the «Selskapet» card below the bank
accounts: «Logg inn med ID-porten», and then «Bekreft eierskap i Altinn».

### Option 2: Confirm via Altinn 3 systembruker

Use this if they want to confirm only this single company (and optionally
restrict services to, say, RF-1086 alone) without Myntos holding any ID-porten
token:

1. Open «Innstillinger for selskapet» (`https://myntos.no/organisasjon/#selskap`)
   and under ownership confirmation click «Bekreft via Altinn-systembruker →»
   (or go directly to `https://myntos.no/organisasjon/#altinn`).
2. To restrict the systembruker to specific services, expand «Avansert: velg
   hvilke tjenester som skal inkluderes» and pick «Kun aksjonærregisteroppgaven
   (RF-1086)», «Alle anbefalte», or individual checkboxes.
3. Click «Opprett systembruker i Altinn», then «Godkjenn i Altinn ↗», approve
   the request for that single company on Altinn's page (`am.ui.altinn.no`),
   and return to Myntos (or press «Sjekk status i Altinn»).
4. When Altinn reports the systembruker as approved for the matching
   organisasjonsnummer, Myntos automatically marks the company as «Bekreftet»
   and removes the yellow banner. Full steps:
   [Set up an Altinn system user (systembruker)](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Altinn viser ikke at du kan opptre for dette selskapet. Rettighetene tildeles i Altinn av den som er registrert for selskapet.» | Altinn does not list this person for this organisation number | Ask whoever is registered for the company (daglig leder, chair) to give them rights in Altinn, or to confirm the company themselves. Also check the organisation number is right |
| The window «Selskapet er allerede registrert» | Someone else has already confirmed the same company in their own Myntos. Myntos does not say who | «Ja» confirms these books as well. Often better: «Avbryt», and ask whoever keeps the other books for an invitation. An accountant keeping their own copy can also just leave these unconfirmed |
| «Innloggingen ga ikke høyt nok sikkerhetsnivå. Logg inn med BankID, Buypass eller Commfides i stedet for MinID.» | They logged in with MinID | Press the button again and choose BankID |
| «Innloggingen ble avbrutt.» | The ID-porten login was cancelled | Press the button again |
| «Innloggingen kunne ikke starte. Det er en feil hos oss, ikke hos deg. Vi har fått beskjed.» | A fault on Myntos's side | Nothing for them to do; try again later |
| «innloggingen i ID-porten må gjøres på nytt» | The ID-porten login ran out | Press the button again and log in again |
| No button, and «Be en administrator for dette regnskapet om å gjøre det.» | Their role is «Leser» or «Medlem» | Ask an «Administrator» or «Eier» |

## Good to know

- **Least privilege on ID-porten:** confirming via ID-porten requests only
  identity and Altinn's authorized-parties list (`authorizedparties`), never
  inbox, archive, signing, or tax-filing scopes. Myntos stores no ID-porten
  refresh token; the short-lived access token expires automatically per
  ID-porten's lifetime and is pruned daily.
- **Zero ID-porten token via systembruker:** confirming via Altinn 3
  systembruker scopes access to that single company and chosen services with
  zero ID-porten token in Myntos. If they later also want the board list to
  mark their personal account as «Har tilgang», they can link their identity
  separately with «Koble til ID-porten» (which asks for identity only and zero
  Altinn scopes):
  [Link your ID-porten login](https://myntos.no/llms/help/company-and-access/link-your-id-porten-login.md).
- Once confirmed, the organisation number can no longer be changed:
  [Correct the organisation number](https://myntos.no/llms/help/company-and-access/correct-the-organisation-number.md).
- More than one set of books can be confirmed for the same company, but only
  after the warning above has asked. Both can then send the MVA-melding and
  the skattemelding for the company, and Skatteetaten treats a later filing
  as a correction of the earlier one, so the people keeping the two sets
  should know about each other.
- Confirming via ID-porten also fetches the company's details from
  Enhetsregisteret again and links the person's identity for the board list.
- An AI agent with a key cannot confirm the company: confirmation requires the
  person's own ID-porten login or their own approval of an Altinn 3
  systembruker in Altinn.

## Related

- [Set up an Altinn system user (systembruker)](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md)
- [Link your ID-porten login](https://myntos.no/llms/help/company-and-access/link-your-id-porten-login.md)
- [See what is registered about the company](https://myntos.no/llms/help/company-and-access/see-company-details.md)
- An agent with a key can read whether the company is confirmed (`verified`),
  but not confirm it: [myntos-selskap](https://myntos.no/llms/skills/myntos-selskap.md)
