---
title: Book a foreign-currency supplier invoice and run year-end FX revaluation
description: How a person registers a supplier invoice in EUR, USD, GBP, SEK, DKK or another foreign currency on Leverandørfakturaer, fetches Norges Bank exchange rates, settles the payment in NOK with automatic realized FX gain (8060) or loss (8160), and runs year-end unrealized FX revaluation (valutavurdering) under regnskapsloven § 5-9. Use when someone asks how to book a foreign supplier bill, record currency gain or loss on payment, or revalue open foreign invoices at year-end.
pages: /leverandorfaktura/
skill: myntos-leverandorfaktura
---

# Book a foreign-currency supplier invoice and run year-end FX revaluation

When a foreign supplier bills in a currency other than NOK (for example EUR, USD,
GBP, SEK or DKK), Myntos converts the amounts to NOK using Norges Bank's midkurs
on the invoice date (or a manually entered rate), posts the voucher in NOK with
full SAF-T currency metadata, and tracks both the foreign balance and the NOK
carrying value on account `2400` (Leverandørgjeld). When the bill is paid from a
Norwegian bank account, any difference between the booked NOK value and the
actual NOK drawn from the bank is booked automatically to `8060` (Valutagevinst)
or `8160` (Valutatap) without VAT. At year-end, the same page lets them preview
and post unrealized FX revaluation across all open foreign customer invoices
(`1500`) and supplier invoices (`2400`).

## They might ask

- «Hvordan bokfører jeg en leverandørfaktura i EUR eller USD?»
- «Hvordan føres valutagevinst (8060) og valutatap (8160) når jeg betaler en utenlandsk regning?»
- «Hvor henter jeg valutakurs fra Norges Bank til leverandørfakturaen?»
- «Hvordan kjører jeg årsavslutning og valutavurdering per 31.12 i Myntos?»
- "How do I book a foreign-currency supplier invoice and revalue open FX balances at year-end?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator» or «Eier» to register invoices,
  record payments, or post a revaluation voucher (a «Leser» or «Revisor» can
  still view invoices and preview the year-end FX revaluation without posting).
- Check that the supplier exists under «Leverandør» (or add them inline with
  «Ny leverandør»).
- For foreign suppliers without Norwegian MVA on the bill, choose MVA code «0»
  (or the applicable reverse-charge service code if relevant).

## Steps

### Register a foreign-currency supplier invoice

1. Open «Leverandørfakturaer» (`https://myntos.no/leverandorfaktura/`).
2. Under «Registrer leverandørfaktura», fill in «Leverandør», «Fakturanummer»,
   «Fakturadato» and «Forfallsdato».
3. Change «Valuta» from `NOK (norske kroner)` to the invoice currency (for
   example `EUR (euro)` or `USD (amerikanske dollar)`).
4. Myntos automatically opens the exchange-rate panel and fetches Norges Bank's
   midkurs for «Fakturadato» into «Valutakurs» and «Kursdato». They can press
   «Hent kurs fra Norges Bank» again after changing the invoice date, or type a
   custom rate manually.
5. Under «Kostnadslinjer», enter the gross amounts in the **invoice currency**
   (for example `Beløp i EUR (inkl. mva)`), pick «Kostnadskategori» and
   «Mva-kode», optionally tag each line with an active «Prosjekt» or «Avdeling»
   dimension (when dimensions exist under «Avdelinger»), and optionally attach
   PDF/image files under «Vedlegg / bilag (valgfritt, PDF eller bilde)».
6. Press «Registrer leverandørfaktura» (or «Registrer kreditnota» for a foreign
   supplier credit note). The invoice card shows both the foreign currency
   amount, the applied exchange rate, and the NOK carrying amount on `2400`.

### Pay the invoice in NOK and book realized FX gain or loss

1. On the open foreign-currency invoice card, press «Registrer betaling» (or
   «Registrer tilbakebetaling» on a credit note).
2. Enter «Betalingsdato» and the settled amount in the invoice currency (for
   example «Beløp i EUR»).
3. In «Betalt beløp i NOK (fra bank)», enter the exact NOK amount actually drawn
   from the bank account. Myntos previews right below the form whether the
   difference will post as «Valutagevinst … føres kredit konto 8060 (mva-fritt)»
   or «Valutatap … føres debet konto 8160 (mva-fritt)».
4. Choose «Betalt via» (`Bank (1920)` or `Kontant (1900)`) and press «Bokfør
   betaling». On final settlement, `2400` zeroes out to the exact øre.

### Run year-end unrealized FX revaluation (regnskapsloven § 5-9)

1. Click «Årsavslutning: valutavurdering» at the top of «Leverandørfakturaer»
   (or scroll to the «Årsavslutning: valutavurdering» card at the bottom).
2. Check «Balansedato» (defaults to `31.12` of the current year) and press
   «Forhåndsvis valutavurdering».
3. Review the closing Norges Bank rates, the three summary cards («Urealisert
   valutagevinst (8060)», «Urealisert valutatap (8160)», «Netto valutaeffekt»),
   any warnings under «Merknader før bokføring», the table «Åpne valutaposter»
   (covering both open `1500` customer receivables and `2400` supplier payables),
   and «Bilagsforslag (debet = kredit, uten mva)».
4. Optionally enter «Valgfri bilagstekst», then press «Bokfør valutavurdering»
   and confirm. A confirmation box shows the posted voucher number and a link
   «Åpne bilaget i bilagsregisteret».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Kunne ikke hente valutakurs fra Norges Bank…» | Norges Bank's API is temporarily unavailable or has no rate around that date | Enter «Valutakurs» manually (up to 6 decimals) and register the invoice |
| «Merknader før bokføring» mentioning a locked month or closed year | «Balansedato» falls in a locked month or closed financial year | Unlock the month under «Periodelås og hendelseslogg» or reopen the year under «Årsavslutning» before posting |
| «Merknader før bokføring» mentioning an existing revaluation on the same date | A revaluation voucher has already been posted on that date | Check «Bilag» before posting again, or reverse the previous revaluation voucher first |
| «Ingen åpne kundefordringer eller leverandørfakturaer i utenlandsk valuta per valgt dato.» | No foreign-currency invoices are open on that balance date | No revaluation voucher is needed for that date |

## Good to know

- Headline totals («Ubetalt leverandørgjeld» and «Forfalt til betaling») are
  always summed in NOK so mixed-currency open payables stay directly comparable.
- Both realized (`8060`/`8160` on payment) and unrealized (`8060`/`8160` on
  year-end revaluation) FX entries are always posted without VAT (tax code `0`).
- Year-end revaluation adjusts `1500` and `2400` in NOK without marking any
  invoice as paid. To unwind a valid year-end revaluation in the new year,
  reverse it with `mode=nytt_aar` (1 January of the following year). To cancel
  a mistaken revaluation and book a corrected one on the same date (e.g. 31
  December), reverse it with `mode=rett` (same date) and then post the
  corrected revaluation.

## Related

- [Register a supplier invoice](https://myntos.no/llms/help/invoices/register-a-supplier-invoice.md)
- [Pay a supplier invoice](https://myntos.no/llms/help/invoices/pay-a-supplier-invoice.md)
- [Reverse a supplier invoice](https://myntos.no/llms/help/invoices/reverse-a-supplier-invoice.md)
- An agent with a key can do all of this through the API:
  [myntos-leverandorfaktura](https://myntos.no/llms/skills/myntos-leverandorfaktura.md)
