---
title: Set up an Altinn system user (systembruker)
description: How a company owner or administrator creates, narrows, updates, and approves an Altinn 3 systembruker in Myntos so Myntos can file Aksjonærregisteroppgaven (RF-1086) and call machine-to-machine Skatteetaten APIs for that single company, while automatically confirming the company without an ID-porten token. Use when someone asks how to connect Altinn systembruker, limit access to RF-1086 only, change systembruker services, or confirm a company via systembruker.
pages: /organisasjon/ /aksjonaer/
skill: myntos-aksjonaer
---

# Set up an Altinn system user (systembruker)

An **Altinn 3 systembruker** is a one-time authorization a company grants
directly in Altinn (`am.ui.altinn.no`) for **that single company only** so
Myntos can talk to machine-to-machine government APIs (Skatteetaten,
Regnskapsregisteret, Tolletaten, and NAV, such as Aksjonærregisteroppgaven
RF-1086, A-melding, customs declarations, and NAV Inntektsmelding/Sykmelding).
You do **not** need a prior ID-porten company confirmation before setting one
up: approving the systembruker in Altinn automatically confirms the company in
Myntos as well, without Myntos ever holding an ID-porten token. Once approved,
you do not need to repeat the setup each year.

## They might ask

- «Hvordan setter jeg opp Altinn-systembruker i Myntos?»
- «Hvorfor må jeg godkjenne Myntos i Altinn før jeg sender aksjonærregisteroppgaven?»
- «Kan jeg begrense Altinn-systembruker til kun aksjonærregisteroppgaven (RF-1086)?»
- «Hvordan legger jeg til NAV-inntektsmelding, sykmelding eller Tolletaten (TVINN) på Altinn-systembrukeren?»
- «Hvordan endrer jeg tilganger på en godkjent systembruker i Myntos?»
- «Kan jeg bekrefte selskapet uten å logge inn med ID-porten i Myntos?»
- "How do I connect an Altinn 3 system user in Myntos?"

## Before they start

- They need the role «Eier» or «Administrator» in Myntos.
- The person who approves the request in Altinn must have access-management
  authority for the company in Altinn (typically daglig leder, styrets leder,
  or someone with tilgangsstyring / hovedadministrator in Altinn).
- No prior ID-porten confirmation in Myntos is required: approving the
  systembruker in Altinn confirms the company automatically.

## Steps

### Create and approve a system user

1. Open «Innstillinger for selskapet» (click the company's name at the top right
   → «Innstillinger for selskapet», or open
   `https://myntos.no/organisasjon/#altinn`) and scroll to «Altinn-tilkobling
   (systembruker)». If the company is still unconfirmed, they can also click
   «Bekreft via Altinn-systembruker →» under ownership confirmation on
   `/organisasjon/#selskap` to jump straight there.
2. **Recommended 1-click path:** Click «Opprett systembruker i Altinn». Myntos
   creates a request for the recommended set of services for that single
   company's organisasjonsnummer and displays «Godkjenn i Altinn ↗».
   - **Optional narrow service selection (collapsed by default):** If they want
     to restrict access to specific services instead of all recommended ones,
     expand «Avansert: velg hvilke tjenester som skal inkluderes» before
     clicking «Opprett systembruker i Altinn». They can pick the preset «Kun
     aksjonærregisteroppgaven (RF-1086)» or «Alle anbefalte», or tick and
     untick individual service checkboxes, then click «Opprett systembruker i
     Altinn».
   - If the company is not yet confirmed and another Myntos account has already
     confirmed the same organisasjonsnummer, Myntos warns them and asks for
     explicit confirmation before creating the request.
3. Click «Godkjenn i Altinn ↗». This opens Altinn's own approval page
   (`am.ui.altinn.no`) in a new tab, where the company's representative signs
   in and approves Myntos for that single company and the chosen services. In
   the Myntos tab, «Sjekk status i Altinn» highlights as the next step.
4. Return to Myntos on `/organisasjon/#altinn`. Myntos automatically checks
   Altinn when you return to the tab (or when Altinn redirects you back). If it
   has not updated yet, click «Sjekk status i Altinn» once approval is done; if
   still unapproved, the emphasis returns to «Godkjenn i Altinn ↗» with a short
   notice.
5. When Altinn confirms approval, Myntos verifies that the organisasjonsnummer
   approved in Altinn matches the company in Myntos, changes the badge to
   «Godkjent», **automatically marks the company as «Bekreftet»** if it was
   still «Ubekreftet», and shows «Til aksjonærregisteroppgaven →» and «Til
   årsregnskapet →».

