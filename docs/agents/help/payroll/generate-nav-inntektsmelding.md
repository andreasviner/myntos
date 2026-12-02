---
title: Generate and export a NAV Inntektsmelding
description: How a person calculates an employee's 3-month sick-pay or parental-leave income basis (folketrygdloven § 8-28) and downloads NAV Inntektsmelding XML and GDPR-safe summary PDF on the Ferie og fravær page in Myntos. Use when someone asks how to create or export an inntektsmelding til NAV in Myntos.
pages: /fravaer/
skill: myntos-fravaer
---

# Generate and export a NAV Inntektsmelding

When an employee is on sick leave beyond the 16-day employer period or starts parental or care leave, the employer must submit an **Inntektsmelding** to NAV. Under «NAV Inntektsmelding (XML og PDF)» on «Ferie og fravær» (`/fravaer/`), Myntos calculates the employee's monthly income from the last three posted monthly payroll runs (folketrygdloven § 8-28) and produces both a structured XML file and a printable summary PDF.

## They might ask

- «Hvordan lager jeg inntektsmelding til NAV i Myntos?»
- «Hvordan beregnes månedsinntekten på inntektsmeldingen?»
- «Hvor laster jeg ned XML eller PDF for inntektsmelding?»
- «Inneholder PDF-en for inntektsmelding fødselsnummer?»
- "How do I generate a NAV Inntektsmelding draft in Myntos?"

## Before they start

- They need the role «Medlem», «Administrator» or «Eier» to create or update drafts and to download XML with the employee's 11-digit fødselsnummer.
- Post any completed monthly payroll runs under «Lønn» (`https://myntos.no/lonn/`) first so the 3-month average reflects actual reported wages. If fewer than three posted runs exist, Myntos falls back cleanly to the employee's `monthly_salary` from their employment record and explains this on the draft.

## Steps

1. Open «Mer» → «Ferie og fravær» (`https://myntos.no/fravaer/`).
2. Scroll to «NAV Inntektsmelding (XML og PDF)» and click «Ny inntektsmelding» — or click «Lag inntektsmelding» directly on a sick-leave card under «Oppfølgingskalender for sykefravær» or an absence row to prefill the employee, absence link, and first absence day.
3. Choose «Ansatt», optional «Knytt til fravær (valgfritt)», «Ytelse» (Sykepenger, Foreldrepenger, Svangerskapspenger, Pleiepenger, or Omsorgspenger), and «Første fraværsdag». For sykepenger, the 16-day employer period is filled in automatically if left blank.
4. Keep «Arbeidsgiver krever refusjon fra NAV (forskutterer lønn)» ticked if the company continues paying salary and claims reimbursement from NAV, or untick it if NAV pays the employee directly. Optionally enter «Overstyrt månedsinntekt (valgfritt)» or «Bortfalt naturalytelse per måned (valgfritt)».
5. Click «Beregn og opprett utkast». Review the calculated monthly income, calculation note, and 6G monthly cap shown on the draft card.
6. Click «Last ned XML» to save the NAV Inntektsmelding XML file for manual Altinn upload, or «Last ned PDF» for a printable summary PDF (which never prints fødselsnummer).
7. Once uploaded to NAV / Altinn, switch the draft's status dropdown to «Sendt manuelt til NAV» and click «Lagre status».

## Good to know

- Under folketrygdloven § 8-10, NAV caps benefit payouts at 6G per year (`6G / 12` per month), which Myntos displays beside the draft for reference. Employers still report the full actual monthly income on the Inntektsmelding.
- If one of the three reference months was a June holiday-pay settlement with `vacation_deduction` (ferietrekk), Myntos adds the vacation deduction back so the employee's normal salary basis is preserved.
- After NAV approves the refund, record the receivable (`1579 / 5800` or `5820`) via «Opprett NAV-refusjon» on the approved absence or under «Lønn».

## Related

- [Manage vacation balances, absences, and sick-leave follow-ups](https://myntos.no/llms/help/payroll/manage-vacation-and-absence.md)
- [Record NAV sick-pay and parental-leave refunds](https://myntos.no/llms/help/payroll/record-nav-refunds-and-sick-pay.md)
- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
