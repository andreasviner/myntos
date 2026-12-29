---
title: Reconcile corporate credit cards and track missing receipts
description: How a person registers corporate credit or expense cards (Eurocard, Mastercard, Visa, Pleo, Mynt), imports CSV card statements with automatic deduplication, tracks missing receipts per cardholder, 1-click books or matches card transactions against 2385 Kredittkortgjeld, and posts monthly card settlements (2385 vs. 1920) on the Firmakort og kortavstemming page in Myntos. Use when someone asks how to handle firmakort, kredittkortutskrift, manglende kvitteringer, or månedlig kortoppgjør.
pages: /firmakort/
skill: myntos-firmakort
---

# Reconcile corporate credit cards and track missing receipts

The «Firmakort og kortavstemming» page keeps track of company credit and expense cards (Eurocard, Mastercard, Visa, Pleo, Mynt, and bank cards) on liability account `2385 Kredittkortgjeld`. Import CSV statements with automatic SHA-256 duplicate protection, see which cardholders still owe receipts, book purchases directly in journal `KORT` or match them against existing vouchers, and post the monthly bank payment clearing `2385` against `1920`.

## They might ask

- «Hvordan fører jeg firmakort og kredittkortutskrifter i Myntos?»
- «Kan jeg importere CSV fra Eurocard, Mastercard, Visa, Pleo eller Mynt?»
- «Hvordan ser jeg hvem som mangler kvittering på firmakortet?»
- «Hvordan bokfører jeg månedens kredittkortfaktura (2385 mot 1920)?»
- "How do I reconcile a corporate credit card and track missing receipts in Myntos?"

## Before they start

- Any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier») can read the card overview,
  missing-receipt counts, and transactions.
- Registering cards, importing CSV statements, matching, booking, reversing, and posting monthly settlements require role «Medlem», «Regnskapsfører», «Administrator», or «Eier».
- Never enter a full 16-digit card number or CVC. Myntos only asks for the last four digits («Siste 4 siffer»).

## Steps

1. Open «Firmakort og kortavstemming» (`https://myntos.no/firmakort/`).
2. Under «Firmakortregister», press «+ Registrer firmakort» to add a card:
   - Fill in «Kortnavn», «Siste 4 siffer», «Utsteder» (`Eurocard`, `Mastercard`, `Visa`, `Pleo`, `Mynt`, or `Annet firmakort`), «Kortholder», optional «Koblet ansatt (valgfritt)», and «Gjeldskonto (NS 4102)» (defaults to `2385`, which Myntos creates automatically if missing).
   - Press «Lagre firmakort».
3. Under «Importer kortutskrift (CSV)», select the card under «Velg firmakort», drop or choose the issuer's CSV file in «Slipp CSV-fil her eller klikk for å velge fil», tick «Inverter fortegn (bruk hvis banken eksporterer kortkjøp som negative tall)» only if purchases are negative in that export, and press «Importer transaksjoner». Overlapping periods skip already-imported lines automatically.
4. Under «Oversikt og kvitteringskontroll» and «Status per kortholder», inspect unreconciled totals, missing receipts, and the live general ledger card liability balance («Kortgjeld (hovedbok)»).
5. Under «Korttransaksjoner», filter by «Kort», status buttons («Alle», «Uavstemt», «Matchet», «Bokført», «Ignorert»), or tick «Vis bare manglende kvittering».
6. For each unreconciled transaction («Uavstemt»):
   - Press «Bokfør» to post directly in journal `KORT`: pick «Kostnads-/eiendelskonto», «Mva-kode», «Bokføringsdato», «Bilagstekst», tick «Kvittering er mottatt og kontrollert» when verified, and press «Bekreft bokføring».
   - Or press «Match bilag» if the receipt was already booked elsewhere, enter «Bilags-ID», choose whether to «Marker kvittering som mottatt», and press «Match mot bilag».
   - Or press «Ignorer» to skip non-expense statement rows (such as an automatic card-bill payment line); you can bring it back with «Gjenåpne».
   - Use «Marker kvittering mottatt» / «Marker mangler kvittering» at any time to keep the receipt checklist accurate.
7. When the monthly credit card invoice is paid from the company's bank account, use «Månedlig kortoppgjør (2385 mot 1920)»: choose «Firmakort», «Oppgjørsdato», «Betalt beløp (kr)», optional «Bilagstekst (valgfritt)», and press «Bokfør kortoppgjør». This posts Debit `2385 Kredittkortgjeld` / Credit `1920 Bankinnskudd` without VAT.
8. To undo a manual link, press «Avkoble». To undo a directly booked card voucher, press «Reverser», enter «Begrunnelse for reversering» (at least 10 characters), and press «Bekreft reversering».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang til dette regnskapet…» | Role is read-only | Ask a «Medlem», «Regnskapsfører», «Administrator», or «Eier» to register cards or book transactions |
| Error saying CSV headers or rows could not be read | File is not a supported CSV card statement or exceeds 5 MB | Export a standard CSV (UTF-8 or Windows-1252, `;` or `,`) from Eurocard, Mastercard, Visa, Pleo, Mynt, or the bank |
| Purchases show up as refunds (green negative amounts) | The bank exported card charges with a minus sign | Delete/re-import with «Inverter fortegn» ticked |
| Cannot delete a card | The card has matched or booked accounting history | Press «Deaktiver» instead so the audit trail stays intact |
| Period lock or closed year error on booking or settlement | The chosen date falls in a locked month or closed year | Unlock the month under «Periodelås og hendelseslogg» or pick an open date |

## Good to know

- Booking a card purchase credits `2385` instead of `1920` so expenses hit the right VAT period even when the card bill is paid the following month.
- For foreign SaaS subscriptions paid by corporate card (for example OpenAI, AWS, Figma), VAT-registered companies should choose reverse-charge VAT code `86` (`25 %`, «snudd avregning»). For foreign hotel/restaurant receipts, use VAT code `0`.
- Posted vouchers in journal `KORT` are permanent and follow Norwegian bookkeeping law; inspect them via the «Bilag …» badge link into the bilagsregister.

## Related

- [Book foreign software and reverse-charge VAT](https://myntos.no/llms/help/payments/book-foreign-software-and-reverse-charge-vat.md)
- [Import a payment-service settlement (Vipps, Stripe, Klarna, Zettle, SumUp, Shopify)](https://myntos.no/llms/help/payments/import-payment-settlement.md)
- An agent with a key can reconcile cards through the API: [myntos-firmakort](https://myntos.no/llms/skills/myntos-firmakort.md)
