---
title: Correct a customer's or supplier's orgnr or address
description: How a person edits a registered customer's or supplier's organisation number, street address, postcode, town, country or default invoice language on the «Kunder og leverandører» page in Myntos. Use when someone asks how to change a customer's or supplier's address, country, invoice language or orgnr, or when the invoice form says a customer lacks an orgnr or address.
pages: /parter/ /faktura/
skill: myntos-parter
---

# Correct a customer's or supplier's orgnr or address

A registered customer's or supplier's name, organisation number, street
address, postcode, town, country and default invoice language can all be edited
directly on the «Kunder og leverandører» page. Only the type («Kunde» or
«Leverandør») and the party number stay fixed, because posted vouchers and
SAF-T exports refer to them.

## They might ask

- «Hvordan endrer jeg adressen til en kunde?»
- «Hvordan legger jeg til land eller fakturaspråk på en kunde?»
- «Det står at kunden verken har organisasjonsnummer eller adresse»
- «Kunden har feil organisasjonsnummer»
- "How do I change a customer's address or country in Myntos?"

## Before they start

- For customers: «Tilbud og ordre», «Salg og faktura», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier». For suppliers: «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier».

## Steps

1. Open «Faktura» in the top menu and press «Kunder og leverandører» at the
   top right (`https://myntos.no/parter/`).
2. Find the customer or supplier in «Registrerte parter» and press «Rediger» on
   its row.
3. In the form on the left, update «Navn», «Organisasjonsnummer (valgfritt)»,
   «E-post (faktura) (valgfritt)», «Gateadresse (valgfritt)», «Postnummer»,
   «Poststed», «Land» or «Standard fakturaspråk (valgfritt)». For a customer,
   «Referanse på fakturaer» holds «Standard «Deres referanse» (valgfritt)»,
   «Standard bestillingsnummer (PO) (valgfritt)» and «Kunden krever referanse på
   fakturaen»; it opens by itself when either is set.
4. Press «Lagre endringer» («Avbryt» discards unsaved edits).
5. If there is already a draft invoice to that customer, open it on «Faktura»
   with «Endre» and save it again with «Se over fakturaen» so the draft picks
   up the updated details.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Rediger» button | Their role is «Leser» or «Revisor» (or «Tilbud og ordre» / «Salg og faktura» on a supplier) | Ask an «Administrator» or «Eier» for a role that may write |
| «… har verken organisasjonsnummer eller adresse. § 5-1-2 krever ett av dem. Fyll det inn under Kunder og leverandører før du utsteder.» | The customer has neither orgnr nor address | Open «Kunder og leverandører», press «Rediger» on the customer, add orgnr or address and save |
| «organisasjonsnummeret har feil kontrollsiffer» | The 9-digit Norwegian orgnr is mistyped | Check it with «Sjekk i Brreg» or leave it empty for a private person or foreign company |

## Good to know

- Type («Kunde» / «Leverandør») and party number cannot be changed once created.
- Invoices already issued keep the details they were issued with.
- An AI agent with a key that may write can also update these fields through the API.

## Related

- [Rename a customer or supplier](https://myntos.no/llms/help/customers-and-suppliers/rename-a-customer-or-supplier.md)
- [Choose who the invoice is to](https://myntos.no/llms/help/invoices/choose-who-the-invoice-is-to.md)
- [myntos-parter](https://myntos.no/llms/skills/myntos-parter.md), the skill
  an agent uses for this
