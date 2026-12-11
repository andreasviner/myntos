---
title: What the tax return from Myntos leaves out
description: What Myntos puts in the tax return (skattemelding) for AS and ENK and what the person still finishes or reviews on skatteetaten.no - personal items on an ENK return, unregistered real estate and shares tax valuations, and special corporate cards. Use when someone asks whether Myntos can file the skattemelding for an ENK or AS, or what they still have to fill in themselves.
pages: /skattemelding/
skill: myntos-skattemelding
---

# What the tax return from Myntos leaves out

Myntos builds the næringsspesifikasjon and skattemelding for both
**aksjeselskap (AS)** and **enkeltpersonforetak (ENK)** from the closed year's
books, including fixed assets (saldo groups `a`–`j` plus `c2`, linear and
non-depreciable assets), owned securities and tax formue valuations entered on
«Verdipapirer og formue» (`/verdipapirer/`), and ENK farm tax cards
(`jordbrukskonto`, `tømmerkonto`, `jordbruksfradrag`) configured on
`/buskap/#skattekort`. Some parts of a tax return still live outside the books
or on Skatteetaten's own personal return, and Myntos leaves them alone rather
than guessing. The page lists each one that applies as a merknad under
«Inntektsåret …».

## They might ask

- «Kan jeg sende skattemeldingen for enkeltpersonforetaket fra Myntos?»
- «Hva må jeg fylle ut selv på skatteetaten.no?»
- «Hvorfor er ikke eiendommen med i formuen?»
- "Can Myntos file the tax return for a sole proprietorship?"

## What is left out

- **Personal items on an ENK tax return.** Myntos sends the ENK's
  næringsspesifikasjon together with the owner's personal skattemelding on
  their fødselsnummer, keeping every personal post (salary, private bank
  accounts, mortgages, deductions) untouched. By default Myntos sends with
  «Send inn næringsdelen og fullfør på skatteetaten.no (anbefalt)», so the
  owner opens skatteetaten.no afterwards to review personal items and press
  «Lever».
- **Unregistered real estate and shares tax formue values.** Because their
  tax-wealth value differs from book value, Myntos excludes their book value
  unless you register their official tax formue value under
  [Verdipapirer og formue](https://myntos.no/llms/help/tax-return/manage-securities-and-formue.md)
  (`/verdipapirer/`). For an AS (which cannot edit or submit directly on
  skatteetaten.no), register the tax formue values under `/verdipapirer/`
  before sending. For an ENK, real estate and shares are prefilled or added on
  the owner's personal return on skatteetaten.no.
- **Other special cards** (such as restructuring and special schedules not
  transmitted in the standard SBS XML): Myntos leaves Skatteetaten's draft as
  it is. An ENK owner can review personal items on skatteetaten.no after
  sending; an AS that needs special corporate schedules outside Myntos files
  through a year-end program (årsoppgjørsprogram) that supports them.
  (Calculation schedules for SkatteFUNN, konsernbidrag and rentebegrensning can
  be prepared under `/konsern/`.)

## Good to know

- Any other organisation form than AS and ENK (ANS, DA, SA, …) is not filed
  directly through Altinn from Myntos (DA/ANS deltakerfastsetting schedules can
  still be prepared under `/konsern/`).

## Related

- [See what the tax return will say](https://myntos.no/llms/help/tax-return/see-the-tax-return.md)
- [Manage owned securities and tax formue values](https://myntos.no/llms/help/tax-return/manage-securities-and-formue.md)
- [Set up jordbrukskonto, tømmerkonto and jordbruksfradrag](https://myntos.no/llms/help/farming/set-up-jordbrukskonto-and-tommerkonto.md)
- [Check the tax return with Skatteetaten](https://myntos.no/llms/help/tax-return/check-the-tax-return-with-skatteetaten.md)
- [myntos-skattemelding](https://myntos.no/llms/skills/myntos-skattemelding.md)