### Change services on an already approved system user

If a company already has an approved system user and wants to add or remove
services later (for example, switching between «Kun aksjonærregisteroppgaven
(RF-1086)» and «Alle anbefalte», or enabling Tolletaten and NAV services):

1. Open `/organisasjon/#altinn` and expand the collapsed section «Avansert:
   endre tilganger for systembruker».
2. Choose «Kun aksjonærregisteroppgaven (RF-1086)», «Alle anbefalte», or tick
   the exact services needed. Optional services available under the checkboxes
   include Tolletaten («Deklarasjonsoversikt fra Tolletaten (TVINN)») and NAV
   («Inntektsmelding for sykepenger (NAV)», «Sykmelding til arbeidsgiver (NAV)»,
   «Inntektsmelding for foreldrepenger og svangerskapspenger (NAV)», and
   «Inntektsmelding for pleie-, opplærings- og omsorgspenger (NAV)»).
3. Click «Opprett ny forespørsel med valgte tjenester», then open «Godkjenn i
   Altinn ↗», approve the updated request in Altinn, and return to Myntos (or
   click «Sjekk status i Altinn»).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Bare eiere og administratorer kan opprette eller oppdatere systembruker i Altinn.» | The signed-in user is a «Medlem» or «Leser» | Ask an «Eier» or «Administrator» on the company to create or update the request |
| «Ikke godkjent i Altinn ennå. Åpne «Godkjenn i Altinn» for å fullføre godkjenningen.» or «Ikke oppdatert i Altinn ennå. Trykk «Sjekk status i Altinn» når du har godkjent, eller åpne lenken på nytt.» | The approval step on Altinn's page was not finished yet, or Altinn has not recorded it yet | Open «Godkjenn i Altinn ↗» again, finish signing in and approving in Altinn, then return to Myntos or click «Sjekk status i Altinn» |
| A confirmation warning that the company is already registered and confirmed in another Myntos account (`company_already_claimed`) | The company is still unconfirmed here and another Myntos account has already confirmed the same organisasjonsnummer | Cancel and ask the owner of the other books for an invitation, or confirm explicitly if both sets of books are intentional |
| A rate-limit message (HTTP 429) saying too many systembruker requests were created recently | Creating systembruker requests is rate-limited per rolling hour per user and per company | Wait before creating another request. If a «Godkjenn i Altinn ↗» link is already shown, open that existing link instead of creating a new one |
| An error saying the organisasjonsnummer approved in Altinn does not match the company in Myntos | Altinn's approved `partyOrgNo` disagrees with the company's `orgnr` in Myntos | Check the company's organisasjonsnummer under «Selskapet» on `/organisasjon/#selskap` (while still unconfirmed) and approve a request for the matching company in Altinn |
| «Altinn-systembruker er ikke satt opp i denne installasjonen ennå.» | Self-hosted or test deployment without Maskinporten / Altinn vendor configuration | Configure Maskinporten and Altinn system register settings, or contact the operator |

## Good to know

- Approving a systembruker grants Myntos access **only for that single company
  and only for the chosen services**, with zero ID-porten token held by Myntos.
- Because Altinn verifies authority for that exact organisasjonsnummer,
  approving the systembruker automatically confirms the company in Myntos
  (removing «Ubekreftet» and locking the organisasjonsnummer).
- Aksjonærregisteroppgaven (RF-1086) requires no ID-porten login in Myntos at
  all. Users who only want RF-1086 can expand «Avansert: velg hvilke tjenester
  som skal inkluderes» and pick «Kun aksjonærregisteroppgaven (RF-1086)».
- An AI agent with an API key can read whether the system user is approved and
  which resources it covers, but can never create or refresh the system user
  request. Granting Myntos access in Altinn is always the company
  administrator's own act.

## Related

- [File the shareholder register statement](https://myntos.no/llms/help/shareholders/file-the-shareholder-register-statement.md)
- [Keep the shareholder register](https://myntos.no/llms/help/shareholders/keep-the-shareholder-register.md)
- [Generate and export a NAV Inntektsmelding](https://myntos.no/llms/help/payroll/generate-nav-inntektsmelding.md)
- [Confirm the company (ID-porten or Altinn system user)](https://myntos.no/llms/help/company-and-access/confirm-the-company.md)
