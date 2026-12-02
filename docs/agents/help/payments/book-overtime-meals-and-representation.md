---
title: Book overtime meals, internal meetings, and client representation
description: How to choose the right account and VAT rule in Myntos for overtime food (5915), internal meetings and coffee (7350/5900), and deductible vs. non-deductible client representation (7350/7360), remembering that food and catering never get VAT deduction in Norway. Use when someone asks how to book overtidsmat, bevertning, or representasjon.
pages: /kontantstrom/ /reise/
skill: myntos-kontantstrom
---

# Book overtime meals, internal meetings, and client representation

Food and drinks are among the most common traps in Norwegian bookkeeping because
three separate rules apply at once: **VAT deduction is almost never allowed** on
catering and restaurant bills (mval. § 8-3), **tax deductibility** depends on
who attended and what was served (especially alcohol), and **documentation**
must record who participated and the purpose.

## They might ask

- «Hvordan bokfører jeg overtidsmat for ansatte?»
- «Hvilken konto skal jeg bruke for kundelunsj og representasjon?»
- «Får jeg fradrag for mva på restaurant, mat eller kaffe til møter?»
- «Når er kundebevertning skattemessig fradragsberettiget (7350) vs. ikke fradragsberettiget (7360)?»
- "How do I book overtime meals and client entertainment in Myntos?"

## Before they start

- Under mval. § 8-3 (1) a–e, there is **no input VAT deduction** on catering,
  restaurant meals, or representation — always book the full gross receipt
  amount (incl. VAT) with **0 % / no VAT deduction**.
- Under bokføringsforskriften § 5-11, write **who attended** (names and company)
  and **the business purpose** on the receipt or in the voucher description
  («Beskrivelse»).

## Steps

1. Open «Betaling» (`https://myntos.no/kontantstrom/`) and upload the receipt
   (or record an employee outlay on «Reise og utlegg» `/reise/`).
2. Choose the account that matches the situation (always **no VAT deduction**):
   - **Overtime food for employees (`overtidsmat`):** Use **`5915` Overtidsmat**
     (or `5900` / `5910`) when an employee works a continuous shift of at least
     10 hours and the meal stays within Skatteetaten's tax-free limit (200 kr
     per day — check current year's rate). Tax-deductible for the company,
     tax-free for the employee.
   - **Simple internal meeting food / office coffee (`møtemat`):** Use **`5900`
     Gave / velferd / møtemat** or **`7350` Representasjon, fradragsberettiget**
     for modest food/coffee during internal meetings or board meetings.
   - **Modest client entertainment (`beskjeden kundebevertning`):** Use
     **`7350` Representasjon, fradragsberettiget** ONLY if ALL of Skatteetaten's
     conditions are met:
     - Takes place during working hours or in direct connection with business
       negotiations/demonstration.
     - Modest cost per person (within Skatteetaten's annual per-person limit).
     - No spirits (`brennevin`) or tobacco served (moderate beer/wine with food
       within the total limit is permitted).
   - **Client dinner above the limit, or with spirits:** Use **`7360`
     Representasjon, ikke fradragsberettiget**. The entire bill (not just the
     excess) becomes non-deductible for corporate tax, and Myntos carries `7360`
     automatically into permanent tax additions on `skattemelding`.
3. Write the attendees' names, company, and business purpose in the voucher
   description so the voucher passes any audit or Skatteetaten control.
4. Save the voucher.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| The receipt shows 15 % or 25 % MVA, so you wonder whether to pick a VAT code | Input VAT on catering, restaurant food, and entertainment is blocked by mval. § 8-3 | Always select **0 % / ingen mva-fradrag** and enter the full gross total from the receipt |
| Client meal exceeded the per-person limit by 50 kr | Norwegian tax rules treat the entire meal (not only the excess over the threshold) as non-deductible once the limit is exceeded | Book the whole receipt on **`7360` Representasjon, ikke fradragsberettiget** |
| Solo owner of an ENK buys lunch while working | An ENK owner is not an employee, so regular meals and overtime food for yourself are private living expenses | Do not expense your own lunch in an ENK (business travel with overnight stay or qualifying travel rules are separate) |

## Good to know

- Even when a meal is booked on `7360` (non-deductible for tax), it is still a
  legitimate company expense in the accounting result — it simply does not
  reduce taxable profit.
- Alcohol served at an internal staff party (`julebord` / `velferdstiltak`) is
  separate from client representation and is normally booked under `5900`
  velferd when reasonable and open to all employees.

## Related

- [Record an employee expense outlay (utlegg)](https://myntos.no/llms/help/travel/record-an-employee-expense-outlay-utlegg.md)
- [Record a payment from a receipt](https://myntos.no/llms/help/payments/record-a-payment-from-a-receipt.md)
- [Choose what a payment was for](https://myntos.no/llms/help/payments/choose-what-a-payment-was-for.md)
- An agent with a key can book payments through the API:
  [myntos-kontantstrom](https://myntos.no/llms/skills/myntos-kontantstrom.md)
