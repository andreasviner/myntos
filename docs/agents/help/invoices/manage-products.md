---
title: Manage products and services
description: How a person creates, edits, deactivates or deletes reusable products and services on the Produktregister page in Myntos, and picks them onto invoice lines on the Faktura page. Use when someone asks how to set up a product register, save recurring items with fixed prices, or pick a product when writing an invoice.
pages: /produkter/ /faktura/
skill: myntos-produkter
---

# Manage products and services

«Produktregister» holds the goods and services the company bills often, with
unit, price excluding VAT, optional cost price, VAT code and sales account.
Once saved, any active product can be picked straight onto an invoice line on
«Faktura» or onto a recurring invoice template. Editing or deleting a product
never changes invoices that have already been issued.

## They might ask

- «Hvordan legger jeg inn produkter i Myntos?»
- «Kan jeg lagre faste varer og priser til fakturaer?»
- «Hvordan endrer eller deaktiverer jeg et produkt?»
- "How do I create a product catalogue in Myntos?"

## Before they start

- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or
  «Eier». «Tilbud og ordre», «Leser» and «Revisor» can view the list but see
  «Du har lesetilgang» instead of the form (cost price is hidden for roles
  without accounting read access).

## Steps: add a product

1. Open the company menu at the top right and select «Produktregister» (or
   press «Produkter» at the top of «Faktura», `https://myntos.no/produkter/`).
2. In the «Nytt produkt» form on the left, fill in:
   - «Produktnr. (valgfritt)»: leave empty for automatic numbering (`1001`, …)
     or type a custom code.
   - «Enhet»: choose `stk`, `time`, `dag`, `uke`, `mnd`, `aar`, `kg`, `km` or
     another supported unit.
   - «Navn»: the product or service name.
   - «Beskrivelse (valgfritt)»: short extra text carried onto the invoice line.
   - «Pris eks. mva (kr)»: the unit price **without VAT**.
   - «Kostpris eks. mva (valgfritt)»: optional cost price; when set, the list
     shows the contribution margin under «Dekning».
   - «Mva-kode»: the Norwegian VAT rate for the product (companies outside
     Merverdiavgiftsregisteret use «Ikke mva-registrert»).
   - «Salgskonto»: revenue account from the chart of accounts, defaulting to
     `3000`.
3. Press «Lagre produkt».

## Steps: edit, deactivate or delete a product

1. Find the product in the table using «Søk etter nr., navn eller beskrivelse …»
   (tick «Vis deaktiverte» to show inactive products).
2. Press «Endre» on the row to load it into the form. Untick «Aktivt produkt
   (synlig i fakturaskjemaet)» and press «Lagre endringer» to hide it without
   deleting it.
3. Press «Slett» and confirm to remove a product permanently. Already issued
   invoices keep their own line details untouched. If the product has recorded
   stock movements («Lager»), Myntos refuses deletion to preserve inventory
   valuation history: deactivate the product instead by unticking «Aktivt
   produkt».

## Steps: pick a product on an invoice

1. Open «Faktura» (`https://myntos.no/faktura/`).
2. Under «Linjer», choose the item from the «Legg til produkt …» dropdown next
   to «Legg til linje». Myntos appends a new line filled with the product's
   description, unit, net price, VAT code and sales account.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang» | Their role is read-only for products («Tilbud og ordre», «Leser» or «Revisor») | Ask an «Administrator» or «Eier» for a role that may manage products (such as «Salg og faktura» or «Medlem») |
| «Produktnr. er allerede i bruk» | Another product in the company uses that number | Pick a different number or leave «Produktnr.» blank |
| «Ugyldig salgskonto» | The account number does not exist, is inactive, or is not an income account | Open «Kontoplan» and check that the account is active and of type income (`3xxx`) |
| «produktet har lagerbevegelser og kan ikke slettes …» | Inventory movements exist for this product | Press «Endre», untick «Aktivt produkt (synlig i fakturaskjemaet)», and press «Lagre endringer» to deactivate it instead |

## Good to know

- Every product price is entered **excluding VAT** (`eks. mva`).
- Deactivating a product keeps its history in the list while keeping the
  invoice dropdown uncluttered.

## Related

- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- [Set up recurring invoices](https://myntos.no/llms/help/invoices/set-up-recurring-invoices.md)
- An agent with a key can manage products through the API:
  [myntos-produkter](https://myntos.no/llms/skills/myntos-produkter.md)
