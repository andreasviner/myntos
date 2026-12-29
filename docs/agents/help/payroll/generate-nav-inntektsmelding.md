---
title: Generate and export a NAV Inntektsmelding
description: How a person fetches digital sykmeldinger and Inntektsmelding requests (forespørsler) directly from NAV, calculates the 3-month income basis (folketrygdloven § 8-28), compares with NAV A-inntekt, submits Inntektsmelding live to NAV, checks NAV validation status, or exports XML and GDPR-safe summary PDF on the Ferie og fravær page in Myntos. Use when someone asks how to fetch sykmeldinger, send inntektsmelding til NAV, or download XML/PDF in Myntos.
pages: /fravaer/
skill: myntos-fravaer
---

# Generate and export a NAV Inntektsmelding

When an employee is on sick leave beyond the 16-day employer period or starts parental, pregnancy, or family-care leave, the employer must submit an **Inntektsmelding** to NAV. Under «NAV Inntektsmelding og sykmelding» on «Ferie og fravær» (`/fravaer/`), Myntos connects directly to NAV via Altinn systembruker to fetch digital sick notes («Sykmeldinger fra NAV») and income-report requests («Forespørsler om inntektsmelding fra NAV»), compares against NAV's 3-month A-inntekt basis, submits Inntektsmelding live to NAV, and checks NAV status. Manual XML and GDPR-safe summary PDF exports always remain available as a fallback.

## They might ask

- «Hvordan sender jeg inntektsmelding direkte til NAV i Myntos?»
- «Hvordan henter jeg sykmeldinger og forespørsler fra NAV i Myntos?»
- «Hvordan sammenligner jeg månedsinntekten med A-inntekt hos NAV?»
- «Hvordan sjekker jeg om NAV har godkjent inntektsmeldingen?»
- «Hvordan lager jeg inntektsmelding til NAV og laster ned XML eller PDF?»
- «Inneholder PDF-en for inntektsmelding fødselsnummer?»
- "How do I send a NAV Inntektsmelding or fetch digital sick notes in Myntos?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator» or «Eier» to fetch from NAV, import sick notes, create or send drafts, download NAV's official sykmelding PDF, or download XML with the employee's 11-digit fødselsnummer.
- For direct NAV integration (fetching sykmeldinger/forespørsler, comparing A-inntekt, and sending directly to NAV), the company needs an approved Altinn system user with the NAV services enabled under `/organisasjon/#altinn` (see [Set up an Altinn system user (systembruker)](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md)) and its sub-unit organisation number («Virksomhetsnummer (underenhet)») configured under `/lonn/#innstillinger`.
- Post any completed monthly payroll runs under «Lønn» (`https://myntos.no/lonn/`) first so the 3-month average reflects actual reported wages. If fewer than three posted runs exist, Myntos falls back cleanly to the employee's `monthly_salary` from their employment record and explains this on the draft.

## Steps

### Fetch and import digital sykmeldinger from NAV

1. Open «Mer» → «Ferie og fravær» (`https://myntos.no/fravaer/`) and scroll to «NAV Inntektsmelding og sykmelding».
2. If the status bar shows that NAV services are missing on the Altinn system user, click «Oppdater Altinn-tilkobling» (`/organisasjon/#altinn`), expand «Avansert: endre tilganger for systembruker», select the NAV services, and approve in Altinn. If the sub-unit number is missing, click «Sett virksomhetsnummer (underenhet) under Lønn» (`/lonn/#innstillinger`).
3. Under «Sykmeldinger fra NAV», click «Hent sykmeldinger fra NAV».
4. If a sick note could not be matched automatically to an employee, pick the employee from «Velg ansatt …» on that row (or register the employee under «Lønn» first).
5. Click «Importer til fravær» to add the sick note to the absence list and statutory follow-up calendar, or click «Last ned PDF» to download NAV's official sykmelding PDF.

### Fetch NAV forespørsler, compare A-inntekt, and submit directly to NAV

1. Under «Forespørsler om inntektsmelding fra NAV», click «Hent forespørsler fra NAV».
2. On an open request («Aktiv»), pick an employee if it shows «Ikke koblet» and click «Opprett utkast». Myntos creates a pre-filled draft under «Utkast og innsendte inntektsmeldinger» using the last three posted payroll months (folketrygdloven § 8-28).
3. On the draft card, click «Sammenlign med A-inntekt» to fetch NAV's 3-month A-inntekt average and inspect any difference against Myntos's calculated income.
4. Click «Send til NAV» (or «Send endring til NAV» to send an amendment for an already submitted report) to open the inline review panel «Kontroller før innsending til NAV».
5. Check the employee, monthly income, and refund figures. Fill in «Kontaktperson», «Telefon til kontaktperson», and «Type innsending» («Ny inntektsmelding» or «Endringsmelding»). If the reported income differs from NAV's A-inntekt, expand «Avansert: årsak til avvik fra A-inntekt» and pick an optional «Årsak til endret inntekt (valgfritt)» (for example `Varig lønnsendring`, `Tariffendring`, `Bonus`, `Nyansatt`, or `Ferietrekk`).
6. Click «Bekreft og send til NAV». Submitting sends the income report directly to NAV.
7. After submission, click «Oppdater status» on the draft card to fetch NAV's latest validation status («Sendt til NAV», «Godkjent av NAV», or «Avvist av NAV»). If NAV rejects the submission, the error feedback from NAV is displayed directly on the card so the employer can correct and resend.

