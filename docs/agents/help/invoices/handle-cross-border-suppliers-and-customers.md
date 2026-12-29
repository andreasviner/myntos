---
title: Handle cross-border suppliers, freelancers, and foreign customers
description: How a Norwegian company in Myntos books foreign-currency (GBP, EUR, USD) invoices from UK or international suppliers and freelance consultants with reverse-charge VAT (codes 86/87), pays abroad via PSD2 FX or pain.001, invoices foreign customers in English with 0 % export VAT (code 52), and handles FX gain/loss (8060/8160) and year-end revaluation. Use when someone asks about UK suppliers, foreign freelance consultants, cross-border invoicing, or international payments in Myntos.
pages: /leverandorfaktura/ /faktura/ /betalinger/ /mva/ /kontohjelp/
skill: myntos-leverandorfaktura
---

# Handle cross-border suppliers, freelancers, and foreign customers

A Norwegian company using Myntos can trade both ways with suppliers, freelance
consultants, and customers in the UK, EU, US, and elsewhere: booking bills in
foreign currencies (`GBP`, `EUR`, `USD`, `SEK`, `DKK`, etc.), handling
Norwegian reverse-charge VAT (`omvendt avgiftsplikt`) and 0 % export VAT,
paying foreign bills from Norway, and issuing English foreign-currency
invoices. Myntos keeps books under Norwegian accounting rules (NS 4102, NOK
ledger currency, Skatteetaten and Altinn), so it does not cover
foreign-registered companies filing VAT or accounts to foreign tax authorities
such as HMRC.

## They might ask

- «Hvordan bokfører og betaler jeg en utenlandsk konsulent eller frilanser (f.eks. i Storbritannia/GBP)?»
- «Hvordan fakturerer jeg utenlandske kunder på engelsk i GBP, EUR eller USD?»
- «Hvilken mva-kode bruker jeg på kjøp av tjenester fra utlandet og på eksport?»
- "Does Myntos support invoicing from UK suppliers or freelance consultants to Norway and paying them from Norway?"
- "Can I invoice UK or international customers in English and GBP in Myntos?"

## Before they start

- Creating supplier bills, sales invoices, or payment batches requires «Medlem», «Regnskapsfører»,
  «Administrator», or «Eier». Direct PSD2 cross-border bank payments require
  «Administrator» or «Eier» plus an active paid plan with ZTL Open Banking
  payments enabled under «Innstillinger for selskapet» → «Tilkoblinger» →
  «Bankintegrasjon» (`https://myntos.no/organisasjon/#bankintegrasjon`).
- For outgoing invoices to foreign customers, store your company bank account's
  **IBAN** and **BIC/SWIFT** under «Innstillinger for selskapet» → «Selskapet»
  (`https://myntos.no/organisasjon/#selskap`) so they appear automatically on
  foreign-currency and English invoices.
- Check whether your company is registered in Merverdiavgiftsregisteret, since
  the reverse-charge VAT code differs for VAT-registered vs. non-VAT-registered
  companies.

## Steps

### 1. Book an invoice from a UK or foreign supplier / freelance consultant

1. Open «Leverandørfakturaer» (`https://myntos.no/leverandorfaktura/`).
2. Under «Registrer leverandørfaktura», choose the supplier (or add them inline
   with «Ny leverandør» and set their country, for example `GB`), and enter
   «Fakturanummer», «Fakturadato», and «Forfallsdato».
3. Switch «Valuta» from `NOK (norske kroner)` to the invoice currency (such as
   `GBP (britiske pund)`, `EUR (euro)`, or `USD (amerikanske dollar)`). Myntos
   fetches Norges Bank's official midkurs automatically into «Valutakurs» (or
   press «Hent kurs fra Norges Bank» / type a custom rate).
4. Under «Kostnadslinjer», enter the amount in the invoice currency, pick the
   expense category (typically **«Fremmed tjeneste»** / account `6700` for
   consultants and freelancers, or `6810` for software/IT), and choose the VAT
   code:
   - **Remotely delivered services from abroad (consulting, freelance, IT,
     design, SaaS; mval. § 3-30):**
     - **VAT-registered with full deduction:** SAF-T **code `86`** (25 %
       reverse-charge VAT; output and input VAT offset to `0 kr` net and are
       reported on the MVA-melding).
     - **VAT-registered without deduction, or non-VAT-registered over
       2 000 kr/quarter:** SAF-T **code `87`** (25 % reverse-charge VAT without
       deduction). Non-VAT-registered companies file a quarterly «Omvendt
       avgiftsplikt» return on `/mva/`.
   - **Other foreign costs outside reverse charge:** SAF-T **code `0`**.
5. Attach the supplier's PDF under «Vedlegg / bilag (valgfritt, PDF eller
   bilde)» and press «Registrer leverandørfaktura».

### 2. Pay a foreign supplier from Norway

Choose whichever payment method fits your bank setup:

