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
- «Hvordan markerer jeg tidligere a-meldinger som sendt fra et annet program?»
- «Hvordan importerer jeg ansatte og arbeidsforhold fra Altinn A07?»
- "How do I submit the A-melding, mark past A-meldinger as submitted from another program, reconcile A07, or import employees from A07 in Myntos?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator» or «Eier» to download A02 XML,
  submit A-melding, poll A03, or fetch A07 («Leser» and «Revisor» can preview
  and read reconciliations).
- «Virksomhetsnummer (underenhet, 9 siffer)» must be saved under «Lønn» →
  «Lønnsinnstillinger», and the month's payroll run should be posted.
- For direct submission and A07 fetch, the company needs an approved Altinn 3
  system user covering «A-melding» and «A-melding avstemmingsinformasjon
  (A07)»: see
  [Set up an Altinn system user](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md).

## Steps

1. Open «Mer» in the top menu → «A-melding» or click «Gå til a-melding →» from
   «Lønn» (`https://myntos.no/amelding/`).
2. Under «Forhåndsvis og send a-melding», pick «År» and «Måned» and click
   «Forhåndsvis periode». Verify there are no red errors and check the
   recipients (including hourly/overtime/variable lines and any travel
   allowances included in posted payroll runs), negative `Forskuddstrekk`, and
   AGA totals (including any NAV refund AGA reduction booked in the month).
   Changing «År» or «Måned» immediately clears the preview and disables the
   submit button until you click «Forhåndsvis periode» again.
3. Click «Send a-melding for <måned> <år>» (for example «Send a-melding for
   desember 2026») to submit the previewed period directly (or click «Last ned
   A02 XML» to inspect or upload manually).
