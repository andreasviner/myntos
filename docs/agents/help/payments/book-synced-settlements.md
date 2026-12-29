---
title: Review and book synced webshop and POS settlements
description: How a person reviews, confirms VAT codes on, books (individually or in bulk), ignores, or restores settlements and daily sales synced from connected webshops, payment providers, and POS systems on the Oppgjør og Z-rapport page in Myntos. Use when someone asks how to book synced Shopify, WooCommerce, Stripe, Vipps, Klarna, Zettle, SumUp, or webhook settlements.
pages: /oppgjor/
skill: myntos-koblinger
---

# Review and book synced webshop and POS settlements

Settlements and daily sales synced from connected services (Stripe, Shopify, WooCommerce, Vipps MobilePay, Klarna, Zettle, SumUp, or a custom signed webhook) land in the «Synkroniserte oppgjør» tab on «Oppgjør og Z-rapport» (`https://myntos.no/oppgjor/?fane=synkronisert`). Each event is deduplicated automatically and shown with exact Debit/Credit lines before posting as an immutable voucher in journal `BILAG`.

## They might ask

- «Hvordan bokfører jeg synkroniserte oppgjør fra Shopify, Stripe eller WooCommerce?»
- «Hvor finner jeg oppgjør som ble hentet automatisk fra nettbutikken eller kassen?»
- «Hvorfor står et oppgjør som Trenger gjennomsyn?»
- «Hvordan bokfører jeg alle klare oppgjør på en gang?»
- "How do I review and book synced webshop or POS settlements in Myntos?"

## Before they start

- Connect at least one provider under «Innstillinger for selskapet» -> «Tilkoblinger» -> «Nettbutikk, betaling og kassasystem» ([Connect a webshop, payment provider, or POS system](https://myntos.no/llms/help/company-and-access/connect-webshop-or-pos.md)).
- They need the role «Medlem», «Regnskapsfører», «Administrator», or «Eier» to sync or book. A «Leser» or «Revisor» sees a read-only notice and can still open previews without booking.

## Steps

1. Open «Mer» in the top menu → «Oppgjør og Z-rapport» (`https://myntos.no/oppgjor/`). If there are open synced events waiting, the «Synkroniserte oppgjør» tab opens automatically (showing the waiting count badge).
2. Optionally press «Synkroniser nå» to fetch the latest settlements or daily sales immediately, or filter by status («Venter på bokføring», «Trenger gjennomsyn», «Bokført», «Ignorert», «Alle oppgjør») and connection («Alle tilkoblinger»).
3. Press «Vis forhåndsvisning» on an event row to inspect «Bruttosalg», «Refusjoner», «Gebyrer (mva-fritt)», «Netto oppgjør», any warnings, and the exact Debit/Credit voucher lines.
4. If an event is flagged «Trenger gjennomsyn» because VAT is missing or conflicts with the company's MVA registration, choose the right Norwegian SAF-T VAT code (`3` 25 %, `31` 15 %, `33` 12 %, `5` 0 % fritatt, `6` 0 % utenfor mva-loven, `52` 0 % eksport, or `0` for non-VAT companies) under the highlighted «Bekreft mva-kode før bokføring» dropdown. The voucher preview recalculates immediately.
5. Press «Bokfør bilag» to post the balanced voucher into journal `BILAG`. A green confirmation box shows the voucher number and a link «Åpne i bilagsregisteret».
6. To book multiple clean events at once, press «Bokfør alle klare» in the toolbar. Events that need review or carry warnings are skipped automatically so nothing ambiguous is ever posted without checking.
7. If an event was already booked manually (for example via CSV import) or is a test transaction, expand it and press «Ignorer». You can view ignored events under the «Ignorert» filter and press «Gjenopprett til kø» at any time.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang til dette regnskapet…» | Role is «Leser» or «Revisor» | Ask a «Medlem», «Regnskapsfører», «Administrator», or «Eier» to book the settlement |
| «Bokfør bilag» is disabled inside the preview | Missing or conflicting VAT code, non-NOK currency, or imbalance | Read the yellow warning box; select the right VAT code for every flagged sales line so the preview turns ready |
| «Ingen nettbutikk, betalingsformidler eller kassasystem er koblet til ennå.» | No third-party connection is configured yet | Press «Koble til tjeneste →» to add one under «Tilkoblinger» |
| Period lock or closed financial year error | The event date is inside a locked month or closed year | Unlock the month under «Periodelås og hendelseslogg» or ignore the historical event if already booked |

## Good to know

- **Opt-in auto-posting:** By default, synced events wait in «Synkroniserte oppgjør» for human review. An owner or administrator can turn on automatic booking per connection under «Tilkoblinger», and even then Myntos holds any event with missing/conflicting VAT, non-NOK currency, warnings, or a locked period in this queue.
- **No duplicate vouchers:** Every external event ID is deduplicated per connection, so re-syncing or retrying a webhook never creates a second entry.
- **Immutable ledger & primary documentation:** Posted vouchers in `BILAG` cannot be edited or deleted. Open «Åpne i bilagsregisteret» (`/bilag/`) to inspect or reverse a posted settlement. Keep original Z-reports (from a cash register compliant with kassasystemlova) or provider payout statements for five years as required by bokføringsloven § 13, or attach them directly to the booked voucher.

## Related

- [Connect a webshop, payment provider, or POS system](https://myntos.no/llms/help/company-and-access/connect-webshop-or-pos.md)
- [Import a payment-service settlement (Vipps, Stripe, Klarna, Zettle, SumUp, Shopify)](https://myntos.no/llms/help/payments/import-payment-settlement.md)
- [Book a daily cash settlement (Z-report)](https://myntos.no/llms/help/payments/book-daily-cash-z-report.md)
- An agent with a key can sync, preview, and book these events through the API: [myntos-koblinger](https://myntos.no/llms/skills/myntos-koblinger.md)
