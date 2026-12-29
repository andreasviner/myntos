---
title: Reverse or correct a posted payroll run
description: How a person reverses a posted LONN payroll run with a written reason and creates a replacement run on the Lønn page, and submits a replacement A-melding on the A-melding page in Myntos. Use when someone made a mistake in a posted payroll run.
pages: /lonn/ /amelding/
skill: myntos-lonn
---

# Reverse or correct a posted payroll run

Under Norwegian bookkeeping law (bokføringsloven), a posted payroll run (`LONN`) cannot be edited or deleted. To fix a wrong salary, wrong tax card, or forgotten bonus, reverse the posted run with a written explanation, post a corrected replacement run, and submit a replacement A-melding for that month if you already reported it.

## They might ask

- «Jeg kjørte feil lønn, hvordan retter eller sletter jeg lønnskjøringen?»
- «Hvordan reverserer jeg en bokført lønnskjøring i Myntos?»
- «Må jeg sende ny a-melding etter at jeg har reversert lønn?»
- "How do I undo or correct a payroll run in Myntos?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- The month of the payroll run must not be locked under «Periodelås og hendelseslogg» (`/perioder/`), and the financial year must still be open.

## Steps

1. Open «Mer» → «Lønn» (`https://myntos.no/lonn/`) and find the posted run under «Lønnskjøringer».
2. Click «Reverser lønnskjøring» on that run.
3. Under «Reverser lønnskjøring», write a clear explanation in «Skriftlig begrunnelse (lagres på motbilaget, minst 5 tegn)» describing what was wrong.
4. Click «Bekreft reversering». Myntos posts a linked reversal voucher in journal `LONN` and automatically unlinks any travel claims that were attached to that run.
5. Create a new run under «Ny lønnskjøring» with the corrected figures, click «Forhåndsvis lønnskjøring», save with «Opprett utkast», and click «Bokfør lønnskjøring».
6. If you already submitted an A-melding for that month, open «Mer» → «A-melding» (`https://myntos.no/amelding/`), pick «År» and «Måned», click «Forhåndsvis periode» for that month, and click «Send a-melding for <måned> <år>» (for example «Send a-melding for desember 2026»). The new A-melding replaces the previous one for that period.

## Good to know

- Unposted drafts (`Utkast`) have not touched the general ledger yet and can be edited directly with «Juster utkast» (and «Lagre og beregn på nytt») or removed with «Slett utkast».
- Always download and send the updated «Lønnsslipp PDF» to any affected employee, and adjust any bank payment difference if money already moved.

## Related

- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- [Submit A-melding, check A03 payment info, and reconcile A07](https://myntos.no/llms/help/payroll/submit-a-melding-and-reconcile.md)
- [Lock and unlock a month (periodelås)](https://myntos.no/llms/help/opening-balance-and-year-end/lock-and-unlock-a-month.md)
