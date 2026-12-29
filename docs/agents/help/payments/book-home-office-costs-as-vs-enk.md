---
title: Book home office costs (AS vs. ENK)
description: How to book home office rent or standard deduction (hjemmekontor) properly in Myntos depending on whether the company is an AS (written rental agreement, account 6300, no VAT) or an ENK (standard deduction on 6300 / 2050 or 2060 at year-end). Use when someone asks how to book hjemmekontor in AS or ENK.
pages: /kontantstrom/ /manuelt-bilag/
skill: myntos-kontantstrom
---

# Book home office costs (AS vs. ENK)

Norwegian tax rules treat a home office (`hjemmekontor`) very differently in an
**AS** versus an **ENK**. The key rule in both forms is that the room must be a
**dedicated room used exclusively for the business** (not a corner of the living
room or bedroom), and residential home office rent is **without VAT**.

## They might ask

- «Hvordan bokfører jeg hjemmekontor i et AS?»
- «Hvordan fører jeg standardfradrag for hjemmekontor i et ENK?»
- «Er det mva på leie av hjemmekontor?»
- «Hvilken konto skal jeg bruke for hjemmekontor i Myntos?»
- "How do I book home office expenses for an AS or ENK in Myntos?"

## Before they start

- Verify that the room qualifies as a genuine dedicated business space (exclusively
  used for work, separate from living quarters).
- **For an AS:** Draw up a simple written rental agreement (`leieavtale`)
  between the owner (personally) and the AS stating the room, square meters,
  monthly rent at **market value** (`markedsleie`), and payment terms.
- **For an ENK:** You cannot pay yourself market rent; instead you claim either
  Skatteetaten's annual standard deduction (`standardfradrag`, updated yearly in
  skatteloven/FSFIN) or documented proportional actual costs.

## Steps

### In an AS (monthly rent to the owner)

1. Transfer the agreed monthly market rent from the company's bank account
   (`1920`) to the owner's personal bank account (for example on the 1st of each
   month).
2. Open «Bokfør» (`https://myntos.no/kontantstrom/`) and book the bank
   payment (attach the rental agreement or a monthly rent receipt/note):
   - **Debit:** `6300 Leie lokaler`
   - **Credit:** `1920 Bankinnskudd`
   - **VAT:** `0 %` / no VAT (renting real estate from a private person is exempt
     from VAT).
3. If the owner owns the home personally and lets out a small dedicated office
   within their own residence at market rent, check Skatteetaten's rules for
   tax-free rental income (less than 50 % of the home's rental value).

### In an ENK (annual standard deduction at year-end)

1. Because an ENK owner and the business are the same legal person, do **not**
   transfer rent from bank account to yourself as a salary or invoice.
2. At year-end (before running «Årsavslutning»), open «Manuelt bilag»
   (`https://myntos.no/manuelt-bilag/`).
3. Post one manual voucher dated `31.12` for Skatteetaten's current annual
   standard deduction for a dedicated home office (or your documented actual
   share of electricity/heating/insurance if you own the home and claim actual
   costs instead of the standard deduction):
   - **Debit:** `6300 Leie lokaler` (or `6395` / `6300` with clear text
     `Hjemmekontor standardfradrag <år>`)
   - **Credit:** `2050 Annen egenkapital` (or `2060 Privatkonto`; companies that
     added `2055` on `/kontoplan/` may use `2055`. Equity account, no bank
     movement needed)
   - **VAT:** `0 %` (no VAT).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Unsure whether to claim VAT on home office rent or home electricity | Private residential rent has no VAT, and input VAT on private housing costs is generally non-deductible | Book home office costs with **0 % VAT** (no VAT deduction) |
| Paid personal internet or mobile bill partly used at home | Electronic communication (`ekom`: mobile + home broadband) has its own tax rule (`sjablongregel` / `6900`) separate from home office rent | Book work mobile/broadband on `6900 Telefon` / `6905 Bredbånd` and remember the annual `ekom` tax benefit (4 392 kr cap) if the company pays a private subscription |

## Good to know

- If an AS sets the rent **above** local market value for a single office room,
  Skatteetaten can reclassify the excess as taxable salary or dividend. Keep a
  short note showing comparable local office rent per m².
- You can only claim a home office deduction in an ENK for months when you
  actually had a dedicated room used solely for business.

## Related

- [Post a manual voucher](https://myntos.no/llms/help/opening-balance-and-year-end/post-a-manual-voucher.md)
- [Book an owner outlay or private withdrawal](https://myntos.no/llms/help/payments/book-an-owner-outlay-or-private-withdrawal.md)
- [Make year-end adjustments](https://myntos.no/llms/help/opening-balance-and-year-end/make-year-end-adjustments.md)
- An agent with a key can book payments through the API:
  [myntos-kontantstrom](https://myntos.no/llms/skills/myntos-kontantstrom.md)
