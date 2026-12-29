---
title: Interpret the 90-day cash flow forecast
description: How a person switches horizons (30/60/90/180 days), toggles recurring invoices, payroll, and VAT estimates, reviews Forfalte poster, and filters Forventede bevegelser on /likviditet/. Use when someone asks how to read the likviditetsprognose or why expected bank balance drops.
pages: /likviditet/
skill: myntos-likviditet
---

# Interpret the 90-day cash flow forecast

«Likviditetsprognose» (`/likviditet/`) starts from your current bank and cash
balance in the ledger and projects expected inflows and outflows over 30, 60, 90,
or 180 days so you can spot cash crunches early before payroll, VAT, or supplier
bills fall due.

## They might ask

- «Hvordan leser jeg likviditetsprognosen i Myntos?»
- «Hvilke tall tas med i 90-dagersprognosen på /likviditet/?»
- «Hvorfor viser likviditetsprognosen negativ saldo neste måned?»
- «Hvordan ser jeg forfalte fakturaer som påvirker likviditeten?»
- "How do I read and filter the cash flow forecast in Myntos?"

## Before they start

- Any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier») can view `/likviditet/`.
- The accuracy of the starting balance depends on up-to-date bank bookkeeping
  (`1920`) and current customer and supplier invoices (`1500` / `2400`).

## Steps

1. Open `https://myntos.no/likviditet/` from «Analyse» or the «Mer» menu.
2. Pick the horizon at the top: «30 dager», «60 dager», «90 dager», or «180
   dager», and switch the chart grouping between «Per uke» and «Per måned».
3. Toggle which scheduled estimates to include:
   - «Faste fakturaer» (upcoming runs of recurring customer invoices).
   - «Lønn, skattetrekk og AGA» (estimated monthly payroll payouts, withholding
     tax, and employer contributions).
   - «Merverdiavgift (MVA)» (upcoming bi-monthly, monthly, or annual VAT
     settlements).
4. Read «Viktig om likviditeten» for any warnings about low or negative
   projected balances, and expand «Forfalte poster» to inspect overdue customer
   or supplier items that are not yet paid.
5. Scroll to «Forventede bevegelser» and use «Filtrer kategori» («Alle
   kategorier», «Kundefordring», «Leverandørgjeld», «Fast faktura», «MVA»,
   «Lønn», «Forskuddstrekk», «Arbeidsgiveravgift») to see each expected movement
   and the running «Forventet saldo».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Starting balance does not match actual bank balance | Recent bank transactions have not been booked yet | Import the bank file on «Bankavstemming» (`/bank/`) or book recent payments on «Bokfør» (`/kontantstrom/`) |
| Expected balance drops sharply on a single date | A large supplier invoice, VAT termin, or tax withholding (`skattetrekk`/`AGA`) falls due that day | Filter «Forventede bevegelser» by category to pinpoint the exact «Kilde» and date |
| Old paid invoices still appear under «Forfalte poster» | Payment was booked directly as a payment without marking the customer or supplier invoice as paid | Register the payment against the invoice on `/faktura/` or `/leverandorfaktura/` so open items clear |

## Good to know

- «Likviditetsprognose» is a read-only planning tool; toggling checkboxes or
  horizons never changes your accounting ledger.
- Check «Forfalte poster» regularly: overdue customer invoices inflate expected
  cash only if the customer actually pays; send a reminder («Purring») on
  `/faktura/` when needed.

## Related

- [Cash flow forecast](https://myntos.no/llms/help/reports/cash-flow-forecast.md)
- [Check customer and supplier open items](https://myntos.no/llms/help/reports/check-customer-and-supplier-open-items.md)
- [Send a payment reminder](https://myntos.no/llms/help/invoices/send-a-payment-reminder.md)
- An agent with a key can fetch the forecast through the API:
  [myntos-likviditet](https://myntos.no/llms/skills/myntos-likviditet.md)
