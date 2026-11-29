---
title: Run monthly payroll and download payslips
description: How a person previews, creates, posts, or reverses a monthly payroll run (lønnskjøring) including June holiday pay settlement and November/December half tax, and downloads payslip PDFs (lønnsslipp) on the Lønn page in Myntos. Use when someone asks how to run payroll, post salary, reverse a payroll run, or get a payslip in Myntos.
pages: /lonn/
skill: myntos-lonn
---

# Run monthly payroll and download payslips

A posted payroll run creates one immutable, VAT-free voucher in journal `LONN`
dated on the payday and archives a payslip PDF (lønnsslipp) per employee.
Posted runs cannot be edited or deleted; mistakes are corrected by reversing
the run with a written reason and creating a new run.

## They might ask

- «Hvordan kjører jeg månedlig lønn i Myntos?»
- «Hvordan kjører jeg feriepenger i juni eller halv skatt i desember?»
- «Hvordan reverserer jeg en feil lønnskjøring?»
- «Hvor laster jeg ned lønnsslippen?»
- "How do I run payroll and download payslips in Myntos?"

## Before they start

- They need the role «Medlem», «Administrator» or «Eier» to preview, create,
  post, or reverse payroll runs («Leser» and «Revisor» can view runs and
  download payslips).
- Payroll settings, at least one active employee, an employment contract, and
  tax cards must be set up: see
  [Set up payroll and employees](https://myntos.no/llms/help/payroll/set-up-payroll-and-employees.md).
- The month of the payday must not be locked under «Periodelås og
  hendelseslogg», and the financial year must be open.

## Steps

1. Open «Lønn» (`https://myntos.no/lonn/`) and scroll to «Lønnskjøringer».
2. Under «Ny lønnskjøring», choose «År», «Måned», and «Utbetalingsdato
   (bilagsdato)».
3. Tick the seasonal option only when applicable:
   - In June: tick «Feriepengeoppgjør (juni: utbetaler opptjente feriepenger fra
     i fjor)» to settle prior-year accrued holiday pay from account `2940`.
   - In November or December: tick «Halvt skattetrekk (november eller desember,
     gjelder ikke kildeskatt)» for half withholding tax.
4. Click «Forhåndsvis lønnskjøring» to inspect per-employee gross salary,
   forskuddstrekk, net pay, AGA, OTP, warnings, and the planned double-entry
   voucher under «Planlagt lønnsbilag (journal LONN, uten mva)».
5. Click «Opprett utkast» to save the run as a draft (`Utkast`).
6. Review the draft card. To cancel an unposted draft, click «Slett utkast».
   When ready to post permanently to the general ledger, click «Bokfør
   lønnskjøring».
7. Once posted (`Bokført`), click «Lønnsslipp PDF» beside each employee to
   download their payslip (arbeidsmiljøloven § 14-15 (5)).
8. Pay net salary to each employee and pay forskuddstrekk directly to
   Skatteetaten (`7694 05 24802`) at latest the **next Norwegian business day
   after payday** using the KID from «A-melding». Never tag the Skatteetaten
   transfer with «Lønn» or «SALARY» in nettbanken, or the bank strips the KID.
9. To correct a posted payroll run, click «Reverser lønnskjøring», enter a
   written reason under «Skriftlig begrunnelse (lagres på motbilaget, minst 5
   tegn)», and click «Bekreft reversering».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «ingen ansatte har aktivt arbeidsforhold med lønn for den valgte perioden» | No employment covers that month or monthly salary is 0 | Check «Arbeidsforhold» on the employee row |
| «perioden er låst» | The payday falls in a locked month | Ask an administrator to unlock the month under «Periodelås og hendelseslogg» |
| «halvt skattetrekk kan bare brukes i november eller desember» | Half-tax box ticked on another month | Untick «Halvt skattetrekk» outside November/December |

## Good to know

- Under the 2026 reform, account `1950 Skattetrekkskonto` is abolished. Myntos
  posts to `5000`, `5020`, `5400`, `5401`, `5940`, `2600`, `2770`, `2780`,
  `2930`, `2940`, and `2950`.
- Payslip PDFs never contain fødselsnummer and are never password-protected with
  fødselsnummer.
- Archived payslips are included automatically in the complete repatriation ZIP
  export under «SAF-T».

## Related

- [Set up payroll and employees](https://myntos.no/llms/help/payroll/set-up-payroll-and-employees.md)
- [Submit A-melding and reconcile A07](https://myntos.no/llms/help/payroll/submit-a-melding-and-reconcile.md)
- An agent with a key can preview, draft, and post runs for your approval:
  [myntos-lonn](https://myntos.no/llms/skills/myntos-lonn.md)
