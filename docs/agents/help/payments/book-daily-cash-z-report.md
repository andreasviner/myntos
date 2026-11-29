---
title: Book a daily cash settlement (Z-report)
description: How a person enters a daily cash register Z-report (dagsoppgjør) by VAT rate and payment method on the Oppgjør og Z-rapport page in Myntos, checks the live balance and cash variance (kassedifferanse), previews the lines, and books the voucher. Use when someone asks how to book a Z-rapport or kassaoppgjør.
pages: /oppgjor/
skill: myntos-oppgjor
---

# Book a daily cash settlement (Z-report)

At the end of each trading day, a Norwegian cash register prints a numbered Z-report (kassasystemforskriften / bokføringsforskriften § 5-3) showing gross sales per VAT rate and totals per payment channel. Entering those totals on «Oppgjør og Z-rapport» splits net revenue and output VAT (`2700`), handles any small cash variance (`kassedifferanse` on `7790` or `3900`), and posts one balanced immutable voucher in journal `BILAG`.

## They might ask

- «Hvordan bokfører jeg dagens Z-rapport i Myntos?»
- «Hvordan fører jeg dagsoppgjør med både 25 % og 15 % mva, kontant og bankkort?»
- «Hvor fører jeg kassamanko eller kassaoverskudd i dagsoppgjøret?»
- "How do I book a daily cash Z-report (dagsoppgjør) in Myntos?"

## Before they start

- They need the role «Medlem», «Administrator» or «Eier» to book. A «Leser» or «Revisor» can preview the voucher lines but cannot post.
- Have the cash register's Z-report ready (date, Z-number, gross sales per VAT rate, and counted totals for cash, card, Vipps, or gift cards).
- Check that the company shown at the top right of the screen is the right one.

## Steps

1. Click the company name at the top right and open «Oppgjør og Z-rapport» (`https://myntos.no/oppgjor/`).
2. Click the tab «Dagsoppgjør (Z-rapport)».
3. Fill in «Oppgjørsdato», «Z-rapportnummer» (for example `Z-0042`), and an optional «Beskrivelse».
4. Under «Salg per mva-sats (brutto inkl. mva)», choose the «MVA-kode» (`3` for 25 %, `31` for 15 %, `33` for 12 %, `5` or `6` for 0 %, or `0` if not VAT-registered) and enter «Brutto beløp (inkl. mva)». Press «Legg til salgslinje» for each additional VAT rate on the Z-report.
5. Under «Betalingsmåter», enter the amount for each channel («Kontant» defaults to `1900`, «Bankkort / terminal» and «Vipps» default to `1580` or can be switched to `1920`, «Gavekort / tilgodelapp» defaults to `2900`). Press «Legg til betalingsmåte» to add more channels.
6. Check the live balance indicator below the rows: it turns green with «I balanse» when sales and payments match to the exact øre, or displays «Kassamanko» (`7790`) / «Kassaoverskudd» (`3900`).
7. If there is a cash variance, leave «Tillat kassedifferanse (manko på konto 7790 / overskudd på konto 3900)» ticked. For variances above 100 kr, write a short explanation in «Begrunnelse for kassedifferanse (påkrevd ved avvik over 100 kr)». Untick the box if you want Myntos to refuse any imbalance.
8. Press «Forhåndsvis bilag» to verify the exact Debit/Credit lines, net revenue, and `2700` output VAT.
9. Press «Bokfør dagsoppgjør». A green confirmation card appears with the voucher number and a link «Åpne i bilagsregisteret».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Balance banner shows «Kassamanko» or «Kassaoverskudd» and booking is refused | «Tillat kassedifferanse» is unticked, or the variance exceeds 100 kr without a written reason | Recount the till and check the Z-report numbers, or write a short explanation in «Begrunnelse for kassedifferanse» |
| Only «Kode 0: Ingen mva» appears in «MVA-kode» | The company is not registered for MVA on «Oppgjørsdato» | Keep code `0`; sales are booked gross to `3100` with no VAT split |
| Period lock or closed year error | «Oppgjørsdato» falls in a locked month or closed financial year | Check the date, or unlock the period under «Periodelås og hendelseslogg» if appropriate |

## Good to know

- Every revenue line carries SAF-T tax metadata (`TaxInformation`), so the MVA-melding picks up every øre of 25 %, 15 %, 12 %, and 0 % sales automatically.
- Accounts `1580` (card/payment clearing receivable) and `2900` (gift cards / customer prepayments) are created automatically with valid Skatteetaten grouping codes the first time they are used.
- Posted Z-report vouchers cannot be edited or deleted; mistakes are corrected by reversing the voucher in «Bilag» (`/bilag/`) and booking a fresh Z-report.

## Related

- [Import a payment-service settlement (Vipps, Stripe, Klarna)](https://myntos.no/llms/help/payments/import-payment-settlement.md)
- [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md)
- An agent with a key can do this through the API: [myntos-oppgjor](https://myntos.no/llms/skills/myntos-oppgjor.md)
