---
title: Book equipment under and over 30 000 kr (expense vs. fixed asset)
description: How to decide whether a computer, phone, tool, or machine should be expensed immediately (6540/6551 under 30 000 kr ex. VAT) on /kontantstrom/ or capitalized on 12xx and registered under Anlegg og avskrivning (/anlegg/) at 30 000 kr or more. Use when someone asks how to book a PC, Mac, phone, or equipment purchase in Myntos.
pages: /kontantstrom/ /anlegg/
skill: myntos-kontantstrom
---

# Book equipment under and over 30 000 kr (expense vs. fixed asset)

In Norwegian bookkeeping and tax rules (skatteloven § 14-40, threshold increased
from 15 000 kr to **30 000 kr** from income year 2024), whether you expense a
piece of equipment immediately or capitalize and depreciate it depends on its
cost **ex. VAT** (or incl. VAT if you do not have VAT deduction) and expected
useful life.

## They might ask

- «Hvordan bokfører jeg kjøp av PC, Mac, mobil eller verktøy under 30 000 kr?»
- «Når må jeg føre utstyr som driftsmiddel i anleggsregisteret (over 30 000 kr)?»
- «Gjelder 30 000-kronersgrensen med eller uten mva?»
- «Hvilken konto skal jeg bruke for datautstyr og kontormaskiner?»
- "Should I expense a laptop or register it as a fixed asset in Myntos?"

## Before they start

- Check the **cost basis** of the item:
  - If your company is **VAT-registered** with deduction right, compare the
    price **ex. VAT** against `30 000 kr`.
  - If your company is **not VAT-registered** (or the purchase has no VAT
    deduction), compare the full price **incl. VAT** against `30 000 kr`.
- Items bought together that form one single functional unit (for example a
  desktop workstation + required monitor/dock bought together as one setup, or
  connected machinery) are assessed together.

## Steps

### Equipment under 30 000 kr (or useful life under 3 years): expense directly

1. Open «Bokfør» (`https://myntos.no/kontantstrom/`), or
   «Leverandørfakturaer» (`/leverandorfaktura/`) if unpaid.
2. Upload the receipt/invoice.
3. Choose an expense account under `65xx`:
   - **`6551` Datautstyr** (laptops, monitors, keyboards, mobile phones, IT
     hardware under 30 000 kr)
   - **`6540` Inventar** (office chairs, desks, shelves under 30 000 kr)
   - **`6500` / `6510` Verktøy og håndverktøy** (tools and workshop equipment
     under 30 000 kr)
4. Select the matching VAT code (typically 25 % domestic purchase) and book the
   voucher. The full cost is expensed in the current year.

### Equipment at 30 000 kr or more AND useful life ≥ 3 years: capitalize

1. Book the purchase on «Bokfør» (`/kontantstrom/`) or «Leverandørfakturaer»
   (`/leverandorfaktura/`) using a **balance-sheet asset account** (`12xx`)
   instead of `65xx`:
   - **`1280` Kontormaskiner** (computers, servers, printers; tax saldogruppe
     `a`, 30 %)
   - **`1250` Inventar** (office furniture, fittings; saldogruppe `d`, 20 %)
   - **`1200` Maskiner og anlegg** (production machinery; saldogruppe `d`, 20 %)
   - **`1230` Biler / varebiler** (vehicles; saldogruppe `c` or `d`)
2. Open «Anlegg og avskrivning» (`https://myntos.no/anlegg/`), press «Registrer
   driftsmiddel», and register the same asset with its «Saldogruppe», «Konto»,
   «Levert» date, and «Kostpris» (ex. VAT if deductible).
3. Depreciate the asset annually (or monthly via «Lineær månedlig avskrivning»)
   on `/anlegg/` rather than expensing it all on day one.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Bought a laptop for 32 000 kr incl. VAT (= 25 600 kr ex. VAT) in a VAT-registered company | The 30 000 kr limit is tested **ex. VAT** when you have VAT deduction | 25 600 kr is under 30 000 kr, so you can expense it directly on `6551` with 25 % input VAT |
| Bought a laptop for 32 000 kr incl. VAT in a non-VAT-registered company | Without VAT deduction, VAT is part of your cost price (`kostpris`) | 32 000 kr is ≥ 30 000 kr, so capitalize on `1280` and register it under `/anlegg/` |

## Good to know

- Software subscriptions (`6810` Datakostnad og programvare) and
  repairs/maintenance (`6600`–`6620`) are operating costs, not fixed assets,
  regardless of amount.
- Direct expensing under 30 000 kr is never lost if your business has low
  income in the purchase year: any resulting tax loss carries forward without
  time limit under skatteloven § 14-6 (`fremførbart underskudd`).
- When you later sell or scrap a capitalized asset, record both the sale payment
  and the disposal («Avgang») under «Anlegg og avskrivning» (`/anlegg/`).

## Related

- [Register a fixed asset](https://myntos.no/llms/help/opening-balance-and-year-end/register-a-fixed-asset.md)
- [Set up linear accounting depreciation vs. tax saldo depreciation](https://myntos.no/llms/help/opening-balance-and-year-end/set-up-accounting-depreciation-vs-tax-saldo.md)
- [Record a payment from a receipt](https://myntos.no/llms/help/payments/record-a-payment-from-a-receipt.md)
- An agent with a key can book purchases through the API:
  [myntos-kontantstrom](https://myntos.no/llms/skills/myntos-kontantstrom.md)
