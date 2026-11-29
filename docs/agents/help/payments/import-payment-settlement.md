---
title: Import a payment-service settlement (Vipps, Stripe, Klarna)
description: How a person uploads a Vipps MobilePay, Stripe or Klarna CSV settlement file on the Oppgjør og Z-rapport page in Myntos, reviews gross sales, refunds, VAT-exempt fees and net payout, and books the balanced voucher. Use when someone asks how to book Vipps, Stripe or Klarna payouts or settlements.
pages: /oppgjor/
skill: myntos-oppgjor
---

# Import a payment-service settlement (Vipps, Stripe, Klarna)

Payment providers such as Vipps MobilePay, Stripe, and Klarna pay out sales net of transaction fees and refunds. Uploading their CSV settlement file on «Oppgjør og Z-rapport» reads the file deterministically, splits out VAT-free fees on account `7770`, separates net sales and output VAT (`2700`), and lets the person check every Debit/Credit line before posting an immutable voucher in journal `BILAG`.

## They might ask

- «Hvordan bokfører jeg et oppgjør fra Vipps i Myntos?»
- «Kan jeg importere CSV-oppgjør fra Stripe eller Klarna med gebyrer?»
- «Hvordan fører jeg kortgebyr og utbetaling fra Stripe riktig med mva?»
- "How do I import a Vipps, Stripe, or Klarna settlement in Myntos?"

## Before they start

- They need the role «Medlem», «Administrator» or «Eier» to book. A «Leser» or «Revisor» sees a notice at the top of the card and can still read and preview CSV files without booking.
- Download the settlement CSV in **NOK** from Vipps MobilePay, Stripe, or Klarna.
- Check that the company shown at the top right of the screen is the right one.

## Steps

1. Click the company name at the top right and open «Oppgjør og Z-rapport» (`https://myntos.no/oppgjor/`).
2. Make sure the tab «Betalingsoppgjør (Vipps / Stripe / Klarna)» is active.
3. Drop the CSV file into the upload area («Slipp CSV-fil her eller velg fil fra datamaskinen») or click it to browse.
4. Under «Leverandør», leave «Automatisk gjenkjenning (Vipps / Stripe / Klarna)» selected, or pick «Vipps MobilePay», «Stripe», or «Klarna» manually.
5. Check «MVA-kode for salg» (companies not registered for MVA only see «Kode 0: Ingen mva (ikke mva-registrert)»). Optionally choose a specific «Salgskonto» or «Gebyrkonto (mva-fritt, kode 0)» (defaults to `7770`), or type a «Valgfri bilagstekst».
6. If the payout has not reached the bank account yet, tick «Før netto til gode mot oppgjørskonto 1580 (fordring på betalingsformidler) i stedet for 1920 Bankinnskudd».
7. Press «Les fil og forhåndsvis». Myntos displays the totals («Bruttosalg», «Refusjoner», «Gebyrer (7770, kode 0)», «Netto utbetaling»), any warnings, the Debit/Credit voucher lines, and an expandable «Vis leste transaksjonslinjer fra CSV» table.
8. Check that the lines match the settlement report, then press «Bokfør oppgjør». A green confirmation card appears with the voucher number and a link «Åpne i bilagsregisteret».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang til dette regnskapet…» | Role is read-only | Ask a «Medlem», «Administrator», or «Eier» to book the settlement |
| Error saying the file format is not recognised or currency is not NOK | The CSV is not a NOK Vipps/Stripe/Klarna settlement export, or headers differ | Export the NOK settlement report from the provider and try selecting the provider manually |
| Warning about «Avvik mellom beregnet netto utbetaling og rapportert beløp» | A summary or payout row in the CSV differs from `sales - refunds - fees` | Expand «Vis leste transaksjonslinjer fra CSV» to check for extra adjustments before booking |
| Period lock or closed year error on booking | The settlement date falls in a locked month or closed financial year | Check the date; unlock the month under «Periodelås og hendelseslogg» or reopen the year under «Årsavslutning» if appropriate |

## Good to know

- Transaction fees from Vipps, Stripe, and Klarna are financial services exempt from VAT under Norwegian law, so Myntos always posts account `7770` with VAT code `0`.
- If account `1580` does not exist yet in the chart of accounts, Myntos creates it automatically with the official Skatteetaten grouping code (`1500`) upon booking.
- Posted vouchers cannot be edited or deleted. Open «Åpne i bilagsregisteret» (`/bilag/`) to inspect the voucher, or reverse it if a mistake was made.

## Related

- [Book a daily cash settlement (Z-report)](https://myntos.no/llms/help/payments/book-daily-cash-z-report.md)
- [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md)
- An agent with a key can do this through the API: [myntos-oppgjor](https://myntos.no/llms/skills/myntos-oppgjor.md)
