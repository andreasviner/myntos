---
title: Register for e-invoicing (EHF over Peppol)
description: How an administrator registers a company in Myntos for sending and optionally receiving invoices as EHF over Peppol (ELMA), under «Tilkoblinger» → «E-faktura» on the company page, and how long re-registration takes after disabling EHF receiving in another program. Use when someone asks how to start sending or receiving e-faktura or EHF in Myntos, how long it takes before EHF can be registered again, what «Registrer for e-faktura», «Slå på mottak av e-faktura» or «Slå av mottak av e-faktura» does, or why invoices are not sent as EHF.
pages: /organisasjon/
skill: myntos-faktura
---

# Register for e-invoicing (EHF over Peppol)

When a new company is set up on «Sett opp regnskapet» (`/nytt-selskap/`),
Myntos activates **both sending and receiving** of e-invoices (EHF over Peppol)
by default once ownership is confirmed with ID-porten (unless the organisation
number already receives EHF in another accounting program, or the user opts
out). Existing companies without receiving can also activate sending and
receiving in one click from the overview banner on `/`, on «Faktura»
(`/faktura/`), or directly inside «Innboks» (`/innkommende/`).

On the company page under «Tilkoblinger» -> «E-faktura» (`/organisasjon/#efaktura`), an
«Administrator» or «Eier» can also register sending separately or switch
**receiving** on or off at any time.

## They might ask

- «Hvordan begynner jeg å sende e-faktura fra Myntos?»
- «Hvordan slår jeg på mottak av EHF i Myntos?»
- «Hvor lang tid tar det før EHF kan registreres på nytt i Myntos?»
- «Hvor lang tid tar det å flytte eller registrere EHF-mottak på nytt etter bytte av regnskapsprogram?»
- «Hvorfor har jeg ingen "Send som EHF"-knapp?»
- «Hvordan slår jeg av mottak av e-faktura når jeg bytter regnskapsprogram?»
- "How do I set up e-invoicing in Myntos?"
- "How long does it take before I can register EHF again in Myntos?"

## Before they start

- The role «Administrator» or «Eier» in this company. Others see «Bare eiere
  og administratorer kan registrere selskapet for e-faktura eller endre
  mottak.»
- The company confirmed with ID-porten, so only people who may act for it
  can send and receive invoices in its name:
  [Confirm the company with ID-porten](https://myntos.no/llms/help/company-and-access/confirm-the-company.md).
- The company's business address, which Myntos has from Enhetsregisteret.
- **If turning on receiving:** if the company already receives EHF in another
  accounting program (such as Fiken or Tripletex), switch off EHF receiving
  there first, because a Norwegian organisation number can only be registered to
  receive through one Peppol access point at a time.

## Steps: enable sending

1. Open the company page: click the company's name at the top right and
   choose «Innstillinger for selskapet» (`https://myntos.no/organisasjon/`),
   or go straight to `https://myntos.no/organisasjon/#efaktura`. (You can also
   activate EHF directly from the setup prompt on «Faktura» or «Innboks».)
2. Open the «Tilkoblinger» tab and find the card «E-faktura».
3. If it says «For å sende eller motta EHF må selskapet først bekreftes med
   ID-porten …», press «Bekreft eierskapet» and confirm the company first, then
   come back.
4. Press «Registrer for e-faktura».
5. The card updates to «Selskapet er registrert for sending. Fakturaer til
   kunder på Peppol sendes som EHF når de utstedes på Faktura-siden.»

## Steps: turn receiving on or off

1. On the same «E-faktura» card, find «Mottak av e-faktura».
2. To turn receiving **on**: tick «Jeg vet at dette registrerer
   organisasjonsnummeret for mottak av e-faktura i Myntos, og at mottak i et
   annet regnskapsprogram må være slått av først.», then press «Slå på mottak av
   e-faktura».
3. Once enabled, follow «Åpne Innboks →» to open the inbox
   ([Receive and book an e-invoice](https://myntos.no/llms/help/invoices/receive-and-book-an-e-invoice.md)).
4. To turn receiving **off** (for example before moving to another program),
   press «Slå av mottak av e-faktura» and confirm. Sending stays active, and
   the organisation number is freed in Peppol (ELMA).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «E-faktura» card | This Myntos has no access point configured | Invoices are sent as PDF |
| «Bare eiere og administratorer kan registrere selskapet for e-faktura eller endre mottak.» | Their role is not «Administrator» or «Eier» (for example «Leser», «Revisor», «Medlem» or «Regnskapsfører») | Ask an «Administrator» or «Eier» |
| «tilgangspunktet trenger selskapets forretningsadresse. Hent opplysningene fra Enhetsregisteret på nytt under Selskap» | Myntos has no business address for the company | [Fetch the company from Enhetsregisteret again](https://myntos.no/llms/help/company-and-access/fetch-from-enhetsregisteret-again.md), then try again |
| «organisasjonsnummeret er allerede registrert for mottak av e-faktura hos et annet tilgangspunkt …» | Another accounting system still holds the company's Peppol/ELMA registration | Turn off EHF receiving in the previous program (or ask their support to remove the company from ELMA), wait a few minutes to a couple of hours (rarely up to 24 hours for ELMA/DNS updates), then press «Slå på mottak av e-faktura» again |
| «dette organisasjonsnummeret tar allerede imot e-faktura i et annet regnskap i Myntos …» | Another set of books in Myntos already receives EHF for the same orgnr | Turn off receiving on that company first |
| «fikk ikke kontakt med tilgangspunktet for e-faktura. Prøv igjen om litt» | The access point could not be reached | Try again later |

## Good to know

- **Re-registration and waiting time (ELMA):** Myntos has no cooldown period.
  **Sending** («Registrer for e-faktura») can be activated immediately without
  waiting for ELMA deregistration. For **receiving** («Slå på mottak av
  e-faktura»), if the company was previously registered for EHF receiving in
  another accounting program (or disabled earlier), ELMA / Peppol SML usually
  frees the organisation number within **a few minutes to a couple of hours**
  once the previous provider deregisters it (in rare cases up to **24 hours**,
  depending on the previous provider and DNS/SMP propagation). As soon as ELMA
  is free, turning receiving on under `/organisasjon/#efaktura` or «Innboks»
  (`/innkommende/`) works right away.
- Registering for sending is once per company. Each invoice to a business on
  Peppol is then sent as it is issued with «Utsted og send som EHF», or later
  with «Send som EHF»:
  [Send an invoice to the customer](https://myntos.no/llms/help/invoices/send-an-invoice-to-the-customer.md).
- Receiving is separate on purpose so registering to send never takes over an
  existing supplier-invoice inbox by surprise.
- An AI agent with a key cannot register the company or turn receiving on or
  off. Once enabled, it can inspect and book incoming EHFs and ask to send
  outgoing ones (each send waits for approval under «Godkjenning»).

## Related

- [Send an invoice to the customer](https://myntos.no/llms/help/invoices/send-an-invoice-to-the-customer.md)
- [Receive and book an e-invoice](https://myntos.no/llms/help/invoices/receive-and-book-an-e-invoice.md)
- [Confirm the company with ID-porten](https://myntos.no/llms/help/company-and-access/confirm-the-company.md)
- An agent with a key can read where the company stands (`GET …/peppol`), but
  not register it or change receiving: [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
