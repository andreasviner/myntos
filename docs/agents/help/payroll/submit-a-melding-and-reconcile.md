---
title: Submit A-melding, check A03 payment info, and reconcile A07
description: How a person previews a monthly A-melding (A02), downloads A02 XML or submits directly to Skatteetaten via Altinn 3 systembruker, polls A03 feedback with KID and payment due dates, reconciles A07 against ledger accounts 5000, 2600 and 2770, and imports employees, employments, payroll settings, and A07 reconciliation snapshots from Altinn A07 on the A-melding page in Myntos. Use when someone asks how to file A-melding, find KID for forskuddstrekk/AGA, reconcile A07, or import employees from Altinn A07 in Myntos.
pages: /amelding/
skill: myntos-amelding
---

# Submit A-melding, check A03 payment info, and reconcile A07

Every employer must file an A-melding (A02) by the **5th of the following
month** (shifted to the next Norwegian business day if it falls on a weekend or
public holiday). Myntos builds the A-melding from posted `LONN` payroll runs
and active employments, sends it directly to Skatteetaten via Altinn 3
systembruker (or lets you download A02 XML), fetches A03 payment details
(account `7694 05 24802`, KID, and due dates), and reconciles official A07
reports against accounts `5000`, `2600`, and `2770` down to 1 øre.

## They might ask

- «Hvordan sender jeg a-melding i Myntos?»
- «Hvor finner jeg KID og forfallsdato for forskuddstrekk og arbeidsgiveravgift?»
- «Hvordan avstemmer jeg A07 mot regnskapet?»
- «Hvordan importerer jeg ansatte og arbeidsforhold fra Altinn A07?»
- "How do I submit the A-melding, reconcile A07, or import employees from A07 in Myntos?"

## Before they start

- They need the role «Medlem», «Administrator» or «Eier» to download A02 XML,
  submit A-melding, poll A03, or fetch A07 («Leser» and «Revisor» can preview
  and read reconciliations).
- «Virksomhetsnummer (underenhet, 9 siffer)» must be saved under «Lønn» →
  «Lønnsinnstillinger», and the month's payroll run should be posted.
- For direct submission and A07 fetch, the company needs an approved Altinn 3
  system user covering «A-melding» and «A-melding avstemmingsinformasjon
  (A07)»: see
  [Set up an Altinn system user](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md).

## Steps

1. Open «A-melding» from the company menu or click «Gå til a-melding →» from
   «Lønn» (`https://myntos.no/amelding/`).
2. Under «Forhåndsvis og send a-melding», pick «År» and «Måned» and click
   «Forhåndsvis periode». Verify there are no red errors and check the
   recipients (including hourly/overtime/variable lines and any travel
   allowances included in posted payroll runs), negative `Forskuddstrekk`, and
   AGA totals (including any NAV refund AGA reduction booked in the month).
3. Click «Send a-melding til Skatteetaten» to submit directly (or click «Last
   ned A02 XML» to inspect or upload manually).
4. Under «Innsendte a-meldinger og betalingsinformasjon (A03)», click «Oppdater
   status (A03)» on the submission card to fetch Skatteetaten's A03 status
   (`Godkjent (A03)`), `Kontonummer Skatteetaten` (`7694 05 24802`),
   `Forskuddstrekk KID` and next-business-day due date, and `AGA KID` and
   bimonthly due date.
5. Under «Avstemming mot regnskapet (A07)», pick «År», «Fra mnd», and «Til
   mnd». Click «Vis avstemming» for a local check against accepted A-meldinger,
   or click «Hent A07 fra Skatteetaten» to pull Skatteetaten's official A07
   report and compare it with accounts `5000`, `2600`, and `2770`.
6. To bootstrap employees, exact `arbeidsforhold_id` values, sub-unit number,
   AGA zone, and A07 reconciliation totals from Altinn, scroll to
   «Importer ansatte og arbeidsforhold fra Altinn (A07)»:
   - Choose «Hent direkte fra Skatteetaten (A07)» (requires an approved Altinn
     system user covering A07) or «Last opp A07-fil fra Altinn (JSON eller XML)»
     (works without a system user).
   - Click «Forhåndsvis import» to review «Periode i A07», detected employees
     (with masked fødselsnummer), employments, payroll settings updates, and
     reported A07 reference totals.
   - Keep «Lagre også A07-tallene som avstemmingsgrunnlag under «Avstemming mot
     regnskapet (A07)» (bokfører ingenting)» ticked if you also want the
     reported A07 figures saved for ledger reconciliation. Importing from A07
     never creates a payroll run, payslip, or ledger voucher; historical
     accounting figures from previous software go under «Tidligere program»
     (`/tidligere-program/`) or «Inngående balanse» (`/inngaende-balanse/`).
   - Click «Importer fra A07», then click «Gå til ansatte og lønn →» to review
     the imported employees and update bank accounts or tax cards.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Virksomhetsnummer (underenhet / bedriftsnummer) mangler i lønnsinnstillingene.» | Underenhet orgnr is blank | Go to «Lønn» → «Lønnsinnstillinger», enter the 9-digit underenhet orgnr, and click «Lagre lønnsinnstillinger» |
| «Send a-melding til Skatteetaten» is disabled | Altinn system user is not approved for «A-melding» | Open «Innstillinger for selskapet» → «Altinn-tilkobling» and approve the system user, or use «Last ned A02 XML» |
| Red difference under «Avstemming mot regnskapet (A07)» | Reported A07 totals do not match posted `LONN` entries | Check whether a payroll run was posted or reversed after the last A-melding, and send a replacement A-melding for that month |
| «A07-rapporten gjelder organisasjonsnummer …, ikke dette selskapet.» | The uploaded A07 file was exported for another company | Export the A07 report for the active company's organisation number in Altinn and upload it again |
| Historical salary figures from A07 did not appear in the ledger or on payslips | A07 only carries multi-month cumulative totals and never posts payroll runs or vouchers | Import historical accounting data via «Tidligere program» (SAF-T) or «Inngående balanse»; use A07 import for employees, `arbeidsforhold_id`, settings, and reconciliation snapshots |

## Good to know

- **Never mark a bank transfer to Skatteetaten (`7694 05 24802`) with «Lønn» or
  «SALARY»:** the bank removes the KID on salary-tagged transfers.
- Sending again for a month that already has an accepted submission
  automatically sends an `erstatningsmelding` (replacement A-melding).
- Once A03 confirms `Godkjent (A03)`, the month's A-melding deadline on
  «Frister» automatically updates to «Sendt fra Myntos».

## Related

- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- [Download annual Sammenstillingsoppgave](https://myntos.no/llms/help/payroll/download-annual-summary.md)
- [See your deadlines](https://myntos.no/llms/help/overview/see-your-deadlines.md)
- An agent with a key can preview, submit for approval, and reconcile via the API:
  [myntos-amelding](https://myntos.no/llms/skills/myntos-amelding.md)
