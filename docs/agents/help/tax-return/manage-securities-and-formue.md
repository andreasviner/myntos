---
title: Manage owned securities and tax formue values
description: How to register owned shares, funds and bonds under fritaksmetoden and enter annual tax-wealth (formue) valuations for real estate and shares on the Verdipapirer og formue page in Myntos so skattemeldingen uses them automatically. Use when someone asks where to enter shares the company owns, dividends under fritaksmetoden, or skattemessig formuesverdi for fast eiendom or aksjer.
pages: /verdipapirer/ /skattemelding/
skill: myntos-verdipapirer
---

# Manage owned securities and tax formue values

Use **Verdipapirer og formue** (`https://myntos.no/verdipapirer/`) to record
shares, funds and bonds owned by the company and to enter annual tax-wealth
values (**skattemessige formuesverdier**) for real estate and shares whose tax
value differs from their book value.

## They might ask

- «Hvor legger jeg inn aksjer som selskapet eier?»
- «Hvordan får jeg med fritaksmetoden for utbytte i skattemeldingen?»
- «Hvor registrerer jeg skattemessig formuesverdi på eiendom og aksjer?»
- "Where do I enter owned securities and tax formue values in Myntos?"

## Steps

### Register an owned security (aksjer, fond, obligasjoner)

1. Open the company menu in the top right and select **Verdipapirer og formue**,
   or follow the link from the **Formue** card on `https://myntos.no/skattemelding/`.
2. Under **Eide verdipapirer**, open **Legg til verdipapir**.
3. Fill in **Navn**, **Type** (for example «Norsk aksje» or «Aksjefond»),
   **Regnskapskonto** (typically `1350` or `1810`), **Antall**, **Kostpris
   (inngangsverdi)**, and any **Mottatt utbytte i året** or **Realisert gevinst
   / tap (-)**.
4. Leave **Omfattet av fritaksmetoden (skatteloven § 2-38, gjelder aksjeselskap)**
   checked for qualifying AS shares/equity funds, or uncheck it for bond funds,
   bonds or non-qualifying holdings.
5. Press **Lagre verdipapir**.

### Register a tax-wealth value (formuesverdi) for an income year

1. Use the year arrows (`‹` / `›`) at the top right to pick the income year.
2. Under **Skattemessige formuesverdier for …**, open **Registrer formuesverdi**.
3. Choose **Type eiendel** («Fast eiendom», «Verdipapir / aksje», or «Annen
   eiendel»).
   - For «Fast eiendom», fill in **Kommunenummer** (4 digits) and **Gnr/bnr**.
   - For «Verdipapir / aksje», optionally link it to an owned security from
     **Knytt til verdipapir**.
4. Enter **Beskrivelse**, **Bokført verdi i balansen**, and **Skattemessig
   formuesverdi**.
5. Press **Lagre formuesverdi**.

## Good to know

- For an AS, qualifying dividends and realized gains/losses automatically appear
  in the **Fritaksmetoden (eide verdipapirer)** card and permanent differences on
  `https://myntos.no/skattemelding/` (100 % dividend reversal + 3 % taxable
  share).
- Registered tax formue values automatically replace the «utelatt» warning on
  `https://myntos.no/skattemelding/` and flow into the skattemelding's formue
  figures.
- Adding a security or formue value here does not post a ledger voucher: record
  the actual purchase, sale or dividend payment under **Betaling** or **Manuelt
  bilag**.

## Related

- [See what the tax return will say](https://myntos.no/llms/help/tax-return/see-the-tax-return.md)
- [Send the tax return](https://myntos.no/llms/help/tax-return/send-the-tax-return.md)
