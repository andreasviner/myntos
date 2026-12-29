---
title: Manage inventory, purchase orders, and stocktaking
description: How a person sets up warehouses, tracks live stock valuation (weighted average or FIFO on account 1460), creates purchase orders with PDF and goods receipt (varemottak), downloads pick lists, and runs stocktaking (varetelling) with 1460/4300 ledger posting on the Lager og innkjøp page in Myntos.
pages: /lager/
skill: myntos-lager
---

# Manage inventory, purchase orders, and stocktaking

«Lager og innkjøp» gives Norwegian businesses multi-warehouse inventory
tracking, exact NOK valuation on account `1460 Varelager` (weighted average or
FIFO), supplier purchase orders with printable PDFs and goods receipt
(`varemottak`), warehouse pick lists (`Plukkliste PDF`), and stocktaking
(`varetelling`) with optional automatic booking between `1460` and `4300`.

## They might ask

- «Hvordan setter jeg opp et lagersted og følger varebeholdning i Myntos?»
- «Hvordan lager jeg en innkjøpsordre og registrerer varemottak?»
- «Hvordan får jeg varsel om lav beholdning og laster ned plukkliste som PDF?»
- «Hvordan gjør jeg varetelling og bokfører lagerendring mot 1460 og 4300?»

## Before they start

- Role «Medlem», «Regnskapsfører», «Administrator» or «Eier». A «Leser» or «Revisor» sees «Du har lesetilgang»
  and can inspect balances and download PDFs without changing stock.
- Register stock items under «Produktregister» (`/produkter/`) and suppliers
  under «Kunder og leverandører» (`/parter/`).

## Steps: set up warehouses and stock rules

1. Open «Lager og innkjøp» (`https://myntos.no/lager/`).
2. Under «Lagersteder», fill in «Nytt lagersted» («Kode», «Navn», optional
   «Adresse (valgfritt)», and «Standardlager») and press «Opprett lagersted».
3. Under «Lagerbeholdning og verdsettelse», use «Lagerinnstillinger per produkt»
   to choose «Produkt», «Verdsettelsesmetode» («Vektet gjennomsnitt» or
   «FIFO (først inn, først ut)»), «Bestillingspunkt», «Hylleplass», and
   «Strekkode (EAN / GTIN)», then press «Lagre innstillinger».
4. Record manual receipts, issues, adjustments, or warehouse transfers in
   «Registrer bevegelse eller overføring» and press «Registrer bevegelse».
5. Tick «Vis kun lav beholdning» to view items at or below their reorder point,
   or press «Last ned plukkliste (PDF)» to print a pick list sorted by shelf
   location.

## Steps: create a purchase order and receive goods

1. Under «Innkjøpsordrer og varemottak», fill in «Ny innkjøpsordre»: choose
   «Leverandør», «Mottakslager», «Ordredato», optional «Forventet levering (valgfritt)»,
   add «Varelinjer» («Legg til linje»), and press «Opprett innkjøpsordre».
2. In the order table, press «Last ned PDF» to download the Norwegian
   **Innkjøpsordre** PDF and «Marker sendt» once sent to the supplier.
3. When goods arrive, press «Registrer varemottak», check the received
   quantities and unit costs, and press «Bekreft varemottak». Myntos updates
   order status («Delvis mottatt» or «Mottatt») and creates `Varemottak` stock
   movements automatically.

## Steps: run stocktaking (varetelling) and post 1460 / 4300

1. Under «Varetelling», pick «Lagersted»,
   «Telledato», and «Referanse».
2. Press «Fyll inn fra lagerbeholdning» to load current products and enter each
   counted quantity.
3. Leave «Bokfør beholdningsendring i regnskapet (konto 1460 / 4300)» ticked to
   post a balanced voucher in journal `LAGER` (shrinkage debits `4300` and
   credits `1460`; surplus debits `1460` and credits `4300`).
4. Press «Fullfør varetelling» to inspect the variance table and voucher number.
   If account `1460` holds stock outside the stock module so the resulting
   `1460` adjustment differs from the counted variance, Myntos stops and asks.
   Press «Lagre tellingen uten å bokføre» to keep the count and leave the
   accounts alone, or «Juster konto 1460 til lagerverdien» to adjust `1460`.
5. Every count is kept under «Tidligere tellinger», also when everything matched:
   the day, who recorded it, each item with quantity, unit and value, and the
   total. That list is the documentation the rules ask for at year end
   (bokføringsforskriften § 6-1), so count even if you expect no difference.
6. If a posted stocktake voucher was wrong, reverse it under Lager with a
   written reason rather than from «Bilag» (the reversal unwinds both the
   `1460`/`4300` ledger voucher and the stocktake movements together).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang» | Their role is «Leser» or «Revisor» | Ask an «Administrator» or «Eier» for «Medlem» or higher |
| «Perioden … er låst» on stocktaking | «Telledato» is inside a locked accounting month | Unlock the month under «Periodelås» or pick an open date |
| «Telleavviket for de talte varene er …» | Account `1460` holds stock not matching the counted items in the stock module | Verify whether all stock is registered in «Lager» before confirming reconciliation of `1460` |
| «Ikke nok beholdning på …» | Transfer exceeds live stock at source warehouse | Check live stock or register incoming goods first |

## Related

- [Manage products and services](https://myntos.no/llms/help/invoices/manage-products.md)
- An agent with a key can manage inventory via
  [myntos-lager](https://myntos.no/llms/skills/myntos-lager.md)
