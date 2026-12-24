---
title: Set up payroll, employees, tax cards and employments
description: How a person configures payroll settings (underenhet orgnr, AGA zone, feriepenger, OTP), adds employees, registers employments (arbeidsforhold), and fetches or enters tax cards (skattekort) on the Lønn page in Myntos. Use when someone asks how to set up payroll or add an employee in Myntos.
pages: /lonn/
skill: myntos-lonn
---

# Set up payroll, employees, tax cards and employments

Before running monthly payroll in Myntos, configure the company's payroll
settings, register each employee, add their employment contract
(`arbeidsforhold`), and either fetch electronic tax cards (`skattekort`) from
Skatteetaten or enter them manually. Under the 2026 Norwegian forskuddstrekk
reform, mandatory `1950 Skattetrekkskonto` is abolished and Myntos never creates
one.

## They might ask

- «Hvordan setter jeg opp lønn i Myntos?»
- «Hvordan legger jeg til en ansatt, arbeidsforhold og skattekort?»
- «Hvor legger jeg inn virksomhetsnummer (underenhet) og AGA-sone?»
- "How do I add an employee and tax card in Myntos?"

## Before they start

- They need the role «Medlem», «Administrator» or «Eier» to edit payroll
  settings, employees, employments, and tax cards («Leser» and «Revisor» can
  only view).
- Have the company's 9-digit **virksomhetsnummer (underenhet / bedriftsnummer)**
  ready from Enhetsregisteret (required for A-melding).
- To fetch electronic tax cards directly from Skatteetaten, the company needs
  an approved Altinn 3 system user covering «Skattekort til arbeidsgiver»: see
  [Set up an Altinn system user](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md).

## Steps

1. Open the company menu in the top right and click «Lønn»
   (`https://myntos.no/lonn/`).
2. Under «Lønnsinnstillinger», fill in «Virksomhetsnummer (underenhet, 9
   siffer)», choose «AGA-sone» (for example «Sone 1 (14,1 %)») and «AGA
   beregningsregel», pick «Standard feriepengesats» (10,2 %, 12,0 %, 12,5 % or
   14,3 %; 0 % only for someone ferieloven does not cover, such as an owner who
   is the only employee:
   [Understand feriepenger](https://myntos.no/llms/help/payroll/understand-feriepenger-and-holiday-pay.md)),
   choose «Standard utbetalingsdag i måneden (1-31)», and confirm
   whether «Selskapet er omfattet av OTP (obligatorisk tjenestepensjon)» applies
   (one-person AS companies with only the owner employed are normally exempt and
   can uncheck it; otherwise enter «OTP-sats (%, f.eks. 2,0 for 2 %)»). If they
   prefer entering a target total monthly withholding tax directly in payroll
   run tables instead of using «Avansert: ekstra skattetrekk», they can also
   tick «Vis eget felt for skattetrekk i lønnskjøringer» (strictly one-way:
   cannot withhold less than the official skattekort). Click «Lagre
   lønnsinnstillinger».
3. Under «Ansatte og skattekort», click «Legg til ansatt». Fill in «Fullt
   navn», «Fødselsnummer / D-nummer (11 siffer)», and optional «Ansattnummer»,
   «E-post», «Kontonummer for lønn (11 siffer, valgfritt)», «Feriepengesats
   (valgfritt overstyringsvalg)» (leave «Bruk selskapets standard» unless this
   employee needs another rate), and address. If the employee has requested standing voluntary extra tax
   withholding, expand «Frivillig ekstra skattetrekk» and enter «Ekstra beløp
   per måned (kr)» and/or «Minimum skatteprosent (%)». Click «Lagre ansatt».
4. On the employee's row, click «Arbeidsforhold» (this opens the existing
   employment for editing, or creates the first one; click «Legg til nytt
   arbeidsforhold» to add an additional contract). Fill in «Startdato» (backdate
   if you plan to register earlier months this year), «Fast månedslønn (kr)»
   (enter `0` if salary varies month to month or is hourly), «Stillingsprosent
   (%)», «Timer per uke (100 % stilling)», and search under «Yrkeskode
   (STYRK-98, Yrkeskatalogen)» by job title or 7-digit code to select the right
   occupation from Statistics Norway's Yrkeskatalogen (there is no automatic
   default; for example `1310101` is daglig leder with fewer than 10 employees
   and `1210203` is daglig leder with 10 or more). Click «Lagre arbeidsforhold».
5. Set the employee's tax card in one of two ways:
   - If the company has an approved Altinn system user, click «Hent skattekort
     fra Skatteetaten» at the top of «Ansatte og skattekort».
   - Otherwise, click «Skattekort» on the employee's row, choose
     «Skattekorttype» (`Tabellkort`, `Prosentkort`, `Frikort`, `Kildeskatt`, or
     `Mangler skattekort`), fill in «Inntektsår» and the table/rate/limit, and
     click «Lagre skattekort».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Krypteringsnøkkel for fødselsnummer (`PAYROLL_PII_ENCRYPTION_KEY`) er ikke satt opp i denne installasjonen.» | Self-hosted deployment has no Fernet key configured | Set `PAYROLL_PII_ENCRYPTION_KEY` in `.env` and restart the backend |
| «ugyldig fødselsnummer / D-nummer» | Check digits failed mod-11 validation | Re-check all 11 digits |
| «Yrkeskode (STYRK-98) må være 7 siffer» | Occupation code must be 7 digits from SSB's Yrkeskatalogen | Search by job title in «Yrkeskode (STYRK-98, Yrkeskatalogen)» and select a 7-digit code (for example `1310101` or `1210203`) |

## Good to know

- Employee fødselsnummer is encrypted at rest, always shown masked on screen,
  and never printed on payslips or annual summaries.
- If an employee has no registered tax card (`Mangler skattekort`), Myntos
  withholds 50 % tax per skattebetalingsloven § 5-5.
- An AI agent with a key can register employees and employments, but cannot set
  or change an employee's bank account number («Kontonummer for lønn»).

## Related

- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- [Submit A-melding and reconcile A07](https://myntos.no/llms/help/payroll/submit-a-melding-and-reconcile.md)
- An agent with a key can configure payroll via the API:
  [myntos-lonn](https://myntos.no/llms/skills/myntos-lonn.md)
