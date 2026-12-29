---
title: Choose who the invoice is to
description: How a person picks the buyer on an invoice in Myntos, either a registered customer or one typed in, with name and address fetched from Enhetsregisteret, and how to invoice a private person. Use when someone asks how to invoice a new customer, a private person, or a customer who is not in the list.
pages: /faktura/
skill: myntos-faktura
---

# Choose who the invoice is to

The buyer on an invoice is either a customer already registered under
«Kunder og leverandører», or a buyer typed straight onto the invoice. Both are
fine. A customer who comes back belongs in the register: it saves typing. A
one-off private customer does not need to be registered. Whichever it is, the law wants the buyer identified by
an address or an organisation number; a name alone is not enough.

## They might ask

- «Hvordan fakturerer jeg en ny kunde?»
- «Kan jeg sende faktura til en privatperson?»
- «Kunden min står ikke i listen»
- «Henter Myntos adressen fra Brønnøysund?»
- "How do I invoice someone who is not a customer yet?"

## Before they start

- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or «Eier».

## Steps

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`). If the
   customer sent their invoice details by e-mail, paste it in **«Fyll ut med
   KI»** and press **«Fyll ut fakturaen»** instead:
   [Let KI fill in the invoice from the customer's e-mail](https://myntos.no/llms/help/invoices/fill-in-an-invoice-with-ki.md).
   To pick or type the buyer manually, click **«Fyll inn detaljer manuelt»**
   under **«Fyll ut med KI»** (skipped when KI is switched off) so **«Kjøper»**
   and the rest of the form appear.
2. **Search saved customers or Enhetsregisteret:** type a customer name,
   company name, or 9-digit organisation number in **«Søk etter kunde, firmanavn
   eller org.nr. …»**. Matching saved customers appear under «Lagrede kunder»,
   and Norwegian businesses appear under «Enhetsregisteret» with their
   registered organisation number and address. Click a match to select it.
3. **Inspect or edit the buyer pill:** once chosen, «Kjøper» collapses into a
   compact address pill showing the company name, organisation number, street
   address, postal code, city and country, with a green checkmark when all
   required details are filled in:
   - Tick **«Lagre som kunde»** inside the pill to save a new buyer to the
     customer register when the draft is saved.
   - Press **«Endre»** (or **«Skriv selv»** before selecting) to open the
     manual fields («Organisasjonsnummer», «Navn», «Adresse», «Postnummer»,
     «Poststed», «Land») and press **«Ferdig»** when done.
   - Press **«Bytt»** to search for a different buyer.
   - For a private person, expand **«Avansert»** below the date row and untick
     **«Kjøperen er bokføringspliktig (næringsdrivende)»**.
   - Directly below the buyer pill, enter the customer's contact person,
     department, or project in **«Deres referanse / kontaktperson
     (valgfritt)»** (or click one of the customer's saved **«Kontaktpersoner»**
     chips when shown).
4. Carry on with the rest of the invoice:
   [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «… har verken organisasjonsnummer eller adresse. § 5-1-2 krever ett av dem.» under «Kunde» | The registered customer has neither | Type the buyer in instead, or have the customer corrected: [Correct a customer's or supplier's orgnr or address](https://myntos.no/llms/help/customers-and-suppliers/correct-an-orgnr-or-address.md) |
| A message ending «Du kan skrive navn og adresse selv.» under «Organisasjonsnummer» | The number is wrong, or Enhetsregisteret did not answer | Check the number, or type name and address by hand |
| The customer is not in «Kunde» | Only customers are listed, not suppliers | Register them as a customer, or tick «Lagre som kunde» |

## Good to know

- A business buyer needs its organisation number on the invoice: the
  electronic invoice (EHF) is addressed by it, and from 1 January 2027 an
  invoice to a business without one cannot be issued. Until then the review
  only warns.
- «Kjøperen er bokføringspliktig (næringsdrivende)» decides whether that rule
  applies. Choosing a customer with an organisation number ticks it; one
  without unticks it. Check it either way.
- Changing a registered customer's details later does not change invoices
  already issued.

## Related

- [Add a customer](https://myntos.no/llms/help/customers-and-suppliers/add-a-customer.md)
- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- An agent with a key can do this through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
