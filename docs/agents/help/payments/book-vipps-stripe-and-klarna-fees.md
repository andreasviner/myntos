---
title: Book Vipps, Stripe, and Klarna payouts and payment fees
description: How a person imports Vipps MobilePay, Stripe, or Klarna CSV settlement files on /oppgjor/ so gross sales, VAT, payment fees (7770, VAT-free), and net payouts (1580 or 1920) are booked accurately instead of booking net bank deposits alone. Use when someone asks how to book Vipps, Stripe, or Klarna fees in Myntos.
pages: /oppgjor/ /kontantstrom/
skill: myntos-oppgjor
---

# Book Vipps, Stripe, and Klarna payouts and payment fees

Payment providers such as **Vipps MobilePay**, **Stripe**, and **Klarna** deduct
their transaction fee before paying out the net amount to your bank account.
Under Norwegian accounting and VAT rules, you must book the **gross sale** (with
full VAT on the gross sales amount) and the **payment fee** separately (VAT-free
financial fee on `7770` / code `0`). Never book only the net deposit from the
bank statement.

## They might ask

- «Hvordan bokfører jeg oppgjør og gebyrer fra Vipps, Stripe eller Klarna?»
- «Hvorfor kan jeg ikke bare bokføre nettobeløpet som kom inn på bankkontoen fra Stripe eller Vipps?»
- «Er det mva på gebyrer fra Vipps, Stripe og Klarna?»
- «Når skal jeg bruke oppgjørskonto 1580 i stedet for 1920 Bankinnskudd?»
- "How do I book Vipps, Stripe, and Klarna settlements and fees in Myntos?"

## Before they start

- Posting settlement vouchers requires «Medlem», «Regnskapsfører», «Administrator», or «Eier».
- Download the settlement CSV report from your Vipps MobilePay portal, Stripe
  Dashboard, or Klarna Merchant Portal before opening `/oppgjor/`.

## Steps

1. Open «Mer» in the top menu → «Oppgjør og Z-rapport»
   (`https://myntos.no/oppgjor/`).
2. Upload your settlement CSV file and choose the provider («Automatisk
   gjenkjenning (Vipps / Stripe / Klarna / Zettle / SumUp / Shopify)», «Vipps
   MobilePay», «Stripe», or «Klarna»).
3. Check the posting settings:
   - «MVA-kode for salg» (usually `3` for 25 % domestic sales, or the rate that
     matches what you sold).
   - «Salgskonto» (typically `3000` Salgsinntekt, avgiftspliktig).
   - «Gebyrkonto (mva-fritt, kode 0)» (typically `7770` Bank- og kortgebyr;
     payment processing fees are VAT-exempt financial services).
   - Optional «Valgfri bilagstekst».
4. Decide how the net receivable lands:
   - Tick «Før netto til gode mot oppgjørskonto 1580 (fordring på
     betalingsformidler) i stedet for 1920 Bankinnskudd» if payouts arrive in
     your bank a few days later, then match the bank deposit on `/bank/`
     against `1580` so bank reconciliation aligns to the exact bank date.
   - Leave it unticked if the CSV represents a single settled payout landing on
     `1920 Bankinnskudd` on that same date.
5. Click «Les fil og forhåndsvis».
6. Inspect «Forhåndsvisning av betalingsoppgjør» → «Bilagslinjer (debet =
   kredit)», and expand «Vis leste transaksjonslinjer fra CSV» if you want to
   verify each «Dato», «Type», «Referanse», «Brutto», «Gebyr», and «Netto».
7. Click «Bokfør oppgjør» to post the balanced voucher.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Sales were already invoiced on `/faktura/` AND paid via Vipps/Stripe | Booking the CSV as new sales on `3000` would double-count revenue | If you already issued customer invoices on `/faktura/`, mark the invoices as paid against `1580` and book only the fee (`7770`) + bank deposit (`1920`) against `1580` |
| Payout from Stripe is in EUR/USD or mixes multiple VAT rates | A single CSV preview uses one VAT code | Split mixed VAT rates or foreign-currency settlements into separate vouchers, or adjust on `/manuelt-bilag/` |

## Good to know

- Payment fees from Norwegian and foreign card/payment processors (Vipps,
  Stripe, Klarna, Nets, Zettle) are exempt financial services under mval. § 3-6,
  so they are booked with **VAT code `0`** (no reverse charge VAT either).
- Using clearing account **`1580`** makes «Bankavstemming» (`/bank/`) effortless:
  each bank deposit from Vipps/Stripe simply clears `1580` down to zero.

## Related

- [Import a payment settlement (Vipps, Stripe, Klarna)](https://myntos.no/llms/help/payments/import-payment-settlement.md)
- [Book daily cash Z-report](https://myntos.no/llms/help/payments/book-daily-cash-z-report.md)
- [Understand the bank reconciliation](https://myntos.no/llms/help/bank/understand-the-bank-reconciliation.md)
- An agent with a key can preview and post settlements through the API:
  [myntos-oppgjor](https://myntos.no/llms/skills/myntos-oppgjor.md)
