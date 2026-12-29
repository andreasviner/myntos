---
title: Create and send a quote or order confirmation
description: How a person creates a quote (tilbud) or order confirmation (ordrebekreftelse) on the Tilbud og ordre page in Myntos, picks products, applies discounts, downloads a Norwegian or English PDF, and tracks status. Use when someone asks how to write a price quote, send an order confirmation, or mark a quote accepted or declined.
pages: /tilbud/
skill: myntos-tilbud
---

# Create and send a quote or order confirmation

«Tilbud og ordre» lets you prepare commercial offers (`tilbud`) with a reply
deadline and order confirmations (`ordrebekreftelse`) with an expected delivery
date. Quotes and order confirmations are **not** accounting vouchers: nothing is
posted to the ledger until you convert one to an invoice and issue that invoice.

## They might ask

- «Hvordan lager jeg et tilbud i Myntos?»
- «Hvordan lager jeg en ordrebekreftelse?»
- «Kan jeg sende et tilbud på engelsk med firmalogo?»
- «Hvordan markerer jeg at kunden har godtatt eller avslått et tilbud?»
- "How do I create a quote or order confirmation in Myntos?"

## Before they start

- The role «Tilbud og ordre», «Salg og faktura», «Medlem», «Regnskapsfører»,
  «Administrator» or «Eier». A «Leser» or «Revisor» can view the list and
  download PDFs, and sees «Du har lesetilgang» instead of the form.
- Optional: register frequent customers under «Kunder og leverandører»
  ([Add a customer](https://myntos.no/llms/help/customers-and-suppliers/add-a-customer.md))
  and frequent items under «Produktregister»
  ([Manage products and services](https://myntos.no/llms/help/invoices/manage-products.md)).
- Optional: upload a company logo under «Faktura» to include it on quote PDFs
  ([Add a company logo to invoices](https://myntos.no/llms/help/invoices/add-a-company-logo-to-invoices.md)).

## Steps: create a quote or order confirmation

1. Open the company menu at the top right and choose «Tilbud og ordre»
   (`https://myntos.no/tilbud/`).
2. In the «Nytt tilbud eller ordrebekreftelse» form:
   - Choose «Dokumenttype»: «Tilbud» or «Ordrebekreftelse».
   - Choose «Språk på PDF»: «Norsk (bokmål)» or «Engelsk (English)».
   - Optional: fill in «Deres referanse (valgfritt)».
   - Under «Kunde», pick a registered customer or leave «Skriv inn kunde manuelt»
     selected and fill in «Kundenavn» (plus optional «Org.nr. (valgfritt)»,
     «Adresse (valgfritt)», «Postnr.», «Poststed» and «Bedriftskunde»).
   - Set «Dato», «Svarfrist (gyldig til)» (for «Tilbud») and optional
     «Leveringsdato (valgfritt)».
   - Optional: write an «Innledningstekst (valgfritt)» shown above the item lines.
3. Under «Linjer», enter description, quantity, unit, price excluding VAT,
   optional line discount («Rabatt %») and «Mva-kode». Press «Legg til linje»
   for more rows, or choose an item from «Legg til produkt …» to prefill a line
   from «Produktregister».
4. Optional: choose a «Dokumentrabatt» («Prosent (%)» or «Beløp eks. mva (kr)»)
   and enter «Vilkår (valgfritt)». Check the live totals box («Sum eks. mva»,
   «Merverdiavgift», «Totalt inkl. mva»).
5. Press «Lagre utkast». Myntos assigns the next sequential number (`T-1`, `T-2`, ...).

## Steps: download the PDF and update status

1. Find the quote in «Oversikt over tilbud og ordrer» (filter by search,
   «Alle typer» or «Alle statuser»).
2. Press «Last ned PDF» to save the PDF and send it to the customer, or press
   «Handlinger» followed by «Forhåndsvis PDF» to inspect it inline.
3. Press «Handlinger» on the row to update status:
   - «Marker sendt»: marks the draft as sent.
   - «Akseptert»: marks the quote accepted by the customer.
   - «Avslått»: marks the quote declined.
   - «Gjenåpne som utkast»: reopens a declined («Avslått») or expired («Utløpt»)
     quote as an editable draft so you can revise and resend it.
   - «Lag ordrebekreftelse»: promotes a «Tilbud» into an «Ordrebekreftelse»
     and marks it accepted.
   - «Rediger»: loads the quote back into the form (available while not
     accepted or converted to an invoice). If an expired quote's «Svarfrist
     (gyldig til)» is extended to today or a future date, its status returns
     to «Sendt» (or «Utkast») automatically.
   - «Slett»: removes a draft (`Utkast` only).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang» | Their role is «Leser» or «Revisor» | Ask an «Administrator» or «Eier» for a role that may write quotes (such as «Tilbud og ordre», «Salg og faktura» or «Medlem») |
| «Velg en registrert kunde eller fyll inn kundenavn.» | No customer chosen and «Kundenavn» is empty | Pick a customer in «Kunde» or type the buyer's name |
| «Bare utkast kan slettes …» | The quote was already marked sent, accepted, declined or invoiced | Mark it «Avslått» instead of deleting, or keep it for reference |

## Good to know

- Quotes and order confirmations do **not** show a bank account number or KID on
  the PDF, because they are commercial offers rather than invoices.
- Open quotes whose «Svarfrist (gyldig til)» date has passed show «Utløpt …» in
  the list and appear under the «Utløpt» status filter.

## Related

- [Convert a quote to an invoice](https://myntos.no/llms/help/invoices/convert-a-quote-to-an-invoice.md)
- [Manage products and services](https://myntos.no/llms/help/invoices/manage-products.md)
- An agent with a key can manage quotes through the API:
  [myntos-tilbud](https://myntos.no/llms/skills/myntos-tilbud.md)