- **Direct cross-border FX payment (PSD2 / ZTL, paid plans):** Press «Betal i
  banken (PSD2)» on the supplier invoice under `/leverandorfaktura/` (enter the
  supplier's **IBAN** and **BIC/SWIFT** when prompted) or use «Utland / valuta»
  under «Innstillinger for selskapet» → «Tilkoblinger» → «Bankintegrasjon»
  (`/organisasjon/#bankintegrasjon`). Review the live binding FX quote (SPOT
  or forward FWD), tick the FX confirmation box, approve with BankID, and press
  «Bokfør betaling» once `Completed`.
- **ISO 20022 `pain.001` payment file (free on all plans):** Open «Betalinger»
  (`https://myntos.no/betalinger/`), tick the foreign supplier invoice under
  «Leverandørfakturaer (konto 2400)», fill in «Kontonummer eller IBAN
  (valgfritt)», «BIC/SWIFT (valgfritt)», and «Mottakerland» (for example `GB`),
  create and approve the batch, press «Last ned pain.001.xml», and upload the
  XML in your Norwegian online bank.
- **Manual bank transfer:** Pay in your online bank, then press «Registrer
  betaling» on the open invoice in `/leverandorfaktura/` (or reconcile the bank
  line on `/bank/`) and enter the exact NOK amount drawn from the bank in
  «Betalt beløp i NOK (fra bank)».

In all three flows, any difference between the booked NOK value on `2400` and
the actual NOK paid is posted automatically without VAT to **`8060`
Valutagevinst** (FX gain) or **`8160` Valutatap** (FX loss).

### 3. Invoice a UK or foreign customer in English and foreign currency

1. Open «Faktura» (`https://myntos.no/faktura/`) and select or create the
   foreign customer.
2. Under «Levering og betaling», select «Valuta» (for example `GBP`, `EUR`, or
   `USD`) and press «Hent kurs fra Norges Bank» (or let Myntos lock the
   issue-date rate automatically on issue).
3. Expand **«Avansert»** and set «Språk på faktura-PDF» to «Engelsk (English)».
   Write your line descriptions in English; mandatory Norwegian statutory
   markings and the NOK VAT restatement (§ 5-1-1 nr. 6) remain compliant.
4. For eligible exports of goods or remotely delivered services to buyers
   outside Norway (mval. § 6-21 / § 6-22), choose **0 % export VAT (SAF-T code
   `52`, account `3120`)** on each line.
5. Press «Se over fakturaen» to verify the foreign totals, NOK equivalent, and
   your IBAN and BIC/SWIFT, then press «Utsted fakturaen» (send via email /
   document link, or EHF over Peppol if the customer is registered on Peppol).
6. When the payment arrives in NOK, press «Registrer innbetaling» and enter the
   exact NOK credited to your bank account; Myntos books any FX difference
   automatically to `8060` or `8160`.

### 4. Revalue open foreign balances at year-end

At 31.12, open «Leverandørfakturaer» (`https://myntos.no/leverandorfaktura/`),
click «Årsavslutning: valutavurdering», press «Forhåndsvis valutavurdering»,
and post the unrealized FX revaluation voucher (regnskapsloven § 5-9) across
all open foreign `1500` customer receivables and `2400` supplier payables.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Foreign invoice includes local foreign VAT (for example 20 % UK VAT) | The supplier billed local VAT instead of zero-rated B2B export / reverse charge | Foreign VAT cannot be deducted on a Norwegian MVA-melding. Ask the supplier to reissue with 0 % VAT quoting your Norwegian org.nr., or book the full amount paid as cost without Norwegian input VAT deduction |
| Company is not VAT-registered, yet buys > 2 000 kr/quarter in foreign services | Non-VAT-registered businesses still owe quarterly reverse-charge VAT over 2 000 kr/quarter (mval. § 3-30) | Book the lines with code `87`, then open `/mva/`, switch «Meldingstype» to «Omvendt avgiftsplikt», and file for that quarter |
| Supplier card under `/parter/` has no IBAN/BIC field | Parties do not store bank account numbers for security reasons | Enter the supplier's IBAN and BIC/SWIFT directly when paying via «Betal i banken (PSD2)» or in the `pain.001` batch on `/betalinger/` |
| Need bookkeeping for a UK-registered Ltd company filing to HMRC | Myntos is built specifically for Norwegian companies (NS 4102, NOK ledger, Skatteetaten/Altinn) | Use Myntos for the Norwegian entity's books and a UK accounting system for the UK entity |

## Good to know

- **Remote consulting vs. on-site work in Norway:** Services performed remotely
  by a UK consultant in the UK are standard B2B service purchases (reverse
  charge code `86`, no Norwegian payroll/A-melding). If a foreign company or
  contractor performs physical work **in Norway**, check Skatteetaten's
  *Oppdrags- og arbeidsforholdsregisteret* (RF-1199) obligations separately
  outside Myntos.
- **Physical goods import:** For physical goods imported across the Norwegian
  border, book import VAT using customs declaration codes (`81`/`83` or
  `14`/`15`) instead of service code `86`; see
  [Book customs declarations and proportional VAT](https://myntos.no/llms/help/vat/book-customs-declarations-and-proportional-vat.md).
- **Reminders and write-offs on foreign invoices:** Plain payment reminders can
  be sent on foreign-currency invoices, while posting automated reminder fee /
  interest vouchers or bad-debt write-off vouchers currently supports `NOK`
  invoices only.

## Related

- [Book a foreign-currency supplier invoice and run year-end FX revaluation](https://myntos.no/llms/help/invoices/book-foreign-currency-supplier-invoice.md)
- [Book foreign software subscriptions and reverse-charge VAT](https://myntos.no/llms/help/payments/book-foreign-software-and-reverse-charge-vat.md)
- [Invoice in a foreign currency](https://myntos.no/llms/help/invoices/invoice-in-foreign-currency.md)
- [Issue an invoice or quote in English](https://myntos.no/llms/help/invoices/issue-an-invoice-in-english.md)
- [Pay bills, payroll, and VAT directly via bank (PSD2)](https://myntos.no/llms/help/bank/pay-bills-payroll-and-vat-via-psd2.md)
- [Export an ISO 20022 pain.001 payment file](https://myntos.no/llms/help/bank/export-pain001-payment-file.md)
- An agent with a key can manage foreign-currency supplier and customer
  invoices through the API:
  [myntos-leverandorfaktura](https://myntos.no/llms/skills/myntos-leverandorfaktura.md)
  and [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