4. Under «Innsendte a-meldinger og betalingsinformasjon (A03)», Myntos
   automatically polls Skatteetaten right after submission (and when viewing a
   pending «Sendt (venter på A03)» month) to fetch the A03 receipt. You can
   also click «Oppdater status (A03)» manually on any Myntos submission card to
   fetch Skatteetaten's A03 status (`Godkjent (A03)`), `Kontonummer
   Skatteetaten` (`7694 05 24802`), `Forskuddstrekk KID` and next-business-day
   due date, and `AGA KID` and bimonthly due date.
   - For historical months already submitted from another payroll program or
     directly in Altinn, click «Marker som sendt fra annet program», pick «År»,
     «Måned», «Innsendt dato», and an optional «Merknad (valgfritt)» (and
     optionally expand «Oppgi beløp manuelt (valgfritt)» if you did not run
     that month's payroll in Myntos), and click «Lagre merking». Nothing is sent
     to Skatteetaten and the month clears from «Over fristen» on «Frister». To
     withdraw the mark later, click «Angre merking»: a dialog asks «Ble denne
     a-meldingen sendt til Skatteetaten?». Choose «Ja, den ble sendt» and enter
     «Meldings-ID fra Skatteetaten» (from A07 or Altinn) so Skatteetaten treats
     your next submission from Myntos as a replacement instead of counting both
     A-meldinger, or choose «Nei, den ble ikke sendt til Skatteetaten» if the
     month was marked by mistake.
   - Every accepted or filed-elsewhere A-melding card also offers one-click
     **«Før forskuddstrekk»** (`2600`) and **«Før arbeidsgiveravgift»** (`2770`)
     links that pre-fill the payment form under «Bokfør» (`/kontantstrom/`).
5. Under «Avstemming mot regnskapet (A07)», pick «År», «Fra mnd», and «Til
   mnd». Click «Vis avstemming» for a local check against accepted A-meldinger,
   or click «Hent A07 fra Skatteetaten» to pull Skatteetaten's official A07
   report and compare it with accounts `5000`, `2600`, and `2770`. Any earlier
   months confirmed in Skatteetaten's A07 are automatically recorded as
   `Bekreftet i A07` under «Innsendte a-meldinger og betalingsinformasjon
   (A03)» and cleared from overdue deadlines on «Frister».
6. To bootstrap employees, exact `arbeidsforhold_id` values, sub-unit number,
   AGA zone, confirmed months, and A07 reconciliation totals from Altinn, scroll
   to «Importer a-melding og ansatte fra Altinn (A07 / PDF)» (or use the banner
   at the top of the page, «Hent fra Skatteetaten eller last opp PDF»):
   - Choose «Hent direkte fra Skatteetaten (A07)» (requires an approved Altinn
     system user covering A07) or «Last opp fil fra Altinn (PDF, JSON eller XML)»
     (works without a system user). PDF uploads read confirmed months and
     summary totals for reconciliation; JSON and XML files also import
     employees and exact employment IDs.
   - Click «Forhåndsvis import» to review «Periode i A07», detected employees
     (with masked fødselsnummer), employments, payroll settings updates, and
     reported A07 reference totals.
   - Keep «Lagre også A07-tallene som avstemmingsgrunnlag under «Avstemming mot
     regnskapet (A07)» (bokfører ingenting)» ticked if you also want the
     reported A07 figures saved for ledger reconciliation and confirmed past
     months marked automatically. Importing from A07 or PDF never creates a
     payroll run, payslip, or ledger voucher; historical accounting figures from
     previous software go under «Tidligere program» (`/tidligere-program/`) or
     «Inngående balanse» (`/inngaende-balanse/`).
   - Click «Importer fra A07», then click «Gå til ansatte og lønn →» to review
     the imported employees and update bank accounts or tax cards.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Virksomhetsnummer (underenhet / bedriftsnummer) mangler i lønnsinnstillingene.» | Underenhet orgnr is blank | Go to «Lønn» → «Lønnsinnstillinger», enter the 9-digit underenhet orgnr, and click «Lagre lønnsinnstillinger» |
| «… mangler yrkeskode (STYRK-98)» | An active ordinary or maritime employment has no 7-digit STYRK-98 occupation code | Go to «Lønn» → «Ansatte og skattekort», click «Arbeidsforhold», search for the job title under «Yrkeskode (STYRK-98, Yrkeskatalogen)», and click «Lagre arbeidsforhold» |
| «Send a-melding for <måned> <år>» is disabled or hidden | Either «År»/«Måned» was changed without clicking «Forhåndsvis periode» again, or the Altinn system user is not approved for «A-melding» | Click «Forhåndsvis periode» for the chosen month, or open «Innstillinger for selskapet» → «Altinn-tilkobling» and approve the system user, or use «Last ned A02 XML» |
| Red difference under «Avstemming mot regnskapet (A07)» | Reported A07 totals do not match posted `LONN` entries | Check whether a payroll run was posted or reversed after the last A-melding, and send a replacement A-melding for that month |
| «A07-rapporten gjelder organisasjonsnummer …, ikke dette selskapet.» | The uploaded A07 file was exported for another company | Export the A07 report for the active company's organisation number in Altinn and upload it again |
| Historical salary figures from A07 did not appear in the ledger or on payslips | A07 only carries multi-month cumulative totals and never posts payroll runs or vouchers | Import historical accounting data via «Tidligere program» (SAF-T) or «Inngående balanse»; use A07 import for employees, `arbeidsforhold_id`, settings, and reconciliation snapshots |

## Good to know

- **Never mark a bank transfer to Skatteetaten (`7694 05 24802`) with «Lønn» or
  «SALARY»:** the bank removes the KID on salary-tagged transfers.
- Sending again for a month that already has an accepted submission
  automatically sends an `erstatningsmelding` (replacement A-melding).
- Once A03 confirms `Godkjent (A03)`, the month's A-melding deadline on
  «Frister» automatically updates to «Sendt fra Myntos». Months confirmed via
  A07 update to «Levert (Skatteetaten)», and manually marked months update to
  «Sendt fra et annet program».
- **Proof of reporting vs. proof of payment:** A-melding and A07 prove what was
  *reported* to Skatteetaten, not that the tax was paid. Proof of payment for
  forskuddstrekk (`2600`) and arbeidsgiveravgift (`2770`) is documented by
  matching the bank transfer in «Bankavstemming» (`/bank/`) and can be verified
  live under «Meldinger og krav» (`/meldinger/`).

## Related

- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- [Download annual Sammenstillingsoppgave](https://myntos.no/llms/help/payroll/download-annual-summary.md)
- [See your deadlines](https://myntos.no/llms/help/overview/see-your-deadlines.md)
- An agent with a key can preview, submit for approval, and reconcile via the API:
  [myntos-amelding](https://myntos.no/llms/skills/myntos-amelding.md)
