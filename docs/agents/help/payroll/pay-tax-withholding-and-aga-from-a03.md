---
title: Pay tax withholding (forskuddstrekk) and AGA from A03
description: How to find the payment KID, Skatteetaten bank account number, amounts, and deadlines for forskuddstrekk and arbeidsgiveravgift (AGA) in the A03 receipt on the A-melding page, and how to book the payment in Myntos. Use when someone asks where to find KID for skattetrekk or AGA or how to book the payment.
pages: /amelding/ /kontantstrom/ /bank/
skill: myntos-amelding
---

# Pay tax withholding (forskuddstrekk) and AGA from A03

After submitting each monthly A-melding (A02), Skatteetaten returns an **A03 tilbakemelding** containing the exact KID numbers, bank account number, and amounts due for **forskuddstrekk** (employee withholding tax) and **arbeidsgiveravgift (AGA)**. Under Norway's 2026 payroll reform, account `1950 Skattetrekkskonto` is abolished and forskuddstrekk is paid directly to Skatteetaten right after payday.

## They might ask

- «Hvor finner jeg KID og kontonummer for forskuddstrekk og arbeidsgiveravgift?»
- «Når må jeg betale skattetrekk og AGA til Skatteetaten?»
- «Hvordan bokfører jeg betalingen av forskuddstrekk og AGA i Myntos?»
- "Where do I get the payment KID from A03 and how do I book the payment?"

## Before they start

- Submit the month's A-melding first under «A-melding» (`https://myntos.no/amelding/`): see [Submit A-melding, check A03 payment info, and reconcile A07](https://myntos.no/llms/help/payroll/submit-a-melding-and-reconcile.md).

## Steps

1. Open «Mer» → «A-melding» (`https://myntos.no/amelding/`) and scroll to «Innsendte a-meldinger og betalingsinformasjon (A03)».
2. Open the A03 row for the period to read the KID number, Skatteetaten's bank account (`7694 05 24802`), and the exact payable forskuddstrekk and AGA.
3. Pay **forskuddstrekk** in your online bank at latest on the **first Norwegian business day after payday**. **Important:** never mark the transfer as «Lønn» or «SALARY» in nettbanken, as banks strip the KID on salary batches.
4. Pay **arbeidsgiveravgift (AGA)** every two months by the **15th of the month following the termin** (15 March, 15 May, 15 July, 15 September, 15 November, 15 January).
5. Book the bank payment either by clicking **«Før forskuddstrekk»** (`2600 Skattetrekk`) or **«Før arbeidsgiveravgift»** (`2770 Skyldig arbeidsgiveravgift`) directly on the A-melding card on `/amelding/` (or on the posted payroll run under «Lønn», `/lonn/`), by matching the bank line under «Bankavstemming» (`/bank/`), or manually under «Betaling» (`/kontantstrom/`) using «Innbetalt forskuddstrekk» or «Innbetalt skyldig arbeidsgiveravgift».

## Good to know

- You can also double-check open claims and received payments directly from Skatteetaten under «Mer» → «Meldinger og krav» (`/meldinger/`).
- Use «Avstemming mot regnskapet (A07)» on «A-melding» (click «Hent A07 fra Skatteetaten» and «Vis avstemming») to confirm that reported totals match your `LONN` ledger balances.

## Related

- [Submit A-melding, check A03 payment info, and reconcile A07](https://myntos.no/llms/help/payroll/submit-a-melding-and-reconcile.md)
- [Check Skatteetaten claims and payments](https://myntos.no/llms/help/overview/check-skatteetaten-claims-and-payments.md)
- [Match a bank line to a voucher](https://myntos.no/llms/help/bank/match-a-bank-line-to-a-voucher.md)
