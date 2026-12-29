---
title: Book advance tax (forskuddsskatt) and final tax settlement (skatteoppgjør)
description: How a person books forskuddsskatt (2540 for AS, 2060 for ENK) and previews and posts skatteoppgjør with restskatt, skatt til gode, and tax interest (8050/8150) on /avstemming/. Use when someone asks how to book forskuddsskatt, restskatt, or skatteoppgjør in Myntos.
pages: /avstemming/
skill: myntos-avstemming
---

# Book advance tax (forskuddsskatt) and final tax settlement (skatteoppgjør)

Norwegian companies pay advance tax (`forskuddsskatt`) during the year and
receive a final tax assessment (`skatteoppgjør`) from Skatteetaten the following
autumn. Both are handled cleanly under «Forskuddsskatt og skatteoppgjør» on
`/avstemming/`, with automatic Debit/Credit previews for both AS and ENK.

## They might ask

- «Hvordan bokfører jeg forskuddsskatt i et AS eller et ENK?»
- «Hvordan fører jeg skatteoppgjøret med restskatt eller penger til gode?»
- «Hvilken konto skal rentegodtgjørelse og rentetillegg fra Skatteetaten føres på?»
- «Hva er forskjellen på konto 2500 og 2540?»
- "How do I book advance tax and the final tax settlement in Myntos?"

## Before they start

- Posting vouchers requires «Medlem», «Regnskapsfører», «Administrator», or «Eier» («Leser» and
  «Revisor» can preview «Skatteoppgjør» without posting).
- The payment date or settlement date must be in an open month and open
  financial year.

## Steps

### Book advance tax («Bokfør forskuddsskatt»)

1. Open `https://myntos.no/avstemming/` and scroll to «Forskuddsskatt og
   skatteoppgjør» → «Bokfør forskuddsskatt».
2. Enter «Inntektsår», «Betalingsdato», «Betalt beløp (kr)», and optionally
   «Termin (valgfritt)» and «Bilagstekst (valgfritt)».
3. Press «Forhåndsvis bilag» to inspect the exact lines:
   - **AS:** Debit `2540 Forskuddsskatt` / Credit `1920 Bankinnskudd`.
   - **ENK:** Debit `2060 Privatkonto` / Credit `1920 Bankinnskudd` (personal
     income tax is not a business expense in an ENK).
4. Press «Bokfør forskuddsskatt».

### Preview and book final tax settlement («Bokfør skatteoppgjør»)

1. In «Bokfør skatteoppgjør», enter «Inntektsår», «Oppgjørsdato» (date on
   Skatteetaten's tax assessment), and «Fastsatt skatt (kr)».
2. Leave «Betalt forskuddsskatt, 2540 (valgfritt)» and «Tidligere avsatt skatt,
   2500 (valgfritt)» empty to let Myntos read your live ledger balances (or type
   manual amounts if needed).
3. If the assessment includes interest, fill in «Renter (kr, valgfritt)»:
   - Enter a **positive** amount for tax-free interest credit
     («rentegodtgjørelse», booked on `8050`).
   - Enter a **negative** amount for non-deductible interest charge
     («rentetillegg», booked on `8150`).
4. Optionally tick «Før betaling eller utbetaling direkte mot konto 1920 Bank i
   samme bilag» if bank payment/refund happens on the same date; leave unticked
   if the bank transfer occurs on a separate date (the net amount remains on
   `2500` until settled).
5. Press «Forhåndsvis skatteoppgjør» and verify every Debit and Credit line
   (including any adjustment to `8300` / `8301` when final assessed tax differs
   from the year-end tax accrual).
6. Press «Bokfør skatteoppgjør» to post the voucher in journal `BILAG`.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «perioden YYYY-MM er låst» | The target month is locked under «Periodelås og hendelseslogg» | Unlock the month on `/perioder/` with a reason, or verify the actual date on the tax assessment |
| Ledger `2500` or `2540` does not match Skatteetaten's notice | A prior tax payment was booked on another account (e.g. `1920`/`8300`) instead of `2540` | Check «Hovedbok» on `/regnskap/` for `2500` and `2540`, or enter the true amounts explicitly in the override fields |

## Good to know

- For an AS, `2500 Betalbar skatt` holds the tax accrued at year-end, while
  `2540 Forskuddsskatt` holds advance instalments paid during the year.
  «Bokfør skatteoppgjør» nets `2540` against `2500` and posts any difference
  automatically.
- Interest on tax assessments (`8050` rentegodtgjørelse / `8150` rentetillegg)
  is permanent tax-free income / non-deductible expense in next year's
  skattemelding.

## Related

- [Reconcile accounts and book tax settlement](https://myntos.no/llms/help/opening-balance-and-year-end/reconcile-accounts-and-tax-settlement.md)
- [Enter the tax when closing a year](https://myntos.no/llms/help/opening-balance-and-year-end/enter-the-tax-when-closing-a-year.md)
- [Check claims and payments with Skatteetaten](https://myntos.no/llms/help/overview/check-skatteetaten-claims-and-payments.md)
- An agent with a key can preview and book tax settlements through the API:
  [myntos-avstemming](https://myntos.no/llms/skills/myntos-avstemming.md)
