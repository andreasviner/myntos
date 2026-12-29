---
title: Set up the books for your company
description: How a person sets up a company's books in Myntos on the Sett opp regnskapet page, by picking the company from Altinn or typing its organisasjonsnummer, choosing the first financial year and adding a bank account number. Use when someone asks how to start using Myntos for their company, how to add a company, or what the first financial year means.
pages: /nytt-selskap/
---

# Set up the books for your company

The company already exists in Enhetsregisteret; what Myntos sets up is its
books: a chart of accounts, VAT codes and the first financial year, ready to
post in at once. The page asks three things in three steps: which company,
from which year, and which bank account invoices are paid to. The person who
sets the books up becomes their owner («Eier»). An accountant sets up each
client the same way, and each company's books are separate.

## They might ask

- «Hvordan kommer jeg i gang med Myntos for firmaet mitt?»
- «Hvordan legger jeg til et selskap?»
- «Hva betyr "Første regnskapsår i Myntos"?»
- "How do I add my company to Myntos?"

## Before they start

- They need a Myntos account and must be signed in:
  [Create a Myntos account](https://myntos.no/llms/help/getting-started/create-an-account.md).
- The company's organisasjonsnummer, or a BankID (or Buypass or Commfides)
  to fetch their companies from Altinn instead.
- The company's bank account number, if it will send invoices (it can be
  added later).
