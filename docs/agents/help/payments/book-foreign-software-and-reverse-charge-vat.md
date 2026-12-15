---
title: Book foreign software subscriptions and reverse-charge VAT
description: How a person books foreign SaaS, cloud, AI, and digital services (e.g. Figma, AWS, OpenAI, Adobe, Microsoft) with reverse-charge VAT (omvendt avgiftsplikt, SAF-T code 86/87) on /kontantstrom/ or /leverandorfaktura/, both for VAT-registered and non-VAT-registered companies. Use when someone asks how to book foreign software or SaaS in Myntos.
pages: /kontantstrom/ /leverandorfaktura/ /mva/
skill: myntos-kontantstrom
---

# Book foreign software subscriptions and reverse-charge VAT

When a Norwegian business buys remotely delivered services (`fjernleverbare
tjenester`) such as software subscriptions, cloud hosting, domains, AI APIs, or
digital ads from a foreign supplier outside Norway, the foreign invoice normally
shows **0 % VAT** («Reverse charge»). Under mval. § 3-30, the Norwegian buyer
must calculate Norwegian 25 % VAT through reverse charge (`omvendt
avgiftsplikt`).

## They might ask

- «Hvordan bokfører jeg programvare fra utlandet (Figma, AWS, OpenAI, Google, Adobe)?»
- «Hvilken konto og mva-kode skal jeg bruke for utenlandsk SaaS og lisenser?»
- «Hva gjør jeg hvis jeg ikke er mva-registrert og kjøper programvare fra utlandet?»
- «Hva betyr omvendt avgiftsplikt på kjøp av tjenester fra utlandet?»
- "How do I book foreign software subscriptions with reverse-charge VAT in Myntos?"

## Before they start

- Check whether the foreign invoice actually charged **Norwegian VOEC/MVA**
  (some large vendors have a Norwegian org.nr. ending in `MVA` and charge 25 %
  Norwegian VAT; in that case treat it as a normal domestic 25 % purchase, NOT
  reverse charge).
- Know whether your company is registered in Merverdiavgiftsregisteret, because
  the VAT code differs for VAT-registered vs. non-VAT-registered companies.

## Steps

### Paid by company card («Betaling» on `/kontantstrom/`)

1. Open `https://myntos.no/kontantstrom/`.
2. Upload the PDF receipt/invoice (or press «Ingen bilag? Fyll inn manuelt»).
3. Enter the NOK amount actually charged on the bank statement (or choose the
   invoice currency so Myntos converts it) and choose the expense category for
   software/IT, typically account **`6420` Leie datasystemer** (SaaS / cloud
   subscriptions) or **`6553` Programvare** (purchased software licences).
4. Pick the reverse-charge VAT code for foreign services:
   - **VAT-registered company with full deduction right:** Use reverse-charge
     service purchase with deduction (**SAF-T code `86`**). Output 25 %
     VAT and input 25 % VAT are calculated automatically on top of the invoice
     amount and offset each other to `0 kr` net payable, while both lines appear
     correctly on the MVA-melding. Leave «Faktisk mva-beløp» blank (or `0` in
     Excel import).
   - **VAT-registered company without deduction right (exempt activity):** Use
     reverse-charge without deduction (**SAF-T code `87`**): 25 % VAT is added
     to your cost and paid on the MVA-melding.
   - **Non-VAT-registered company:** If your total purchases of foreign
     remotely delivered services exceed **2 000 kr ex. VAT in a quarter**, use
     **SAF-T code `87`** (or `89` for low-rate services), file a quarterly
     «Omvendt avgiftsplikt» VAT return on `/mva/`, and pay 25 % VAT (mval. § 3-30).
5. Verify the suggested Debit/Credit lines and save the voucher.

### Unpaid foreign invoice («Leverandørfakturaer» on `/leverandorfaktura/`)

1. Open `https://myntos.no/leverandorfaktura/` under «Registrer
   leverandørfaktura».
2. Select the foreign supplier, enter the NOK amount (ex. VAT, same as invoice
   total when 0 % foreign VAT), pick account `6420` or `6553`, and choose the
   reverse-charge VAT code (`86` or `87`).
3. Press «Registrer leverandørfaktura» and record the bank payment when paid.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Foreign invoice includes foreign local VAT (e.g. 19 % German MwSt or 25 % Swedish moms) | You did not provide your Norwegian org.nr. to the vendor, or the vendor billed B2C | Foreign VAT can NEVER be deducted on a Norwegian MVA-melding; ask the vendor to reissue with 0 % reverse charge using your Norwegian org.nr., or book the full amount paid (including foreign VAT) as cost without Norwegian input VAT deduction |
| Company is NOT VAT-registered and bought > 2 000 kr of foreign SaaS in one quarter | Non-VAT-registered businesses still owe quarterly reverse-charge VAT over the 2 000 kr/quarter threshold | On `/mva/`, switch «Meldingstype» to «Omvendt avgiftsplikt» (quarterly) and file the return for that quarter |

## Good to know

- Typical accounts for foreign digital services: `6420` Leie datasystemer
  (monthly/annual SaaS, hosting, AI tools), `6553` Programvare, `7320`
  Reklamekostnad (Meta/Google Ads, also reverse charge!).
- Always keep the invoice PDF showing supplier name, country, date, and amount
  attached to the voucher.

## Related

- [Record a payment in a foreign currency](https://myntos.no/llms/help/payments/record-a-payment-in-a-foreign-currency.md)
- [Record a payment from a receipt](https://myntos.no/llms/help/payments/record-a-payment-from-a-receipt.md)
- [Change the VAT period or category](https://myntos.no/llms/help/vat/change-the-vat-period-or-category.md)
- An agent with a key can book payments through the API:
  [myntos-kontantstrom](https://myntos.no/llms/skills/myntos-kontantstrom.md)