### Create a draft manually or export XML and PDF (manual fallback)

1. Under «NAV Inntektsmelding og sykmelding», click «Ny inntektsmelding», or click «Lag inntektsmelding» directly on a sick-leave card under «Oppfølgingskalender for sykefravær» or an absence row to prefill the employee, absence link, and first absence day.
2. Choose «Ansatt», optional «Knytt til fravær (valgfritt)», «Ytelse» (`Sykepenger`, `Foreldrepenger`, `Svangerskapspenger`, `Pleiepenger`, `Pleiepenger i livets sluttfase`, `Opplæringspenger`, or `Omsorgspenger`), and «Første fraværsdag». For sykepenger, the 16-day employer period is filled in automatically if left blank.
3. Keep «Arbeidsgiver krever refusjon fra NAV (forskutterer lønn)» ticked if the company continues paying salary and claims reimbursement from NAV, or untick it if NAV pays the employee directly. Optionally enter «Overstyrt månedsinntekt (valgfritt)» or «Bortfalt naturalytelse per måned (valgfritt)», or expand «Avansert» to enter «Kontaktperson (valgfritt)», «Telefon til kontaktperson (valgfritt)», or «NAV forespørsels-ID (valgfritt)».
4. Click «Beregn og opprett utkast». Review the calculated monthly income, calculation note, and 6G monthly cap shown on the draft card.
5. Click «Last ned XML» to save the NAV Inntektsmelding XML file for manual Altinn upload, or «Last ned PDF» for a printable summary PDF (which never prints fødselsnummer).
6. If uploaded manually outside Myntos, switch the draft's status dropdown to «Sendt manuelt til NAV» and click «Lagre status».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Direkte NAV-integrasjon er ikke aktivert i denne installasjonen. Manuell eksport av XML og PDF fungerer som vanlig.» | Maskinporten is not configured in this deployment | Use «Last ned XML» and «Last ned PDF» for manual upload in Altinn/NAV |
| Notice with «Oppdater Altinn-tilkobling» | The company's Altinn system user does not yet include the NAV services | Click «Oppdater Altinn-tilkobling», expand «Avansert: endre tilganger for systembruker», select the NAV services, and approve in Altinn |
| «Oppgi telefonnummer til kontaktperson før innsending til NAV.» | NAV requires an employer contact phone number on every submission | Enter a phone number in «Telefon til kontaktperson» in the review panel and click «Bekreft og send til NAV» |
| «Tilbakemelding fra NAV …» with badge «Avvist av NAV» | NAV rejected the submitted income report due to validation rules | Read the feedback shown on the card, create a corrected draft or update the details, and send again |

## Good to know

- Submitting an Inntektsmelding via «Bekreft og send til NAV» sends an official filing to NAV. To correct a previously submitted report, use «Send endring til NAV» with «Endringsmelding» selected.
- Under folketrygdloven § 8-10, NAV caps benefit payouts at 6G per year (`6G / 12` per month), which Myntos displays beside the draft for reference. Employers still report the full actual monthly income on the Inntektsmelding.
- If one of the three reference months was a June holiday-pay settlement with `vacation_deduction` (ferietrekk), Myntos adds the vacation deduction back so the employee's normal salary basis is preserved.
- After NAV approves the refund, record the receivable (`1579 / 5800` or `5820`) via «Opprett NAV-refusjon» on the approved absence or under «Lønn».

## Related

- [Set up an Altinn system user (systembruker)](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md)
- [Manage vacation balances, absences, and sick-leave follow-ups](https://myntos.no/llms/help/payroll/manage-vacation-and-absence.md)
- [Record NAV sick-pay and parental-leave refunds](https://myntos.no/llms/help/payroll/record-nav-refunds-and-sick-pay.md)
- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- An agent with a key can work with absences and NAV Inntektsmelding through the API (all calls to NAV wait for approval on «Godkjenning»): [myntos-fravaer](https://myntos.no/llms/skills/myntos-fravaer.md)
