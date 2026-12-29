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

- They need the role «Medlem», «Regnskapsfører», «Administrator» or «Eier» to preview, create,
  post, or reverse payroll runs («Leser» and «Revisor» can view runs and
  download payslips).
- Payroll settings, at least one active employee, an employment contract, and
  tax cards must be set up: see
  [Set up payroll and employees](https://myntos.no/llms/help/payroll/set-up-payroll-and-employees.md).
- The month of the payday must not be locked under «Periodelås og
  hendelseslogg», and the financial year must be open.

## Steps

1. Open «Lønn» (`https://myntos.no/lonn/`) and scroll to «Lønnskjøringer».
2. Under «Ny lønnskjøring», choose «År», «Måned» (including earlier months in the
   current year), and «Utbetalingsdato (bilagsdato)» (which updates automatically
   when you switch month, shifting backward to the preceding Norwegian business
   day whenever the default payday falls on a weekend or public holiday).
3. Tick the seasonal option only when applicable:
   - In June: tick «Feriepengeoppgjør (juni: utbetaler opptjente feriepenger fra
     i fjor)» to settle prior-year accrued holiday pay from account `2940`.
   - In November or December: tick «Halvt skattetrekk (november eller desember,
     gjelder ikke kildeskatt)» for half withholding tax.
4. Under «Lønn per ansatt denne måneden», adjust «Grunnlønn denne måneden (kr)»
   or «Bonus (kr)» for any employee whose pay differs this month (without
   changing their fixed employment contract). If «Vis eget felt for skattetrekk
   i lønnskjøringer» is enabled under «Lønnsinnstillinger», a «Skattetrekk
   denne måneden (kr)» column also appears directly between base salary and
   bonus so they can enter a target total tax amount (blank uses the tax card
   automatically; amounts cannot be lower than the tax card under
   skattebetalingsloven § 5-5). Alternatively, to override voluntary extra tax
   withholding for this run only (for example a bonus month, a year-end catch-up,
   or entering `0` to skip a standing extra deduction for one month), expand
   «Avansert: ekstra skattetrekk» and fill in «Ekstra trekk (kr)» or «Min.
   skatt (%)». If you selected an earlier month before an employee's start date,
   click «Endre arbeidsforhold →» to backdate «Startdato» first.
5. Optionally add hourly wages, overtime, bonuses, commissions, supplements, or
   deductions under «Variable lønnslinjer» («Legg til variabel linje»), and tick
   any approved or booked employee travel claims under «Godkjente reiseregninger
   klare for lønn» to include their reimbursement and taxable excess directly in
   the run.
6. Click «Forhåndsvis lønnskjøring» to inspect per-employee gross salary,
   travel reimbursements, forskuddstrekk, net pay, AGA, OTP, warnings, and the
   planned double-entry voucher under «Planlagt lønnsbilag (journal LONN)».
7. Click «Opprett utkast» to save the run as a draft (`Utkast`).
8. Review the draft card. To adjust payday, base salary, bonus, June holiday
   pay, «Skattetrekk (kr)» (when enabled or set on the draft), or per-run extra
   tax withholding («Avansert: ekstra skattetrekk») directly inside the draft
   before posting, click «Juster utkast» and then «Lagre og beregn på nytt». To
   cancel an unposted draft, click «Slett utkast» and confirm in the dialog
   showing «Periode», «Nettolønn til utbetaling», and «Forskuddstrekk». When
   ready to post permanently to the general ledger, click «Bokfør lønnskjøring»
   and confirm the summary in the dialog (a posted run cannot be edited or
   deleted, only reversed with a written reason).
9. Once posted (`Bokført`), click «Lønnsslipp PDF» beside each employee to
   download their payslip (arbeidsmiljøloven § 14-15 (5)).
10. Pay net salary to each employee and pay forskuddstrekk directly to
    Skatteetaten (`7694 05 24802`) at latest the **next Norwegian business day
    after payday** using the KID from «A-melding». Never tag the Skatteetaten
    transfer with «Lønn» or «SALARY» in nettbanken, or the bank strips the KID.
    To book those bank payouts in the ledger, click «Før betalinger» (or
    «Vis betalinger» once settled) on the posted run card to open «Før
    lønnsbetalinger», where net salary (`2930`), forskuddstrekk (`2600`), and
    employer's NIC / AGA (`2770`) are shown with their live open account
    balances and can be approved and recorded one by one with «Godkjenn og før».
    Items already cleared via Excel import, bank reconciliation, or manual
    entries appear as «Betalt» so they are not booked twice.
11. To correct a posted payroll run, click «Reverser lønnskjøring», enter a
    written reason under «Skriftlig begrunnelse (lagres på motbilaget, minst 5
    tegn)», and click «Bekreft reversering». Any linked travel claims are
    unlinked automatically so they can be included in a replacement run.
12. To track sykepenger, foreldrepenger, or pleiepenger refunds from NAV,
    scroll to «NAV-refusjon (sykepenger og foreldrepenger)», register and book
    the claim (`1579` / `5800` or `5820`, plus AGA reduction `2770` / `5400`),
    and click «Registrer utbetalt» when NAV pays out.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «ingen ansatte har aktivt arbeidsforhold med lønn for den valgte perioden» | No employment covers that month (for example `Startdato` is later than the month you picked) or monthly salary is 0 | Click «Endre arbeidsforhold →» or open «Ansatte og skattekort» → «Arbeidsforhold» to backdate «Startdato», or enter an amount under «Lønn per ansatt denne måneden» |
| «perioden er låst» | The payday falls in a locked month | Ask an administrator to unlock the month under «Periodelås og hendelseslogg» |
| «halvt skattetrekk kan bare brukes i november eller desember» | Half-tax box ticked on another month | Untick «Halvt skattetrekk» outside November/December |

## Good to know

- Under the 2026 reform, account `1950 Skattetrekkskonto` is abolished. Myntos
  posts to `5000`, `5020`, `5400`, `5401`, `5940`, `2600`, `2770`, `2780`,
  `2930`, `2940`, and `2950`.
- Voluntary extra withholding (skattebetalingsloven § 5-5 andre ledd) is combined
  into `Forskuddstrekk` on account `2600`, in A-melding, and on the payslip PDF
  (with a quiet breakdown note when extra tax was withheld). Standing extra tax
  is skipped automatically on «Halvt skattetrekk» runs unless explicitly entered
  under «Avansert: ekstra skattetrekk».
- Payslip PDFs never contain fødselsnummer and are never password-protected with
  fødselsnummer.
- Archived payslips are included automatically in the complete repatriation ZIP
  export under «SAF-T».

## Related

- [Set up payroll and employees](https://myntos.no/llms/help/payroll/set-up-payroll-and-employees.md)
- [Submit A-melding and reconcile A07](https://myntos.no/llms/help/payroll/submit-a-melding-and-reconcile.md)
- An agent with a key can preview, draft, and post runs for your approval:
  [myntos-lonn](https://myntos.no/llms/skills/myntos-lonn.md)
