---
title: Use the employee self-service portal (Min lønn)
description: How an employee views their own masked profile, tax card status, registered employments, active benefits and deductions, and downloads their own payslip PDFs and annual Sammenstillingsoppgave PDFs on the Min lønn page in Myntos. Use when someone asks where to find their own payslips, skattekort, or sammenstillingsoppgave in Myntos.
pages: /min-lonn/
skill: myntos-ansattportal
---

# Use the employee self-service portal (`ansatt.myntos.no`)

The Employee Self-Service Portal now lives on its own standalone domain **`https://ansatt.myntos.no/`** (visiting `https://myntos.no/min-lonn/` redirects there automatically), completely separated from the company's books.

Any signed-in company member, including someone invited with the zero-books **«Ansatt»** role (zero access to accounting, bank, invoices, or colleagues), can manage strictly their own:
- **Oversikt** (`/`): weekly hours (with a link to `timelister.myntos.no`), flexitime balance, upcoming shifts, remaining vacation days, latest payslip, and open expense claims.
- **Min lønn** (`/lonn/`): masked fødselsnummer, skattekort status, registered employments, active benefits and deductions, posted payslip PDFs, and annual Sammenstillingsoppgave PDFs.
- **Vakter** (`/vakter/`): own published shifts, claiming unassigned open shifts (**«Ta vakt»**), and requesting manager-approved shift swaps (**«Be om bytte»**).
- **Ferie & fravær** (`/ferie/`): annual vacation balance, submitting vacation / egenmelding / avspasering / leave requests, and cancelling pending requests.
- **Utlegg & reise** (`/utlegg/`): submitting own draft outlays and travel claims with statutory mileage/diett rates, reading receipt photos/PDFs with Løynd OCR, and attaching receipts to booked claims.
- **KI-assistent** (`/ki/`): private employee KI chat sharing the company's KI quota and models, grounded strictly in the employee's own data with zero access to company books or colleagues.

## They might ask

- «Hvor finner jeg lønnsslippene mine i Myntos?»
- «Hvordan laster jeg ned min årlige sammenstillingsoppgave?»
- «Hvor kan jeg se skattekortet og naturalytelsene mine?»
- «Hvorfor står det at brukerkontoen min ikke er koblet til en ansattprofil?»
- "Where do I download my own payslips in Myntos?"

## Before they start

- They must be signed in as a member of the company (even «Leser» or «Medlem»
  is enough).
- A payroll administrator («Medlem», «Administrator» or «Eier») must first link
  their user account to their employee card under «Lønn»
  (`https://myntos.no/lonn/`) → «Ansatte og skattekort» → «Koble bruker».

## Steps

1. Open «Min lønn» (`https://ansatt.myntos.no/lonn/`, or `https://myntos.no/min-lonn/` which redirects to the employee portal).
2. Under «Min profil og skattekort», check your masked fødselsnummer,
   «Ansattnummer», «Kontonummer for lønn», «Skattekort», and «Registrerte
   arbeidsforhold».
3. Under «Mine naturalytelser og faste trekk», review any «Aktive
   naturalytelser» (for example EKOM or firmabil) and «Aktive faste trekk»
   (utleggstrekk, bidragstrekk, or fagforening) including remaining debt
   («Restgjeld»).
4. Under «Mine lønnsslipper», find the payroll period and click «Last ned PDF»
   to download your payslip.
5. Under «Årlig sammenstillingsoppgave», click «Last ned sammenstillingsoppgave
   {år} (PDF)» to download your annual summary for checking against your tax
   return (skattemelding).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Brukerkontoen din er ikke koblet til en ansattprofil ennå» | Your Myntos user account is not linked to an employee card in this company | Ask a payroll administrator to open «Lønn» → «Ansatte og skattekort» → «Koble bruker» and select your user |
| «Du har ingen bokførte lønnsslipper i dette selskapet ennå.» | No payroll runs containing your employee record have been posted yet | Draft («Utkast») runs appear here only after payroll is posted («Bokfør lønnskjøring») |

## Good to know

- Strict privacy: «Min lønn» only ever shows records linked to your own
  signed-in account. Colleagues' payslips are never accessible here.
- Fødselsnummer is always shown masked and is never printed on payslip PDFs or
  annual summaries.

## Related

- [Configure benefits, garnishments, and custom pay codes](https://myntos.no/llms/help/payroll/configure-benefits-and-garnishments.md)
- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- An agent acting on behalf of a linked user can read own payslips via the API:
  [myntos-ansattportal](https://myntos.no/llms/skills/myntos-ansattportal.md)
