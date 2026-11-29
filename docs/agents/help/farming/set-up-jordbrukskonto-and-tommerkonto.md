---
title: Set up jordbrukskonto, tømmerkonto and jordbruksfradrag
description: How a sole-proprietor farm (ENK) with the landbruk add-on configures jordbrukskonto (§ 14-82), tømmerkonto (§ 14-81), and jordbruksfradrag (§ 8-1) with optional spouse split on the Buskap og lager page so they are included automatically in the næringsspesifikasjon and skattemelding on /skattemelding/. Use when someone asks about jordbrukskonto, tømmerkonto, jordbruksfradrag or ektefellefordeling in Myntos.
pages: /buskap/ /skattemelding/
skill: myntos-landbruk-arsoppgjor
---

# Set up jordbrukskonto, tømmerkonto and jordbruksfradrag

Sole-proprietor farms (ENK) can level out taxable farm and forestry income
across years using `jordbrukskonto` (skatteloven § 14-82, from income year 2025)
and `tømmerkonto` (skatteloven § 14-81), and claim `jordbruksfradrag`
(skatteloven § 8-1) with an optional split between the owner and spouse. These
are tax-return cards only: saving them posts no bookkeeping voucher, and Myntos
includes them automatically in the ENK næringsspesifikasjon and personal
skattemelding XML when checking and filing on `/skattemelding/`.

## They might ask

- «Hvordan legger jeg inn jordbrukskonto i Myntos?»
- «Hvor fyller jeg ut tømmerkonto for skogbruket?»
- «Hvordan regner Myntos ut jordbruksfradrag og ektefelleandel?»
- «Kommer jordbrukskonto og tømmerkonto med i skattemeldingen?»
- "How do I configure jordbrukskonto, tømmerkonto and jordbruksfradrag for an ENK farm?"

## Before they start

- The company must be an enkeltpersonforetak (`ENK`) with the farming add-on
  «Landbruk» enabled ([Turn on farming](https://myntos.no/llms/help/farming/turn-on-farming.md)).
  An aksjeselskap (`AS`) cannot use these cards; the page explains this.
- Anyone can read the card; saving changes needs the role «Medlem» or higher.
- Have last year's closing balances for `jordbrukskonto` and `tømmerkonto` ready
  the first year you use them in Myntos. From the second year, Myntos carries
  forward the prior year's closing balance automatically.

## Steps

1. Open «Kontoplan», press «Buskap og lager» in the «Landbruk» card
   (`https://myntos.no/buskap/`), and scroll to the card «Jordbrukskonto,
   tømmerkonto og jordbruksfradrag» (or open `/buskap/#skattekort` directly from
   the summary card on `/skattemelding/`).
2. Choose «Regnskapsår» at the top right.
3. Check «Driftsenhet» (defaults to the farm's name) and enter the 4-digit
   «Kommunenummer (4 siffer)».
4. For **Jordbrukskonto (skatteloven § 14-82)**:
   - Tick «Bruk jordbrukskonto i næringsspesifikasjonen for dette året».
   - Enter «Inngående saldo (kr)» and «Overført fra årets jordbruksdrift (kr)».
   - Leave «Sats for inntekts-/fradragsføring (%)» at the statutory default
     (at least 85 % in 2025, 80 % from 2026 on a positive basis; at most 85 % /
     80 % on a negative basis) or enter a valid rate within the shown bounds.
5. For **Tømmerkonto (skatteloven § 14-81)**:
   - Tick «Bruk tømmerkonto i næringsspesifikasjonen for dette året».
   - Enter «Inngående saldo (kr)» and «Overført fra skogbruk (kr)».
   - Enter «Sats for inntekts-/fradragsføring (%)» within the statutory range
     (at least 20 % when positive basis is 30 000 kr or more; 100 % when
     positive and under 30 000 kr).
6. For **Jordbruksfradrag (skatteloven § 8-1)**:
   - Keep «Vilkår for jordbruksfradrag er oppfylt» ticked if the farm meets the
     statutory conditions.
   - Leave «Overstyrt grunnlag (valgfritt, kr)» blank to estimate from the
     booked farm result, or enter a qualifying income basis manually.
   - Set «Ektefelleandel (%)» (0-100, defaults to `0`) if the farm income and
     deduction are split with a spouse.
7. Press «Lagre skattekort». The card immediately displays computed closing
   balances, tax effects, and the estimated `jordbruksfradrag` split.
8. Open «Skattemelding» (`https://myntos.no/skattemelding/`) for the same year.
   The card «Jordbrukskonto, tømmerkonto og jordbruksfradrag» summarises the
   active cards, «Eierandel (%)» in the check form defaults to the owner's
   share from the spouse split, and the cards are included automatically when
   checking and sending to Skatteetaten.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Jordbrukskonto, tømmerkonto og jordbruksfradrag gjelder bare enkeltpersonforetak (ENK).» | The company's organisation form is not ENK | These tax equalisation cards only exist for ENK under Norwegian tax law |
| «Jordbrukskonto gjelder først fra inntektsåret 2025» | «Bruk jordbrukskonto» was ticked for a year before 2025 | Untick «Bruk jordbrukskonto» for years before 2025 (tømmerkonto still works) |
| Rate rejected when saving | The chosen percentage is outside the statutory limits for the basis sign and threshold | Check the permitted interval shown in the hint under the section and adjust the percentage |

## Good to know

- For 2025, `jordbruksfradrag` is 95 800 kr + 38 % of qualifying income above
  95 800 kr up to a maximum of 200 850 kr. For 2026, it is 99 600 kr + 38 % up
  to 208 900 kr.
- Myntos sends the non-derived inputs (`inngaaendeVerdi`, transferred share,
  chosen rate, and `vilkaarForJordbruksfradragErOppfylt`) to Skatteetaten, which
  computes the final tax assessment in the validation step.

## Related

- [Count livestock and stock at year end](https://myntos.no/llms/help/farming/count-livestock-and-stock.md)
- [See what the tax return will say](https://myntos.no/llms/help/tax-return/see-the-tax-return.md)
- [Check the tax return with Skatteetaten](https://myntos.no/llms/help/tax-return/check-the-tax-return-with-skatteetaten.md)
- An agent with a key can read and update these cards through the API:
  [myntos-landbruk-arsoppgjor](https://myntos.no/llms/skills/myntos-landbruk-arsoppgjor.md)
