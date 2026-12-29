---
title: Add a customer
description: How a person registers a customer (kunde) on the «Kunder og leverandører» page in Myntos, or straight from the invoice form with the details fetched from Enhetsregisteret. Use when someone asks how to add or create a customer in Myntos.
pages: /parter/ /faktura/
skill: myntos-parter
---

# Add a customer

A customer is registered once and then chosen from a list on every invoice.
Myntos gives each customer a number, from 10000 and up, used for the customer
subledger (kundereskontro) and SAF-T export. **Whether it is a customer or a
supplier, and its number, can never be changed afterwards**, and a customer
cannot be deleted, so check the list first.

## They might ask

- «Hvordan legger jeg til en kunde i Myntos?»
- «Hvordan oppretter jeg en ny kunde?»
- «Hvor registrerer jeg kundene mine?»
- "How do I add a customer in Myntos?"

## Before they start

- The role «Tilbud og ordre», «Salg og faktura», «Medlem», «Regnskapsfører»,
  «Administrator» or «Eier» to add customers (adding suppliers requires
  «Medlem», «Regnskapsfører», «Administrator» or «Eier»). A «Leser» or
  «Revisor» sees the list but not the form.

## Steps

On the customer page:

1. Open «Faktura» in the top menu and press «Kunder og leverandører» at the
   top right (`https://myntos.no/parter/`). The page is headed «Hvem du handler
   med».
2. Look in the list on the right that the customer is not there already.
3. In «Legg til», choose «Kunde».
4. Fill in «Navn», and «Organisasjonsnummer (valgfritt)» if it is a Norwegian
   business. Optionally fill in «E-post (faktura) (valgfritt)» (used as the
   default recipient when sending invoices, quotes, recurring invoices, or
   automatic reminders by email), «Gateadresse (valgfritt)», «Postnummer»,
   «Poststed», «Land» (defaults to «Norge (NO)») and «Standard fakturaspråk
   (valgfritt)» («Norsk (bokmål)» or «Engelsk»).
   If the customer always wants the same reference on its invoices, or rejects
   invoices without one, open «Referanse på fakturaer»: «Standard «Deres
   referanse» (valgfritt)» is filled in on every new invoice to the customer,
   «Standard bestillingsnummer (PO) (valgfritt)» likewise for a customer that
   invoices against the same purchase order every time,
   and «Kunden krever referanse på fakturaen» stops an invoice without one
   from being issued, so it is not rejected and has to be credited.
5. Press «Lagre». The form says «… er lagret som nr. …», and the customer
   appears in the list.

Or from the invoice form, which fetches Norwegian business details from
Enhetsregisteret:

1. Open «Faktura» (`https://myntos.no/faktura/`). Under «Kjøper», leave
   «Kunde» at «Skriv inn kjøperen selv».
2. Type the «Organisasjonsnummer»; «Navn», «Adresse», «Postnummer» and
   «Poststed» fill in from the register. For a private person or foreign
   customer, type them and choose «Land».
3. Tick «Lagre som kunde, så står den i listen neste gang». The customer is
   registered when the invoice is saved with «Se over fakturaen».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang» and no form | Their role is «Leser» or «Revisor» | Ask an «Administrator» or «Eier» for a role that may write customers (such as «Tilbud og ordre», «Salg og faktura» or «Medlem») |
| «organisasjonsnummeret har feil kontrollsiffer» or «organisasjonsnummer må være ni siffer» | The number is mistyped | Check it in Enhetsregisteret, or leave it empty for a private person or a foreign company |
| «Vi fikk ikke lagret.» | The save failed | Try again |

## Good to know

- To be invoiced, a customer needs an organisation number or an address;
  a name alone does not satisfy the rules for invoices. A Norwegian business
  customer needs the organisation number, because electronic invoices are
  addressed by it.
- Name, organisation number, invoice email, street address, postcode, town,
  country, default invoice language and the invoice reference settings can all
  be edited later with «Rediger»; see
  [Correct a customer's or supplier's orgnr or address](https://myntos.no/llms/help/customers-and-suppliers/correct-an-orgnr-or-address.md).
- If you leave «E-post (faktura)» empty when creating a customer, Myntos fills
  it in automatically the first time you email an invoice, quote, or payment
  reminder to that customer.

## Related

- [Add a supplier](https://myntos.no/llms/help/customers-and-suppliers/add-a-supplier.md)
- [Choose who the invoice is to](https://myntos.no/llms/help/invoices/choose-who-the-invoice-is-to.md)
- An agent with a key can add customers through the API:
  [myntos-parter](https://myntos.no/llms/skills/myntos-parter.md)
