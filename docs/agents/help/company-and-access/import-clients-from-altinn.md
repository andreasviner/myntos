---
title: Import clients from Altinn
description: How an accountant or auditor fetches client organisations delegated to them in Altinn 3 (altinn:clientdelegations/myclients.read) from Klientoversikt (/klienter/) and sets up missing clients in Myntos. Use when someone asks how to pull their Altinn client list into Myntos.
pages: /klienter/ /nytt-selskap/
skill: myntos-selskap
---

# Import clients from Altinn

From «Klientoversikt», accountants and auditors can fetch the list of client
organisations delegated to them in Altinn 3 (klientdelegering) using ID-porten.
Myntos marks which clients you already have access to in Myntos and offers a
one-click «Opprett i Myntos» link for the rest, pre-filling the organisation
number and name on `/nytt-selskap/`.

## They might ask

- «Hvordan henter jeg klientene mine fra Altinn inn i Myntos?»
- «Støtter Myntos klientdelegering fra Altinn 3?»
- «Hvorfor ser jeg ikke klientlisten fra Altinn?»
- "How do I import my delegated clients from Altinn?"

## Before they start

- You need a personal ID-porten login (BankID, Buypass or Commfides).
- The Myntos deployment's ID-porten client must have the
  `altinn:clientdelegations/myclients.read` scope enabled.
- Creating books for a new client requires account permission to add companies
  («Legg til selskap»).

## Steps

1. Open «Klientoversikt» (`https://myntos.no/klienter/`) from the company menu.
2. Scroll to the «Hent klienter fra Altinn» card.
3. If you are not currently logged in with ID-porten, press «Logg inn med
   ID-porten» and complete the login. You are returned straight to
   «Klientoversikt» and Myntos fetches your delegated clients automatically.
4. If you already have an active ID-porten login, press «Hent klienter fra
   Altinn».
5. For any client marked «Allerede i Myntos», click «Åpne» to switch straight
   into its books. For any client marked «Ikke i Myntos ennå», click «Opprett i
   Myntos» to open `/nytt-selskap/` with the organisation number pre-filled and
   complete the setup.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Innlogging med ID-porten er ikke slått på i denne Myntos-installasjonen, så klientlisten fra Altinn kan ikke hentes her.» | ID-porten is not configured on this server | Set up companies manually under «Legg til selskap» (`/nytt-selskap/`) |
| «ID-porten-innloggingen er utløpt eller mangler. Logg inn med ID-porten for å hente klienter.» | The short-lived ID-porten authorization has expired | Press «Logg inn med ID-porten» to authenticate again |
| A message mentioning `altinn:clientdelegations/myclients.read` | The deployment's ID-porten client does not yet hold the client delegations scope, or the token was issued before it was added | Press «Logg inn med ID-porten på nytt», or ask the administrator to enable `altinn:clientdelegations/myclients.read` on the ID-porten client |
| «Altinn returnerte ingen delegerte klientorganisasjoner for innloggingen din.» | Altinn has no active organisation client delegations for the signed-in person | Check client delegations in Altinn, or use «Selskapene dine i Altinn» on `/nytt-selskap/` for direct roles |

## Good to know

- **Does not spend your ID-porten login.** Listing clients is read-only and
  leaves your active ID-porten login usable for confirming companies or filing
  without a second BankID prompt.
- **Privacy and isolation.** Personal clients without a 9-digit organisation
  number are dropped automatically so fødselsnummer never leaves the server.
  «Allerede i Myntos» is matched only against your own active company
  memberships, never against other users' books.

## Related

- [See all clients in one view](https://myntos.no/llms/help/company-and-access/see-all-clients-in-one-view.md)
- [Add another company](https://myntos.no/llms/help/company-and-access/add-another-company.md)
- [Confirm the company with ID-porten](https://myntos.no/llms/help/company-and-access/confirm-the-company.md)
