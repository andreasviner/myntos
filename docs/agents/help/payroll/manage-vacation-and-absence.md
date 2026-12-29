---
title: Manage vacation balances, absences, and sick-leave follow-ups
description: How a person tracks annual vacation days (feriesaldo), updates carryover (overført ferie), registers and approves absences, monitors statutory sick-leave deadlines (day 16, week 4, week 7, week 26, week 52), and books NAV refunds on the Ferie og fravær page in Myntos. Use when someone asks about feriedager, overført ferie, sykemelding, egenmelding, oppfølgingsplan, or dialogmøte in Myntos.
pages: /fravaer/
skill: myntos-fravaer
---

# Manage vacation balances, absences, and sick-leave follow-ups

The «Ferie og fravær» page (`/fravaer/`) tracks every employee's annual vacation balance under ferieloven, manages vacation and absence approvals, tracks the 16-day employer sick-pay period (arbeidsgiverperioden), and surfaces statutory Norwegian sick-leave follow-up deadlines.

## They might ask

- «Hvordan sjekker jeg hvor mange feriedager de ansatte har igjen?»
- «Hvordan legger jeg inn overførte feriedager fra i fjor?»
- «Hvordan registrerer og godkjenner jeg ferie eller sykemelding i Myntos?»
- «Hvor ser jeg frister for oppfølgingsplan (uke 4) og dialogmøte (uke 7 / uke 26)?»
- «Hvordan oppretter jeg NAV-refusjon fra en sykemelding?»
- "How do I manage employee vacation balances and sick leave in Myntos?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator», or «Eier» to edit entitlements, register absences, and book NAV refunds. Approving or rejecting absences requires «Regnskapsfører», «Administrator», or «Eier» (`ledger:close`). «Leser» and «Revisor» can view balances and calendars.
- Employees must first be registered under «Lønn» (`https://myntos.no/lonn/`). Birth dates are used automatically to grant 31 statutory vacation days from the year an employee turns 60.

## Steps

### Check and update vacation balances

1. Open «Mer» → «Ferie og fravær» (`https://myntos.no/fravaer/`).
2. Under «Feriesaldo per ansatt», pick the holiday year in «Ferieår». Employees turning 60 or older in that year automatically receive 31 statutory days; all others receive 25 days.
3. To add carried-over vacation from last year (up to 12 working days per ferieloven § 7) or extra contractual days, click «Endre kvote» on the employee's row, fill in «Overførte dager fra i fjor (0–12)» and «Ekstra avtalte dager», and click «Lagre feriekvote».

### Register, approve, or reject an absence

1. Scroll to «Fraværsregistrering og godkjenningskø» and click «Registrer fravær».
2. Choose «Ansatt», «Type fravær» (Ferie, Egenmelding, Sykemelding, Omsorgsdager, Foreldrepermisjon, Ulønnet permisjon, or Avspasering), «Fra dato», «Til dato», and optional «Gradering (%)» (for example `50` for a 50 % graded sick note). Leave «Arbeidsdager (valgfritt overstyring)» blank to exclude weekends and Norwegian public holidays automatically.
3. Click «Lagre registrering». Overlapping active absences for the same employee are refused automatically.
4. On a pending request («Til godkjenning»), click «Godkjenn» to approve it, or «Avslå», enter «Begrunnelse for avslag», and click «Bekreft avslag».

### Follow up active sick leaves and book NAV refunds

1. Check «Oppfølgingskalender for sykefravær» at the top of the page (adjust «Per dato» and click «Oppdater» if needed) to see day 16 (arbeidsgiverperiode end), week 4 (oppfølgingsplan), week 7 (dialogmøte 1), week 26 (dialogmøte 2 with NAV), and week 52 (maksdato sykepenger).
2. Once a «Sykemelding» or «Foreldrepermisjon» with NAV-period days is approved, click «Opprett NAV-refusjon» on its row in «Fraværsregistrering og godkjenningskø» to book the receivable (`1579 / 5800` or `5820`) and employer AGA reduction (`2770 / 5400`) in journal `LONN`.

## Good to know

- Contiguous `egenmelding` and `sykemelding` spells separated by fewer than 16 calendar days automatically share the same 16-day employer period (folketrygdloven § 8-19).
- Approved absences cannot be deleted directly so audit history stays intact; use «Kanseller» instead if an approved absence without a NAV refund must be undone.

## Related

- [Generate and export a NAV Inntektsmelding](https://myntos.no/llms/help/payroll/generate-nav-inntektsmelding.md)
- [Record NAV sick-pay and parental-leave refunds](https://myntos.no/llms/help/payroll/record-nav-refunds-and-sick-pay.md)
- [Set up payroll and employees](https://myntos.no/llms/help/payroll/set-up-payroll-and-employees.md)