- If the company kept books in another program until now, read
  [Move your books to Myntos](https://myntos.no/llms/help/getting-started/move-your-books-to-myntos.md)
  first. The choice of first year depends on it.

## Steps

1. Open the page:
   - right after creating a new account, Myntos sends you here automatically;
   - with no books yet on the front page, «Ingen regnskap ennå» offers «Sett
     opp selskap», «Fakturer som privatperson (uten org.nr.)», and «Prøv med et
     testforetak»;
   - otherwise, open the company menu at the top right (the button with the
     company's name) and press «Legg til selskap»;
   - or go to `https://myntos.no/nytt-selskap/`.

   The page is headed «Sett opp regnskapet», with the steps «1 Selskap eller
   privatperson», «2 Regnskapet», «3 Ferdig» (or two steps for «Testforetak»).

2. **Step 1, «Selskapet».** First choose «Type regnskap»: «Selskap (med org.nr.)»
   for a Norwegian business, «Privatperson (uten org.nr.)» for a private
   individual without an organisation number (for example invoicing annual ground
   leases / grunnleie, festeavgift, private rent, or occasional non-commercial
   billing without VAT), or «Testforetak» for a practice test company
   (`https://myntos.no/nytt-selskap/?modus=test`).
   - **Test company («Testforetak»)**: creates an isolated practice set of books
     with an auto-generated Norwegian example name (press «Nytt forslag» for
     another suggestion, or type your own), `AS` or `ENK`, VAT toggle (default
     on), full NS 4102 chart of accounts, VAT codes, a synthetic bank
     account (`1234.56.78903`), and the optional «Fyll inn eksempeltall
     (kunder, bilag og fakturautkast)» checkbox (checked by default to
     pre-fill sample customers, a supplier, products, vouchers, and editable
     invoice drafts; uncheck to start completely blank). Press «Opprett
     testforetak» to create it in one step. Issued invoices get no statutory
     invoice number (marked `TESTFAKTURA` / `TEST INVOICE` with watermark),
     all external sends and government filings (Altinn, Skatteetaten, EHF,
     email, share links, live PSD2 bank sync, webhooks, invitations) are
     disabled, and the test company can be deleted immediately at any time with
     no five-year retention lock (up to 3 test companies per account).
   - **Private individual («Privatperson (uten org.nr.)»)**: fill in «Fullt navn»
     and «Gateadresse» (plus optional «Postnummer» and «Poststed») and press
     «Neste». VAT, Foretaksregisteret, EHF/Peppol, and government filings are
     turned off automatically, and a 9-digit organisation number can be added
     later under «Innstillinger for selskapet» if they register a business.
     No fødselsnummer (personnummer) is asked for or needed: name and address
     identify the seller on the invoice.
   - **From Altinn** (for «Selskap (med org.nr.)»), when the card «Selskapene dine i Altinn» is shown:
     press «Hent selskapene mine» and log in with ID-porten. Back on the page,
     the card lists the companies they have rights for in Altinn (including
     deleted ones marked «Slettet»). Press one, and the page moves straight to
     step 2. A company marked «Allerede satt opp» is already in their Myntos
     and offers «Åpne» to switch straight into its books and «Innstillinger» to
     manage or delete it (and if they only have access through another account,
     «Allerede tilgang» offers both «Åpne» and «Sett opp eget»). One marked
     «Registrert av en annen» has books somebody else has set up and
     confirmed: pressing it opens the window «Selskapet er allerede
     registrert», which asks «Er du sikker på at du vil fortsette?». «Ja»
     picks it like any other (and confirms it in step 3); «Avbryt» goes back
     to the list (see the table below).
   - **By number**, under «Skriv inn organisasjonsnummeret» (or «Eller skriv
     inn organisasjonsnummeret selv» when the Altinn list is shown): type the
     nine digits in «Organisasjonsnummer». «Navn på selskapet» fills in from
     Enhetsregisteret, and the line under the number says what the register
     knows, for example the company form, the town, and «ikke
     mva-registrert», «registrert konkurs» or «under avvikling» where that is
     true. A company the register has deleted shows «slettet fra
     Enhetsregisteret …»: its books can still be set up, to file the last
     skattemelding (see Good to know). Press «Neste».

3. **Step 2, «Regnskapet».** A card at the top shows the company they chose,
   with «Bytt selskap» to go back. Under «Litt om regnskapet»:
   - «Første regnskapsår i Myntos»: filled in with this year. The hint reads:
     «Velg første år du skal føre i Myntos (for eksempel i fjor hvis fjoråret
     ikke er avsluttet). Kan endres senere under Innstillinger for selskapet →
     Selskapet.» If they pick the wrong year, an administrator can adjust it
     later:
     [Change the first financial year](https://myntos.no/llms/help/company-and-access/change-first-financial-year.md).
   - «Kontonummer (valgfritt)»: the account customers pay invoices to, eleven
     digits. No invoice can be issued until one is there. Further accounts
     are added later under «Innstillinger for selskapet → Selskapet».
   - «E-faktura (EHF)» (shown on step 2 when the company was fetched from Altinn
     and e-invoicing is enabled on this Myntos): «Aktiver e-faktura (EHF) for
     selskapet» and «Ta også imot leverandørfakturaer som e-faktura (EHF) i
     Myntos» are ticked by default ahead of the 1 January 2027 B2B e-invoicing
     requirement. Myntos checks automatically whether the organisation number
     already receives e-invoices in another accounting program; if it does,
     receiving is unticked with a warning so sending can still be activated
     right away. Untick receiving (or both) to opt out. When the organisation
     number was typed manually, step 2 skips this box and offers e-invoicing
     once on step 3 instead.

   Press «Sett opp regnskapet». («Tilbake» goes to step 1.)

   Pressing «Sett opp regnskapet» replaces the form with «Setter opp regnskapet
   for … …» and a spinner for a few seconds while the chart of accounts and VAT
   codes are written. If it fails, the form comes back with the reason above it
   and what was typed still in place.

4. **Step 3, «Ferdig».** «Regnskapet for … er satt opp», followed by «Hva vil du
   gjøre nå?» with direct buttons for «Åpne oversikten», «Hent fra tidligere
   program», and «Lag første faktura» (plus «Innstillinger for selskapet»):
   - If the company came from the Altinn list, ownership is confirmed
     automatically and e-faktura (sending and receiving, unless opted out or
     held by another program) is activated right away.
   - If the organisation number was typed by hand, the optional card «Bekreft
     selskapet og aktiver e-faktura (EHF)» appears once here: press «Bekreft med
     ID-porten og aktiver e-faktura» to confirm ownership with ID-porten and
     activate e-faktura in the same flow (untick «Aktiver også mottak av
     leverandørfakturaer som e-faktura (EHF)» to activate sending only), or
     press «Ikke nå» to defer it.
   What to do from here:
   [After setting up the books](https://myntos.no/llms/help/getting-started/what-to-do-after-setup.md).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Et organisasjonsnummer er ni siffer.» | Fewer or more than nine digits. | Check the number. Spaces are fine. |
| «organisasjonsnummeret har feil kontrollsiffer» | A digit is wrong; the number cannot exist. | Check it against brreg.no or a letter from the authorities. |
| A message ending «Du kan skrive navnet selv.» under the number | Enhetsregisteret did not answer or does not know the number. | Type the registered name in «Navn på selskapet» exactly as registered, and continue. |
| «organisasjonen fører allerede regnskap for …» | This account already has books for that number. | Pick it from the company menu at the top right instead. |
| The window «Selskapet er allerede registrert» | Somebody else has set up and confirmed books for this company in Myntos. Myntos does not say who. | Usually: «Avbryt», and ask whoever keeps those books to invite them. «Ja» makes a second, separate set of books, confirmed too. Both can then file the MVA-melding and the skattemelding for the company, so the two should know about each other. |
| «Eierskapet er ikke bekreftet. Det kan gjøres senere under «Innstillinger for selskapet».» on «Ferdig» | Somebody confirmed the company elsewhere while they were setting up, and they answered «Avbryt» when asked. | Nothing is wrong with the books. Confirm later if they want: [Confirm the company with ID-porten](https://myntos.no/llms/help/company-and-access/confirm-the-company.md). |
| «Innloggingen ga ikke høyt nok sikkerhetsnivå. Logg inn med BankID, Buypass eller Commfides i stedet for MinID.» | MinID is not enough for Altinn here. | Press «Hent selskapene mine» again and choose BankID, Buypass or Commfides. |
| «Innloggingen ble avbrutt.» / «Innloggingen tok for lang tid. Prøv en gang til.» | The ID-porten login was cancelled or took too long. | Try again, or type the number. |
| «Innloggingen kunne ikke starte. Det er en feil hos oss, ikke hos deg. Vi har fått beskjed.» | A fault on Myntos's side. | Type the number instead. |
| «Altinn har ingen selskaper registrert på deg. Du kan skrive inn nummeret selv.» | Altinn holds no rights for this person (common for someone who is not on the company's board or registered as its contact). | Type the number. |
| «Innloggingen i ID-porten har gått ut. Logg inn på nytt.» | The ID-porten login expired. | Press «Hent selskapene mine» again. |
| «kontonummeret må være elleve siffer. …» or «kontonummeret … har feil kontrollsiffer. Kontroller det mot nettbanken» | The bank account number is wrong. This setup field expects an 11-digit Norwegian bank account number; foreign bank accounts (1960), brokerage accounts, and IBAN/BIC details are added afterwards under «Innstillinger for selskapet» (`/organisasjon/#selskap`). | Correct it, or leave the field empty and add it later. |
| «Du kan ikke sette opp nye regnskap på denne kontoen. Er du invitert inn i et selskap, er det bare det selskapet du har tilgang til.» | The account may not add companies. | Ask whoever keeps the books to set them up, or sign up with an account of their own. |

## Good to know

- **Private individuals without an orgnr can still use full invoicing and simple
  bookkeeping** (recurring templates, mass invoicing, KID, PDF download,
  shareable invoice links, payment matching, and reminders) with 0 % VAT. They
  are not marked «Ubekreftet» and do not see the EHF setup card in steps 2 or 3.
- **The register decides some things, not the person.** Whether the company
  is VAT-registered, whether it is in Foretaksregisteret, its address and its
  company form are taken from Enhetsregisteret. They decide what every
  invoice may and must say, which is why they are not typed in.
- **A company set up by typing its number is «ubekreftet»** until somebody
  confirms in Altinn that they may act for it. The books work fully in the
  meantime; see
  [Confirm the company](https://myntos.no/llms/help/company-and-access/confirm-the-company.md).
- **The ID-porten login is not the Myntos login.** It asks Altinn which
  companies the person may act for, and nothing more here.
- **A deleted company can still be set up**, for the one thing it still owes:
  the skattemelding for the year it was dissolved. The card in step 2 then
  says «Selskapet er slettet fra Enhetsregisteret. …», and «Første
  regnskapsår i Myntos» is filled in with the year it was deleted. Enter the
  opening balance for that year, post what happened in it, then
  [End the books when the company is dissolved](https://myntos.no/llms/help/opening-balance-and-year-end/end-the-books-when-the-company-is-dissolved.md)
  and
  [File the tax return when the company is dissolved](https://myntos.no/llms/help/tax-return/file-the-tax-return-when-the-company-is-dissolved.md).
- **A company with history brings it from the old program's SAF-T files**:
  the opening balance, and the vouchers of every year uploaded, earlier years
  included. Years before «Første regnskapsår i Myntos» are added when the files
  reach further back:
  [Bring your books over from the previous program's SAF-T files](https://myntos.no/llms/help/opening-balance-and-year-end/bring-your-books-over-from-saf-t-files.md).
- **More companies later** are added the same way, with «Legg til selskap».

## Related

- [After setting up the books: what to do next](https://myntos.no/llms/help/getting-started/what-to-do-after-setup.md)
- [Change the first financial year](https://myntos.no/llms/help/company-and-access/change-first-financial-year.md)
- [Move your books to Myntos from another program](https://myntos.no/llms/help/getting-started/move-your-books-to-myntos.md)
- [Switch between companies](https://myntos.no/llms/help/overview/switch-company.md)
- [Add another company](https://myntos.no/llms/help/company-and-access/add-another-company.md),
  including why «Legg til selskap» can be missing
