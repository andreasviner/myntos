---
title: Approve, book, and pay out a travel claim
description: How a person moves a travel claim or outlay report through draft, approval (including optional attestering), booking to the REISE journal, PDF download, and bank or payroll reimbursement on the Reise og kjørebok and Attestering pages in Myntos. Use when someone asks how to approve or pay out a reiseregning.
pages: /reise/ /attestering/ /lonn/
skill: myntos-reise
---

# Approve, book, and pay out a travel claim

Every travel claim or outlay report moves through four clear stages on «Reise og kjørebok»: **Utkast** (editable draft) → **Godkjent** (approved) → **Bokført** (posted to journal `REISE` and account `2910`) → **Utbetalt** (paid out from the bank or settled via «Lønn»).

## They might ask

- «Hvordan godkjenner og utbetaler jeg en reiseregning i Myntos?»
- «Skal jeg utbetale reiseregningen direkte fra bank eller via lønnskjøringen?»
- «Hvordan sender jeg en reiseregning til attestering først?»
- "How do I approve and reimburse a travel claim in Myntos?"

## Before they start

- They need «Medlem», «Regnskapsfører», «Administrator» or «Eier» to approve, book, or mark a claim paid.
- If the company has active approval rules under «Attestering» (`/attestering/`) covering travel claims, submit the claim there first so an approver signs off before payout.

## Steps

1. Open «Mer» → «Reise og kjørebok» (`https://myntos.no/reise/`) and locate the claim under «Reiseregninger og utlegg» (use the filter buttons «Utkast», «Godkjent», «Bokført», «Utbetalt»).
2. If your company uses purchase/expense approval flows, open «Mer» → «Attestering» (`/attestering/`), click «Send til attestering», select the travel claim, and wait for approval.
3. On «Reise og kjørebok», click «Godkjenn» on the draft row.
4. Click «Bokfør», pick «Bokføringsdato», and click «Bekreft bokføring» to post the permanent `REISE` voucher.
5. Attach all receipts via «Last opp kvittering» and optionally save «Last ned PDF» for your records.
6. Choose how to reimburse the employee:
   - **Direct bank transfer (tax-free claims/outlays):** pay the employee in nettbanken, then click «Registrer utbetaling», enter «Utbetalingsdato» and «Betalingskonto» (`1920 Bankinnskudd`), and click «Bekreft utbetaling».
   - **Via monthly payroll (recommended whenever there is a taxable Statens sats excess or A-melding reporting):** open «Lønn» (`/lonn/`) → «Ny lønnskjøring» and tick the claim under «Godkjente reiseregninger klare for lønn».

## Good to know

- Once a claim is pulled into a posted payroll run on «Lønn», Myntos automatically marks it settled through payroll and prevents accidental double payout on «Reise og kjørebok».

## Related

- [Record travel claims and expenses](https://myntos.no/llms/help/travel/record-travel-and-expenses.md)
- [Set up and use approval flows (attestering)](https://myntos.no/llms/help/invoices/set-up-approval-flow.md)
- [Add overtime, bonuses, and variable lines to payroll](https://myntos.no/llms/help/payroll/handle-variable-pay-overtime-and-bonuses.md)
